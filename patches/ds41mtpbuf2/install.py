#!/usr/bin/env python3
"""Install/revert the DSpark MTP hidden-buffer skip (80 MiB/rank at the 2048-token budget).

DSpark drafts from the target's aux hidden states; the pre-hc_head MTP hidden
buffer (max_num_batched_tokens x hc_mult x hidden_size) is not consumed on that
path. Skipping the allocation alone is not enough: the model runner calls the
inherited get_mtp_target_hidden_states() on every speculator path and slices the
result, so the accessor must return None and the runner must fall back to the
collapsed target hidden states (the upstream 0.34 get_drafter_hidden_states
semantics). DSpark ignores last_hidden_states when aux states are present, so
the fallback is exact for this recipe.

Two files, two changes:
  1. models/deepseek_v4_1/nvidia/model.py
       needs_mtp_hidden_states ... and not spec_config.use_dspark()
  2. v1/worker/gpu/model_runner.py
       three accessor sites guard None: dummy propose, boundary capture, decode.

Usage: install.py --apply|--revert|--verify|--diff [--vllm-root DIR]
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import os
import py_compile
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

DEFAULT_VLLM = "/usr/local/lib/python3.12/dist-packages/vllm"


@dataclass(frozen=True)
class Target:
    rel: str
    pristine_md5: str
    pristine_sha256: str
    patched_md5: str
    patched_sha256: str
    orig: str
    patched: str
    label: str


MODEL = Target(
    rel="models/deepseek_v4_1/nvidia/model.py",
    pristine_md5="cb7c26de812b16c918ce1ff75757c565",
    pristine_sha256="dafb69b36e68c36ba8878c6033e1bc94439526c3d1d9c83edd7c153ad2ba88c8",
    patched_md5="ebd1899f093066d1747c381e122514cc",
    patched_sha256="26bf1d5c78a1d3d6d72a166b985fe90a955179672ac0bd6a2629d5751ad8bd0a",
    orig="""        needs_mtp_hidden_states = spec_config is not None and (
            spec_config.use_eagle() or spec_config.uses_draft_model()
        )
""",
    patched="""        needs_mtp_hidden_states = (
            spec_config is not None
            and not spec_config.use_dspark()
            and (spec_config.use_eagle() or spec_config.uses_draft_model())
        )
""",
    label="MTP buffer skip",
)

RUNNER_DUMMY_ORIG = """            spec_hidden_states = hidden_states
            if hasattr(self.model, "get_mtp_target_hidden_states"):
                pre_hc_hidden_states = self.model.get_mtp_target_hidden_states()
                spec_hidden_states = pre_hc_hidden_states[: hidden_states.shape[0]]  # type: ignore[union-attr]"""
RUNNER_DUMMY_PATCHED = """            spec_hidden_states = hidden_states
            if hasattr(self.model, "get_mtp_target_hidden_states"):
                pre_hc_hidden_states = self.model.get_mtp_target_hidden_states()
                # DSpark skips the pre-hc_head buffer (it drafts from aux hidden
                # states); the accessor returns None and the collapsed target
                # hidden states are the correct fallback (upstream 0.34's
                # get_drafter_hidden_states semantics).
                if pre_hc_hidden_states is not None:
                    spec_hidden_states = pre_hc_hidden_states[: hidden_states.shape[0]]"""
RUNNER_BOUNDARY_ORIG = """                spec_hidden = hidden_states
                if hasattr(self.model, "get_mtp_target_hidden_states"):
                    spec_hidden = self.model.get_mtp_target_hidden_states()"""
RUNNER_BOUNDARY_PATCHED = """                spec_hidden = hidden_states
                if hasattr(self.model, "get_mtp_target_hidden_states"):
                    pre_hc_hidden_states = self.model.get_mtp_target_hidden_states()
                    if pre_hc_hidden_states is not None:
                        spec_hidden = pre_hc_hidden_states"""
RUNNER_DECODE_ORIG = """            spec_hidden_states = draft_hidden_states
            if hasattr(self.model, "get_mtp_target_hidden_states"):
                pre_hc_hidden_states = self.model.get_mtp_target_hidden_states()
                spec_hidden_states = pre_hc_hidden_states[: draft_hidden_states.size(0)]"""
RUNNER_DECODE_PATCHED = """            spec_hidden_states = draft_hidden_states
            if hasattr(self.model, "get_mtp_target_hidden_states"):
                pre_hc_hidden_states = self.model.get_mtp_target_hidden_states()
                if pre_hc_hidden_states is not None:
                    spec_hidden_states = pre_hc_hidden_states[: draft_hidden_states.size(0)]"""

# A Target needs one contiguous anchor pair; model_runner has three sites, so it
# is handled by a small list of pairs instead.
RUNNER = Target(
    rel="v1/worker/gpu/model_runner.py",
    pristine_md5="62a5f738bebf7181a247f62717cfd482",
    pristine_sha256="aeadc5177c80789112c8e4836639b97e6fbb056711a4e6c81748c7ab9ad805d0",
    patched_md5="2c5433cabb76614273e90c000c182023",
    patched_sha256="cf84ef3fcde9b9f36317714dc1eda58dbc9e64bb4536094f2119fd92a40ddb70",
    orig="", patched="", label="drafter hidden-state fallback",
)
RUNNER_PAIRS = [
    (RUNNER_DUMMY_ORIG, RUNNER_DUMMY_PATCHED),
    (RUNNER_BOUNDARY_ORIG, RUNNER_BOUNDARY_PATCHED),
    (RUNNER_DECODE_ORIG, RUNNER_DECODE_PATCHED),
]


def _read(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def _write_atomic(path: Path, text: str) -> None:
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".ds41mtpbuf2-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _ident(text: str) -> tuple[str, str]:
    b = text.encode("utf-8")
    return hashlib.md5(b).hexdigest(), hashlib.sha256(b).hexdigest()


def _pairs(target: Target) -> list[tuple[str, str]]:
    return RUNNER_PAIRS if target is RUNNER else [(target.orig, target.patched)]


def _state(target: Target, text: str) -> str:
    n_orig = sum(text.count(o) for o, _ in _pairs(target))
    n_patched = sum(text.count(p) for _, p in _pairs(target))
    if n_orig == len(_pairs(target)) and n_patched == 0:
        return "pristine"
    if n_orig == 0 and n_patched == len(_pairs(target)):
        return "patched"
    return f"foreign(orig={n_orig},patched={n_patched})"


def _target_path(root: Path, target: Target) -> Path:
    path = root / target.rel
    if not path.is_file():
        raise SystemExit(f"target not found: {path}")
    return path


def _evict_pyc(path: Path) -> None:
    for pyc in path.parent.glob("__pycache__/*.pyc"):
        if pyc.stem.split(".")[0] == path.stem:
            try:
                pyc.unlink()
            except OSError:
                pass
    prefix = os.environ.get("PYTHONPYCACHEPREFIX")
    if prefix:
        for pyc in Path(prefix).glob(f"**/{path.parent.name}/{path.stem}.*.pyc"):
            try:
                pyc.unlink()
            except OSError:
                pass


def _compile(path: Path) -> None:
    try:
        py_compile.compile(str(path), doraise=True)
    except py_compile.PyCompileError as exc:
        raise SystemExit(f"compile failed: {exc}") from exc


def _apply_text(target: Target, text: str) -> str:
    for old, new in _pairs(target):
        if text.count(old) != 1:
            raise SystemExit(f"{target.rel}: anchor count {text.count(old)} != 1")
        text = text.replace(old, new, 1)
    return text


def _revert_text(target: Target, text: str) -> str:
    for old, new in _pairs(target):
        if text.count(new) != 1:
            raise SystemExit(f"{target.rel}: patched anchor count {text.count(new)} != 1")
        text = text.replace(new, old, 1)
    return text


def apply(root: Path) -> int:
    staged: list[tuple[Path, str, str]] = []
    for target in (MODEL, RUNNER):
        path = _target_path(root, target)
        text = _read(path)
        state = _state(target, text)
        if state == "patched":
            continue
        if state != "pristine":
            print(f"refusing {state}: {path}", file=sys.stderr)
            return 1
        md5, sha = _ident(text)
        if (md5, sha) != (target.pristine_md5, target.pristine_sha256):
            print(f"refusing: {target.rel} pristine bytes do not match the pin\n  md5={md5}\n  sha256={sha}", file=sys.stderr)
            return 1
        new_text = _apply_text(target, text)
        md5, sha = _ident(new_text)
        if (md5, sha) != (target.patched_md5, target.patched_sha256):
            print(f"refusing: {target.rel} patched bytes do not match the pin\n  md5={md5}\n  sha256={sha}", file=sys.stderr)
            return 1
        staged.append((path, text, new_text))
    for path, _, new_text in staged:
        _write_atomic(path, new_text)
        _compile(path)
        _evict_pyc(path)
        print(f"patched: {path}")
    return 0


def revert(root: Path) -> int:
    for target in (MODEL, RUNNER):
        path = _target_path(root, target)
        text = _read(path)
        state = _state(target, text)
        if state == "pristine":
            continue
        if state != "patched":
            print(f"refusing {state}: {path}", file=sys.stderr)
            return 1
        md5, sha = _ident(text)
        if (md5, sha) != (target.patched_md5, target.patched_sha256):
            print(f"refusing: {target.rel} patched bytes do not match the pin\n  md5={md5}\n  sha256={sha}", file=sys.stderr)
            return 1
        new_text = _revert_text(target, text)
        md5, sha = _ident(new_text)
        if (md5, sha) != (target.pristine_md5, target.pristine_sha256):
            print(f"refusing: {target.rel} reverted bytes do not match the pin\n  md5={md5}\n  sha256={sha}", file=sys.stderr)
            return 1
        _write_atomic(path, new_text)
        _compile(path)
        _evict_pyc(path)
        print(f"reverted: {path}")
    return 0


def verify(root: Path, expect: str | None) -> int:
    bad = False
    for target in (MODEL, RUNNER):
        path = _target_path(root, target)
        text = _read(path)
        state = _state(target, text)
        md5, sha = _ident(text)
        print(f"{target.rel}: state={state}\n  path={path}\n  md5={md5}\n  sha256={sha}")
        if expect and state != expect:
            bad = True
        if expect == "patched" and (md5, sha) != (target.patched_md5, target.patched_sha256):
            bad = True
        if expect == "pristine" and (md5, sha) != (target.pristine_md5, target.pristine_sha256):
            bad = True
    return 1 if bad else 0


def show_diff(root: Path) -> int:
    for target in (MODEL, RUNNER):
        path = _target_path(root, target)
        text = _read(path)
        state = _state(target, text)
        print(f"== {target.rel}: state={state}")
        before = text
        if state == "patched":
            before = _revert_text(target, text)
        after = _apply_text(target, before)
        sys.stdout.writelines(difflib.unified_diff(
            before.splitlines(True), after.splitlines(True),
            fromfile=f"{target.rel} (pristine)", tofile=f"{target.rel} (patched)"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vllm-root", default=DEFAULT_VLLM)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--apply", action="store_true")
    g.add_argument("--revert", action="store_true")
    g.add_argument("--verify", action="store_true")
    g.add_argument("--diff", action="store_true")
    ap.add_argument("--expect", choices=("pristine", "patched"))
    args = ap.parse_args()
    root = Path(args.vllm_root)
    if args.apply:
        return apply(root)
    if args.revert:
        return revert(root)
    if args.verify:
        return verify(root, args.expect)
    return show_diff(root)


if __name__ == "__main__":
    raise SystemExit(main())

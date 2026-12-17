#!/usr/bin/env python3
"""Install/revert the DS41-ESCAPE V4.1 literal-tokenization fix.

One model-specific source edit in vllm/tokenizers/deepseek_v41.py: the block
from escape_block.py is APPENDED after the module's original definitions. It
wraps get_deepseek_v41_tokenizer and replaces the dynamic tokenizer class's
apply_chat_template with the 1214 literal-tokenization semantics:
client text that spells an added token stays ordinary text, template markers
remain control tokens, and the eight grounding tokens remain special only in
assistant content/reasoning and tool-call arguments. The prompt's token ids
are returned as soon as any escape was applied, so the generic renderer's
TokensPrompt path carries them and never re-tokenizes the sentinel text.

The edit is appended, not spliced: it changes no pinned existing line, so it
can run after the tokenizer piece cache (which rewrites the same file) without
disturbing that kit's bytes or golden test. The boot installs this kit after
ds41tokencache; if the cache kit is off, it applies to the pristine file. The
verify pins below cover both states.

Usage:
  install.py --apply|--verify|--uninstall|--diff [--vllm-root DIR] [--model-dir DIR]
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import py_compile
import shutil
import sys
from pathlib import Path

DEFAULT_VLLM = "/usr/local/lib/python3.12/dist-packages/vllm"
DEFAULT_MODEL_DIR = "/model"
REL = "tokenizers/deepseek_v41.py"
MARK = "# ---- DS41-ESCAPE ----"

# The tokenizer file states this kit knows how to extend. deepseek_v41.py is
# 5,009 bytes pristine; with the DS41-TOKENCACHE block it is 29,438 bytes.
PIN_PRISTINE_MD5 = "d5044c35d61ad7a4879dc884b5bf8265"
PIN_PRISTINE_SHA = "0afb465c862ae1414f92e410bc8e0a16b918e03728d7ce254f35edbab65952f1"
PIN_TOKENCACHE_MD5 = "aac28cee1ed8779d00e7ce0845333b87"
PIN_TOKENCACHE_SHA = "fa5e648413f3c2243458ae9c338a1ff8ad0c4888c821f480c8dc91427a28f090"

# The exact bytes this kit's block adds, with either base.
PIN_ESCAPE_PRISTINE_MD5 = "f3ec68bebc0dc9a49d17c61d4da606b5"
PIN_ESCAPE_PRISTINE_SHA = "9f7e04216f0b7cf054f9c7656c0de2d207fb951e365353cafdd663003dc7ae02"
PIN_ESCAPE_TOKENCACHE_MD5 = "1cbd76254255be4de3fdf1e9bf2966d5"
PIN_ESCAPE_TOKENCACHE_SHA = "4ee00824efad2d5cb42568c8e508528f9091d3842355330acf6ace294c409625"

BLOCK_FILE = Path(__file__).with_name("escape_block.py")


def digest(text: str) -> tuple[str, str]:
    return hashlib.md5(text.encode()).hexdigest(), hashlib.sha256(text.encode()).hexdigest()


def block_text() -> str:
    text = BLOCK_FILE.read_text()
    if not text.startswith(MARK):
        raise SystemExit("install: escape_block.py does not start with the kit marker")
    if not text.endswith("\n"):
        raise SystemExit("install: escape_block.py does not end with a newline")
    return text


def base_kind(text: str) -> str | None:
    md5, sha = digest(text)
    if (md5, sha) == (PIN_PRISTINE_MD5, PIN_PRISTINE_SHA):
        return "pristine"
    if (md5, sha) == (PIN_TOKENCACHE_MD5, PIN_TOKENCACHE_SHA):
        return "tokencache"
    return None


def expected_final(text: str) -> tuple[str, str, str]:
    kind = base_kind(text)
    if kind is None:
        raise SystemExit(
            "install: base bytes match neither the pristine nor the DS41-TOKENCACHE "
            "pin -- refuse"
        )
    if kind == "pristine":
        return kind, PIN_ESCAPE_PRISTINE_MD5, PIN_ESCAPE_PRISTINE_SHA
    return kind, PIN_ESCAPE_TOKENCACHE_MD5, PIN_ESCAPE_TOKENCACHE_SHA


def patched_text(base: str) -> str:
    return base + "\n" + block_text()


def check_model_dir(model_dir: Path) -> None:
    cfg = model_dir / "config.json"
    if not cfg.is_file():
        raise SystemExit(f"install: missing {cfg}")
    try:
        model_type = json.loads(cfg.read_text()).get("model_type")
    except Exception as exc:
        raise SystemExit(f"install: unreadable {cfg}: {exc}")
    if model_type != "deepseek_v41":
        raise SystemExit(
            f"install: model_type is {model_type!r}, not 'deepseek_v41'; "
            "this patch would never run -- refusing"
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--diff", action="store_true")
    ap.add_argument("--vllm-root", default=DEFAULT_VLLM)
    ap.add_argument("--model-dir", default=DEFAULT_MODEL_DIR)
    args = ap.parse_args()
    path = Path(args.vllm_root) / REL
    if not path.is_file():
        print(f"install: missing {path}", file=sys.stderr)
        return 2
    text = path.read_text()
    md5, sha = digest(text)

    if args.diff:
        if MARK in text:
            print("install: already patched; nothing to diff", file=sys.stderr)
            return 2
        print(
            "".join(
                difflib.unified_diff(
                    text.splitlines(True),
                    patched_text(text).splitlines(True),
                    fromfile="base",
                    tofile="base+ds41escape",
                )
            )
        )
        return 0

    if args.uninstall:
        if MARK not in text:
            print("install: marker absent; nothing to remove")
            return 0
        patch = "\n" + block_text()
        if not text.endswith(patch):
            print(
                "install: DS41-ESCAPE marker present but its appended block does not "
                "end the file -- refusing to guess",
                file=sys.stderr,
            )
            return 2
        base = text[: -len(patch)]
        if base_kind(base) is None:
            print(
                "install: removing DS41-ESCAPE would leave bytes that match neither "
                "the pristine nor the DS41-TOKENCACHE pin -- refusing",
                file=sys.stderr,
            )
            return 2
        tmp = Path(str(path) + ".ds41escape.tmp")
        tmp.write_text(base)
        py_compile.compile(str(tmp), doraise=True)
        tmp.replace(path)
        print("install: removed the DS41-ESCAPE block")
        return 0

    if args.verify:
        if MARK not in text:
            print("install: DS41-ESCAPE marker absent", file=sys.stderr)
            return 2
        if (md5, sha) not in {
            (PIN_ESCAPE_PRISTINE_MD5, PIN_ESCAPE_PRISTINE_SHA),
            (PIN_ESCAPE_TOKENCACHE_MD5, PIN_ESCAPE_TOKENCACHE_SHA),
        }:
            print(
                f"install: NOT the pinned DS41-ESCAPE bytes ({md5}/{sha})",
                file=sys.stderr,
            )
            return 2
        print("install: verify PASS")
        return 0

    if not args.apply:
        print("install: choose --apply|--verify|--uninstall|--diff", file=sys.stderr)
        return 2

    if MARK in text:
        if (md5, sha) not in {
            (PIN_ESCAPE_PRISTINE_MD5, PIN_ESCAPE_PRISTINE_SHA),
            (PIN_ESCAPE_TOKENCACHE_MD5, PIN_ESCAPE_TOKENCACHE_SHA),
        }:
            print(
                f"install: marker present but bytes are not pinned ({md5}/{sha}) -- "
                "refusing",
                file=sys.stderr,
            )
            return 2
        print("install: already patched")
        return 0

    kind, want_md5, want_sha = expected_final(text)
    if not text.endswith("\n"):
        print(
            "install: tokenizer file does not end with a newline -- refusing",
            file=sys.stderr,
        )
        return 2
    check_model_dir(Path(args.model_dir))
    new = patched_text(text)
    got_md5, got_sha = digest(new)
    if (got_md5, got_sha) != (want_md5, want_sha):
        print(
            f"install: generated bytes {got_md5}/{got_sha} do not match the "
            f"{kind} pin {want_md5}/{want_sha} -- refusing",
            file=sys.stderr,
        )
        return 2
    tmp = Path(str(path) + ".ds41escape.tmp")
    tmp.write_text(new)
    py_compile.compile(str(tmp), doraise=True)
    tmp.replace(path)
    print(f"install: applied DS41-ESCAPE on the {kind} base ({got_md5})")
    print("install: verify PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

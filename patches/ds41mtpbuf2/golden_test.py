#!/usr/bin/env python3
"""Desk test for the DSpark MTP-buffer skip + runner fallback. No torch, no GPU.

Copies both targets into a temp tree, applies, checks pins and the three
fallback guards, applies again, reverts, checks pristine pins, and proves a
foreign tree is refused.
"""
from __future__ import annotations

import argparse
import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ds41mtpbuf2_install", HERE / "install.py")
install = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = install
spec.loader.exec_module(install)

INSTALLED_VLLM = Path("/usr/local/lib/python3.12/dist-packages/vllm")


def _source_root(argv: list[str]) -> Path:
    # The launcher passes --vllm-root DIR; the desk also accepts DIR alone.
    # Both spellings are supported.
    ap = argparse.ArgumentParser()
    ap.add_argument("--vllm-root", default=None)
    ap.add_argument("positional", nargs="?", default=None)
    a = ap.parse_args(argv)
    if a.vllm_root and a.positional:
        ap.error("name one vLLM root only: --vllm-root DIR, or DIR alone")
    return Path(a.vllm_root or a.positional or INSTALLED_VLLM)


def _fixture(root: Path, source: Path) -> None:
    for target in (install.MODEL, install.RUNNER):
        dst = root / target.rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / target.rel, dst)


def main() -> int:
    source = _source_root(sys.argv[1:])
    with tempfile.TemporaryDirectory(prefix="ds41mtpbuf2-test-") as tmp:
        root = Path(tmp) / "vllm"
        _fixture(root, source)
        for target in (install.MODEL, install.RUNNER):
            text = (root / target.rel).read_text()
            assert install._state(target, text) == "pristine", f"{target.rel} not pristine"
            assert install._ident(text) == (target.pristine_md5, target.pristine_sha256)
        assert install.apply(root) == 0
        for target in (install.MODEL, install.RUNNER):
            text = (root / target.rel).read_text()
            assert install._state(target, text) == "patched", f"{target.rel} not patched"
            assert install._ident(text) == (target.patched_md5, target.patched_sha256)
        assert install.apply(root) == 0, "apply is not idempotent"
        runner = (root / install.RUNNER.rel).read_text()
        assert runner.count("if pre_hc_hidden_states is not None:") == 3, "fallback guards missing"
        assert install.revert(root) == 0
        for target in (install.MODEL, install.RUNNER):
            text = (root / target.rel).read_text()
            assert install._state(target, text) == "pristine"
            assert install._ident(text) == (target.pristine_md5, target.pristine_sha256)
        (root / install.RUNNER.rel).write_text(
            (root / install.RUNNER.rel).read_text() + "# foreign edit\n"
        )
        assert install.apply(root) != 0, "foreign runner accepted"
    print("golden test: PASS — both targets pristine->patched->pristine; 3 fallbacks; foreign refused")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

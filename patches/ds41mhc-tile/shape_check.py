#!/usr/bin/env python3
"""Assert the mHC promotion is present in the installed tree.

The installer's --verify accepts both the pristine and the patched state, so a plain
verify is not proof that the kit is armed. Require the patched-state line from the
same command; the boot block runs the golden test with --expect patched as well.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--flashinfer-root", default="/usr/local/lib/python3.12/dist-packages/flashinfer")
    a = ap.parse_args(argv)
    r = subprocess.run(
        [sys.executable, str(KIT / "install.py"), "--flashinfer-root", a.flashinfer_root, "--verify"],
        capture_output=True,
        text=True,
        cwd=str(KIT),
        timeout=600,
    )
    out = (r.stdout or "") + (r.stderr or "")
    ok = r.returncode == 0 and ": patched;" in out and "verify: OK" in out
    detail = out.strip().splitlines()[-1] if out.strip() else f"exit {r.returncode}"
    print(f"shape[ds41mhc]: {'PASS' if ok else 'FAIL'} the kit reports the patched state "
          f"in the installed tree: {detail[:160]}")
    print("shape[ds41mhc]: PASS" if ok else "shape[ds41mhc]: FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

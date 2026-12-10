#!/usr/bin/env python3
"""Install the idle trim into the container's site-packages.

Two files, no source patching: the module, and a `.pth` line that makes `site` import
it in every Python process of the container. The module itself decides who runs (pid 1 =
the API server); the engine core and the workers are its children and do nothing.

    python3 install.py --apply            # install
    python3 install.py --apply --uninstall
    python3 install.py                    # report only

Idempotent: a second install writes the same bytes. Exit 0 on success.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE = "ds41trim_boot.py"
PTH = "ds41trim.pth"


def site_packages() -> str:
    try:
        out = subprocess.check_output(
            [sys.executable, "-c", "import site; print(site.getsitepackages()[0])"],
            text=True, timeout=30,
        ).strip().splitlines()[-1].strip()
        if out and os.path.isdir(out):
            return out
    except Exception:
        pass
    for candidate in (
        "/usr/local/lib/python3.12/dist-packages",
        "/usr/lib/python3/dist-packages",
        "/usr/local/lib/python3/dist-packages",
    ):
        if os.path.isdir(candidate):
            return candidate
    raise SystemExit("install: cannot find a site-packages directory")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-packages", default=None)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()
    sp = a.site_packages or site_packages()
    mod_dst, pth_dst = os.path.join(sp, MODULE), os.path.join(sp, PTH)
    if a.uninstall:
        for p in (pth_dst, mod_dst):
            if os.path.exists(p):
                os.remove(p)
                print(f"install: removed {p}")
        return 0
    print(f"install: site-packages {sp}")
    print(f"install: module {'present' if os.path.exists(mod_dst) else 'absent'} · pth {'present' if os.path.exists(pth_dst) else 'absent'}")
    if not a.apply:
        return 0
    shutil.copy2(os.path.join(HERE, MODULE), mod_dst)
    with open(pth_dst, "w", encoding="utf-8") as f:
        f.write("import ds41trim_boot\n")
    print(f"install: wrote {mod_dst} and {pth_dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Install ds41admit by wrapping build_app in vllm/entrypoints/launchers/app.py.

A source patch, not a `.pth`: the middleware has to be added to the FastAPI app the
server builds, and the app is built once, in the API server process, by `build_app`.
Appending to the end of that module runs the wrapper exactly once, after the function
exists.

    python3 install.py --vllm-root …/vllm --apply | --verify | --uninstall
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys

MARK = "# --- ds41admit: hold a new chat at the door while the head has no room ---"
BLOCK = MARK + '''
try:
    import ds41admit_boot as _ds41a
    _ds41a_orig_build_app = build_app

    def build_app(*args, **kwargs):
        _app = _ds41a_orig_build_app(*args, **kwargs)
        return _ds41a.install(_app) or _app

    build_app._ds41admit = True
except Exception as _ds41a_exc:  # noqa: BLE001 - a broken hook must not stop a boot
    import sys as _ds41a_sys
    print(f"[ds41admit] install failed: {_ds41a_exc!r}", file=_ds41a_sys.stderr)
'''


def target(root: str) -> str:
    return os.path.join(root, "entrypoints", "launchers", "app.py")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vllm-root", default="/usr/local/lib/python3.12/dist-packages/vllm")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    a = ap.parse_args()
    path = target(a.vllm_root)
    if not os.path.exists(path):
        print(f"install: {path} is absent", file=sys.stderr)
        return 1
    src = open(path, encoding="utf-8").read()
    installed = MARK in src
    if a.verify:
        if not installed:
            print("install: FAIL — the hook is not in launchers/app.py", file=sys.stderr)
            return 1
        try:
            import vllm.entrypoints.launchers.app as m  # noqa: PLC0415
        except Exception as exc:  # noqa: BLE001
            print(f"install: FAIL — the module does not import ({exc!r})", file=sys.stderr)
            return 1
        if not getattr(m.build_app, "_ds41admit", False):
            print("install: FAIL — hook present but build_app is not wrapped", file=sys.stderr)
            return 1
        print("install: PASS — build_app is wrapped")
        return 0
    if a.uninstall:
        if installed:
            head, _, _ = src.partition(MARK)
            open(path, "w", encoding="utf-8").write(head.rstrip("\n") + "\n")
            print("install: removed the hook")
        return 0
    if not a.apply:
        return 0
    if installed:
        print("install: already patched — nothing to do")
        return 0
    backup = path + ".ds41admit.orig"
    if not os.path.exists(backup):
        shutil.copy2(path, backup)
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n" + BLOCK + "\n")
    print(f"install: appended the hook (backup {backup})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

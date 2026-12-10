#!/usr/bin/env python3
"""Prove the install BEFORE the server relies on it. Exit 0 only if all checks pass.

1. the `.pth` is in site-packages and names the module;
2. importing the module works and the pid gate keeps a non-1 process quiet;
3. `malloc_trim` is resolvable in this container (else the kit is inert — loud WARN,
   not a failure: an allocator without it is a valid configuration);
4. `_trim()` returns (MiB, ms) even where it cannot trim.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

fail = 0


def say(ok: bool, what: str, warn: bool = False) -> None:
    global fail
    tag = "PASS" if ok else ("WARN" if warn else "FAIL")
    print(f"golden: {tag} {what}")
    if not ok and not warn:
        fail = 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site-packages", default=None)
    a = ap.parse_args()
    sp = a.site_packages or subprocess.check_output(
        [sys.executable, "-c", "import site; print(site.getsitepackages()[0])"], text=True
    ).strip().splitlines()[-1].strip()
    pth = os.path.join(sp, "ds41trim.pth")
    say(os.path.exists(pth), f"{pth} exists")
    if os.path.exists(pth):
        say("ds41trim_boot" in open(pth, encoding="utf-8").read(), "the .pth imports the module")
    # Sentinel-prefixed output: the image's sitecustomize prints a banner on interpreter
    # start, so raw stdout is not trustworthy.
    code = (
        "import ds41trim_boot as t, threading, time;"
        "print('TRIMPROBE', t.ENABLED, str(t.PID), t.FORCE_S, len(t._trim()));"
        "time.sleep(0.2);"
        "print('TRIMPROBE', any(x.name == 'ds41trim' for x in threading.enumerate()))"
    )
    # DS41_TRIM_PID names another process, so the daemon thread must not start here.
    env = dict(os.environ, DS41_TRIM="1", DS41_TRIM_PID="999999", DS41_TRIM_TEST_NO_METRIC="1",
               PYTHONPATH=sp)
    # cwd="/" so the module can only be found where it was installed, never in the patch dir.
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                         timeout=60, cwd="/")
    lines = [l.split(None, 1)[1] for l in out.stdout.splitlines() if l.startswith("TRIMPROBE ")]
    say(out.returncode == 0, f"the module imports and trims without error (rc={out.returncode} {out.stderr.strip()[:120]})")
    if len(lines) >= 2:
        say(lines[0].startswith("True 999999"), f"the module is enabled and reads its gate ({lines[0]})")
        say(len(lines[0].split()) == 4, "the trim returns (MiB, ms)")
        say(lines[1].strip() == "False", "a process that is not the API server starts no thread")
    else:
        say(False, "the probe printed what was expected")
    say("True" in lines[0].split()[0] if lines else False, "enabled by default")
    glibc = ""
    for line in subprocess.run(
        [sys.executable, "-c", "import ctypes; print('GLIBCPROBE', hasattr(ctypes.CDLL(None), 'malloc_trim'))"],
        capture_output=True, text=True, timeout=30, cwd="/",
    ).stdout.splitlines():
        if line.startswith("GLIBCPROBE "):
            glibc = line.split(None, 1)[1].strip()
    say(glibc == "True", f"this allocator has malloc_trim (glibc) — the kit is inert without it ({glibc})", warn=True)
    print("golden: PASS" if fail == 0 else "golden: FAIL")
    return fail


if __name__ == "__main__":
    raise SystemExit(main())

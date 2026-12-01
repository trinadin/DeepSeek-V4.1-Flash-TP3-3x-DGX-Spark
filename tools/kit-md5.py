#!/usr/bin/env python3
"""Write or check the staged kit manifest (KIT-MD5; SHA-256 digests).

The manifest covers the runtime payload only: tp3-kit/, patches/, tools/ and
docs/.  config/cluster.env is deliberately excluded because the operator edits
it in place after staging.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

MANIFEST = "KIT-MD5"
COVERED = ("tp3-kit", "patches", "tools", "docs")
SKIP = {".DS_Store", "__pycache__", ".git"}


def files(root: Path):
    for top in COVERED:
        base = root / top
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.name in SKIP or "__pycache__" in p.parts:
                continue
            if p.suffix == ".pyc" or ".git" in p.parts:
                continue
            yield p.relative_to(root).as_posix()


def digest(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write(root: Path) -> int:
    rows = [(digest(root / rel), rel) for rel in files(root)]
    (root / MANIFEST).write_text("".join(f"{d}  {rel}\n" for d, rel in rows))
    print(f"kit-md5: wrote {len(rows)} entries to {root / MANIFEST}")
    return 0


def check(root: Path) -> int:
    mf = root / MANIFEST
    if not mf.is_file():
        print(f"kit-md5: MISSING {mf}", file=sys.stderr)
        return 2
    missing, bad = [], []
    expected = set()
    checked = 0
    for line in mf.read_text().splitlines():
        if not line.strip():
            continue
        want, rel = line.split("  ", 1)
        expected.add(rel)
        p = root / rel
        checked += 1
        if not p.is_file():
            missing.append(rel)
        elif digest(p) != want:
            bad.append(rel)
    extra = sorted(set(files(root)) - expected)
    if missing or bad or extra:
        for rel in extra:
            print(f"kit-md5: EXTRA {rel}", file=sys.stderr)
        for rel in missing:
            print(f"kit-md5: MISSING {rel}", file=sys.stderr)
        for rel in bad:
            print(f"kit-md5: CHANGED {rel}", file=sys.stderr)
        return 2
    print(f"kit-md5: OK ({checked} files)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", action="store_true")
    g.add_argument("--check", action="store_true")
    ap.add_argument("root", nargs="?", default=".")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    return write(root) if a.write else check(root)


if __name__ == "__main__":
    sys.exit(main())

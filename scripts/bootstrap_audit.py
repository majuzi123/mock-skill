#!/usr/bin/env python3
"""Audit entry: run gate.js audit and record the result."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import require_root  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--final", action="store_true")
    ap.add_argument("--rescan", action="store_true")
    args = ap.parse_args()
    root = require_root(args.root)
    gate = root / "preview/tmp/tools/gate.js"
    if not gate.exists():
        raise SystemExit("preview/tmp/tools/gate.js missing; run bootstrap_preview.py")
    cmd = ["node", str(gate), "audit", "--root", str(root)]
    if args.final:
        cmd.append("--final")
    if args.rescan:
        cmd.append("--rescan")
    proc = subprocess.run(cmd)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())

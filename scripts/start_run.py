#!/usr/bin/env python3
"""One command: init run, bootstrap toolchain, and print readiness."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import require_root  # noqa: E402


def run(cmd: list[str]) -> int:
    proc = subprocess.run(cmd)
    return proc.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--pages", action="append", default=[])
    ap.add_argument("--device", default="pc")
    ap.add_argument("--skip-browser", action="store_true")
    args = ap.parse_args()
    root = require_root(args.root)
    scripts = Path(__file__).resolve().parent

    cmd = [sys.executable, str(scripts / "init_run.py"), "--root", str(root), "--device", args.device]
    for page in args.pages:
        cmd += ["--pages", page]
    if run(cmd) != 0:
        return 1
    if run([sys.executable, str(scripts / "bootstrap_preview.py"), "--root", str(root)]) != 0:
        return 1
    ready = [sys.executable, str(scripts / "check_readiness.py"), "--root", str(root)]
    if args.skip_browser:
        ready.append("--skip-browser")
    return run(ready)


if __name__ == "__main__":
    raise SystemExit(main())

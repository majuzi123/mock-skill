#!/usr/bin/env python3
"""S8: re-apply a corrected review result through the review_queue validator."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--input", required=True, help="corrected result JSON")
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    result = load_json(args.input)
    tid = result.get("transitionId")
    if not tid:
        raise SystemExit("result has no transitionId")
    packet = load_json(run / "transition-packets" / f"{tid}.json")
    staged = run / "review-updates"
    staged.mkdir(parents=True, exist_ok=True)
    target = staged / f"{tid}.json"
    shutil.copyfile(args.input, target)
    proc = subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "review_queue.py"),
                           "submit", str(target), "--root", str(root)])
    if proc.returncode == 0:
        print(f"applied review update {tid} rules={len(packet.get('reviewRules') or [])}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())

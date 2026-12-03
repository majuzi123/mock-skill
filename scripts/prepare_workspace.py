#!/usr/bin/env python3
"""Prepare an isolated workspace by cloning or checking out a ref."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import write_json  # noqa: E402


def run(cmd: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise SystemExit(f"command failed: {' '.join(cmd)}\n{proc.stderr.strip()}")
    return proc.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--dest", required=True)
    ap.add_argument("--ref", default=None)
    ap.add_argument("--depth", type=int, default=None)
    args = ap.parse_args()

    dest = Path(args.dest).resolve()
    if dest.exists() and any(dest.iterdir()):
        raise SystemExit(f"destination is not empty: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    clone = ["git", "clone"]
    if args.depth:
        clone += ["--depth", str(args.depth)]
    clone += [args.repo, str(dest)]
    run(clone)
    if args.ref:
        run(["git", "checkout", args.ref], cwd=dest)

    commit = run(["git", "rev-parse", "HEAD"], cwd=dest)
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=dest)
    write_json(dest / "preview/run/workspace-meta.json", {
        "schemaVersion": 1,
        "repo": args.repo,
        "ref": args.ref or branch,
        "commit": commit,
    })
    print(f"workspace ready at {dest} commit={commit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

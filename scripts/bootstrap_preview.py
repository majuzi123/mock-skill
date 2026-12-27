#!/usr/bin/env python3
"""S1：把锁定工具链复制到 <root>/preview/tmp，并生成起步盘点。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import require_root  # noqa: E402

TOOL_FILES = [
    "project-temp.js",
    "gate.js", "shot.js", "render.js", "render-scene.js", "freeze.js", "browser.js", "fonts.js",
    "normalize-snapshot.js", "embed-check.js", "flow.js", "sitemap.js", "load-specs.js", "_lib.js",
]
SCAN_MODES = ["routes", "branches", "clickmap", "navgraph", "fields", "branch-eval"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--force", action="store_true", help="overwrite existing toolchain files")
    args = ap.parse_args()

    root = require_root(args.root)
    skill = Path(__file__).resolve().parent.parent
    tmp = root / "preview/tmp"
    tools_dir = tmp / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    (root / "preview/run/02-inventory").mkdir(parents=True, exist_ok=True)

    copies = [
        (skill / "scripts/preview_scanner.py", tmp / "preview_scanner.py"),
        (skill / "scripts/_lib.py", tmp / "_lib.py"),
        (skill / "scripts/_lib.py", tools_dir / "_lib.py"),
    ]
    for name in TOOL_FILES:
        copies.append((skill / "tools" / name, tools_dir / name))
    # A.2.1 also documents shot.js directly under preview/tmp.
    for name in ("shot.js", "project-temp.js"):
        copies.append((skill / "tools" / name, tmp / name))

    for src, dst in copies:
        if not src.exists():
            raise SystemExit(f"missing toolchain file: {src}")
        if dst.exists() and not args.force:
            continue
        shutil.copyfile(src, dst)

    package = tmp / "package.json"
    if not package.exists():
        package.write_text(json.dumps({
            "name": "preview-toolchain",
            "private": True,
            "version": "1.0.0",
            "type": "commonjs",
            "dependencies": {"playwright-core": "1.49.1"},
        }, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    env = dict(os.environ, PROJECT_ROOT=str(root))
    for mode in SCAN_MODES:
        out = root / "preview/run/02-inventory" / f"{mode}.json"
        subprocess.run(
            [sys.executable, str(tmp / "preview_scanner.py"), mode, "--root", str(root)],
            check=True,
            env=dict(env, JSON_OUT=str(out)),
            stdout=subprocess.DEVNULL,
        )

    print(f"toolchain ready at {tmp}")
    print(f"starter inventory written to {root / 'preview/run/02-inventory'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

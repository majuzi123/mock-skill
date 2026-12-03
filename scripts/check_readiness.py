#!/usr/bin/env python3
"""S1: check the runtime toolchain and write 01-env.json."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import require_root, write_json  # noqa: E402

DEFAULT_FONTS = ["Noto Sans SC", "Source Han Sans SC", "PingFang SC"]


def run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return proc.returncode, proc.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--url", default=None, help="page URL to probe with Playwright")
    ap.add_argument("--viewport", default="1440x900@1")
    ap.add_argument("--allow-font", action="append", default=[])
    ap.add_argument("--skip-browser", action="store_true")
    args = ap.parse_args()

    root = require_root(args.root)
    checks = []
    toolchain = ["preview/tmp/preview_scanner.py", "preview/tmp/shot.js",
                 "preview/tmp/tools/gate.js", "preview/tmp/tools/render.js"]
    for rel in toolchain:
        checks.append({"id": f"file:{rel}", "ok": (root / rel).exists(), "detail": rel})

    for name in ("python3", "node", "npm", "git"):
        checks.append({"id": f"bin:{name}", "ok": shutil.which(name) is not None, "detail": name})

    playwright_ok = False
    probe = {}
    if not args.skip_browser and args.url:
        code, output = run(["node", str(root / "preview/tmp/tools/browser.js"),
                            "--probe", args.url, "--viewport", args.viewport], cwd=root)
        playwright_ok = code == 0
        try:
            probe = json.loads(output.splitlines()[-1])
        except Exception:
            probe = {"error": output[-2000:]}
    elif args.skip_browser:
        playwright_ok = True

    allowed = args.allow_font or DEFAULT_FONTS
    samples = probe.get("samples", []) if playwright_ok else []
    env = {
        "playwrightOk": playwright_ok,
        "buildFresh": True,
        "allowedFonts": allowed,
        "samples": samples,
        "checks": checks,
    }
    write_json(root / "preview/run/01-env.json", env)

    failed = [c["id"] for c in checks if not c["ok"]]
    print(f"readiness ok={not failed and playwright_ok} failed={failed} playwrightOk={playwright_ok}")
    return 0 if not failed and playwright_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""S9: verify that issue evidence images exist and can actually render."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402


def local_candidates(root: Path, ref: str) -> list[Path]:
    return [Path(ref), root / ref, root / "preview" / ref, root / "preview/pages" / ref,
            root / "preview/run/live-evidence" / ref]


def remote_ok(url: str, timeout: float = 10.0) -> tuple[bool, str]:
    try:
        request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "h5-review/1.0"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            ctype = response.headers.get("Content-Type", "")
            return (200 <= response.status < 300 and (ctype.startswith("image/") or not ctype)), f"status={response.status} type={ctype}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--issue", default=None, help="issue JSON containing an evidence list")
    ap.add_argument("--evidence", action="append", default=[])
    ap.add_argument("--check-remote", action="store_true")
    args = ap.parse_args()
    root = require_root(args.root)
    evidence = list(args.evidence)
    if args.issue:
        issue = load_json(args.issue)
        evidence.extend(issue.get("evidence") or issue.get("images") or [])

    results = []
    for ref in evidence:
        ref = str(ref)
        if ref.startswith(("http://", "https://")):
            ok, detail = remote_ok(ref) if args.check_remote else (False, "remote not checked (use --check-remote)")
            results.append({"ref": ref, "kind": "remote", "ok": ok, "detail": detail})
            continue
        found = next((c for c in local_candidates(root, ref) if c.is_file()), None)
        if not found:
            results.append({"ref": ref, "kind": "local", "ok": False, "detail": "not found"})
            continue
        try:
            from PIL import Image
            with Image.open(found) as image:
                size = image.size
                image.verify()
            ok, detail = True, f"size={size[0]}x{size[1]}"
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"unreadable: {exc}"
        results.append({"ref": ref, "kind": "local", "ok": ok, "detail": detail,
                        "file": found.relative_to(root).as_posix() if found.is_relative_to(root) else found.name})

    ok = bool(results) and all(item["ok"] for item in results)
    report = {"schemaVersion": 1, "ok": ok, "checked": results}
    write_json(root / "preview/run/issue-evidence-check.json", report)
    for item in results:
        if not item["ok"]:
            print(f"FAIL {item['ref']}: {item['detail']}", file=sys.stderr)
    print(f"issue-evidence ok={ok} checked={len(results)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

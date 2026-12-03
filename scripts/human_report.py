#!/usr/bin/env python3
"""S8/S9: render a deterministic human-readable run report."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_text  # noqa: E402


def maybe(root: Path, rel: str) -> dict | None:
    path = root / rel
    return load_json(path) if path.exists() else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", default="preview/run/human-report.md")
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    scope = maybe(root, "preview/run/00-scope.json") or {}
    audit = maybe(root, "preview/run/AUDIT.json") or {}
    coverage = maybe(root, "preview/run/coverage-report.json") or {}
    reproduction = maybe(root, "preview/run/reproduction-gate.json") or {}
    component = maybe(root, "preview/run/component-layout-audit.json") or {}
    interaction = maybe(root, "preview/run/interaction-logic-audit.json") or {}
    style = maybe(root, "preview/run/style-deps.json") or {}
    findings = (maybe(root, "preview/run/ai-findings.json") or {}).get("findings", [])

    lines = ["# H5 interaction review report", ""]
    lines.append(f"- pages: {len(scope.get('pages') or [])}")
    lines.append(f"- device: {scope.get('device', '')}")
    lines.append(f"- audit: ok={audit.get('ok')} bodySha256={audit.get('bodySha256', '')}")
    tc = coverage.get("transitionCoverage") or {}
    sc = coverage.get("stepCoverage") or {}
    lines.append(f"- transition coverage: {tc.get('reviewed', 0)}/{tc.get('total', 0)}")
    lines.append(f"- step coverage: {sc.get('reviewed', 0)}/{sc.get('total', 0)}")
    lines.append(f"- component layout audit: ok={component.get('ok')}")
    lines.append(f"- interaction logic audit: ok={interaction.get('ok')}")
    lines.append(f"- style deps: missingCss={style.get('missingCss', [])}")
    lines.append(f"- reproduction gate: ok={reproduction.get('ok')} blocked={reproduction.get('blocked')}")
    lines.append("")

    lines.append("## Findings")
    if not findings:
        lines.append("- none")
    for finding in sorted(findings, key=lambda f: f.get("id") or ""):
        live = (finding.get("liveCheck") or {}).get("status", finding.get("liveStatus") or "missing")
        lines.append(f"- {finding.get('id')} [{finding.get('severity')}/{finding.get('confidence')}] "
                     f"{finding.get('title')} live={live}")
    lines.append("")

    issues = []
    for name, report in (("component", component), ("interaction", interaction), ("reproduction", reproduction)):
        for issue in report.get("issues") or []:
            issues.append(f"- {name}: {issue}")
    lines.append("## Open gate issues")
    lines.extend(issues or ["- none"])
    lines.append("")

    write_text(root / args.out, "\n".join(lines))
    print(f"report written to {root / args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

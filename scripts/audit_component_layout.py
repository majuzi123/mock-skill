#!/usr/bin/env python3
"""S8: require component-layout pass observations to name the concrete layout facts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, load_transition_results, require_root, write_json  # noqa: E402

COMPONENT_WORDS = ("弹窗", "抽屉", "编辑器", "工具栏", "浮层", "菜单", "表单", "分页")
LAYOUT_RULES = {"UX-04", "UX-05", "UX-06"}
ORIENTATION = ("横排", "纵排", "横向", "纵向", "同一行", "换行")
TYPE_SIZE = ("字号", "字体大小", "字号协调", "字重")
BOUNDARY = ("边界", "溢出", "遮挡", "贴边", "截断", "溢出屏幕", "超出")


def missing_facets(observation: str) -> list[str]:
    missing = []
    if not any(w in observation for w in ORIENTATION):
        missing.append("orientation")
    if not any(w in observation for w in TYPE_SIZE):
        missing.append("type-size")
    if not any(w in observation for w in BOUNDARY):
        missing.append("boundary")
    if "控件组" not in observation and "控件" not in observation:
        missing.append("control-group")
    return missing


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    results = load_transition_results(root)
    issues = []
    checked = 0

    for path in sorted((run / "transition-packets").glob("*.json")):
        packet = load_json(path)
        tid = packet.get("transitionId")
        text = " ".join(str(v) for v in (packet.get("transition") or {}).values())
        if not any(w in text for w in COMPONENT_WORDS):
            continue
        result = results.get(tid)
        if not result:
            continue
        checked += 1
        for item in result.get("ruleResults") or []:
            if item.get("ruleId") not in LAYOUT_RULES or item.get("status") != "pass":
                continue
            observation = str(item.get("observation") or "").strip()
            facets = missing_facets(observation)
            if facets:
                issues.append({
                    "transitionId": tid,
                    "ruleId": item.get("ruleId"),
                    "missing": facets,
                    "observation": observation,
                })

    report = {"schemaVersion": 1, "ok": not issues, "checkedTransitions": checked, "issues": issues}
    write_json(run / "component-layout-audit.json", report)
    for issue in issues:
        print(f"FAIL {issue['transitionId']} {issue['ruleId']} missing={issue['missing']}", file=sys.stderr)
    print(f"component-layout ok={report['ok']} checked={checked} issues={len(issues)}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

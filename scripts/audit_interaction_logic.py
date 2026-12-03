#!/usr/bin/env python3
"""S8: verify every action-bearing transition answered its action obligations."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, load_transition_results, require_root, write_json  # noqa: E402

OBLIGATIONS = {
    "submit": ["重复提交", "结果刷新", "失败保留", "取消"],
    "execute": ["对象", "幂等", "进度", "恢复", "追溯"],
    "delete": ["影响范围", "二次确认", "取消", "失败恢复"],
    "upload": ["格式", "大小", "失败", "重试", "部分成功"],
    "batch": ["选择范围", "全选", "部分失败", "取消"],
    "query": ["条件保留", "分页", "空结果", "错误恢复"],
    "navigation": ["入口", "返回", "上下文保留"],
}
VALID_STATUS = {"pass", "finding", "not-applicable", "insufficient-evidence", "needs-runtime-check"}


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
        types = (packet.get("interactionLogic") or {}).get("actionTypes") or []
        if not types:
            continue
        result = results.get(tid)
        if not result:
            continue
        checked += 1
        checks = (result.get("interactionLogic") or {}).get("checks") or result.get("interactionChecks") or []
        answered = " ".join(str(c.get("question") or "") for c in checks)
        for action_type in types:
            for obligation in OBLIGATIONS.get(action_type, []):
                if obligation not in answered:
                    issues.append({"transitionId": tid, "type": action_type, "missing": obligation})
        for check in checks:
            if check.get("status") not in VALID_STATUS:
                issues.append({"transitionId": tid, "type": "check", "missing": f"illegal-status:{check.get('status')}"})
            if not str(check.get("observation") or "").strip() and check.get("status") != "not-applicable":
                issues.append({"transitionId": tid, "type": "check", "missing": "observation"})

    report = {"schemaVersion": 1, "ok": not issues, "checkedTransitions": checked, "issues": issues}
    write_json(run / "interaction-logic-audit.json", report)
    for issue in issues[:50]:
        print(f"FAIL {issue['transitionId']} {issue['type']} missing={issue['missing']}", file=sys.stderr)
    print(f"interaction-logic ok={report['ok']} checked={checked} issues={len(issues)}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""S8: attach source anchors, page goals and obligations to each packet."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402

OBLIGATIONS = {
    "submit": ["重复提交", "结果刷新", "失败保留", "取消"],
    "execute": ["对象/环境/版本", "幂等", "进度", "恢复", "追溯"],
    "delete": ["影响范围", "二次确认", "取消", "失败恢复"],
    "upload": ["格式", "大小", "失败", "重试", "部分成功"],
    "batch": ["选择范围", "全选", "部分失败", "取消"],
    "query": ["条件保留", "分页", "空结果", "错误恢复"],
    "navigation": ["入口", "返回", "上下文保留"],
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    bundle = load_json(run / "interaction-bundle.json")
    knowledge = load_json(run / "scene-knowledge.json") if (run / "scene-knowledge.json").exists() else {}
    if not knowledge and (root / "preview/scene-knowledge.json").exists():
        knowledge = load_json(root / "preview/scene-knowledge.json")

    actions_by_page: dict[str, list] = {}
    for action in bundle.get("actions", []):
        actions_by_page.setdefault(action.get("page"), []).append(action)

    goals_by_page: dict[str, list] = {}
    for goal in knowledge.get("goals", []):
        for page in goal.get("pageHints", []):
            goals_by_page.setdefault(page, []).append(goal.get("goalId"))

    updated = 0
    for path in sorted((run / "transition-packets").glob("*.json")):
        packet = load_json(path)
        page = packet.get("transition", {}).get("pageId")
        packet["sourceAnchors"] = sorted({a.get("source") for a in actions_by_page.get(page, []) if a.get("source")})
        packet["pageGoals"] = sorted(goals_by_page.get(page, []))
        types = packet.get("interactionLogic", {}).get("actionTypes", [])
        packet["interactionLogic"]["obligations"] = sorted({q for t in types for q in OBLIGATIONS.get(t, [])})
        if packet["pageGoals"]:
            packet["goalContext"] = packet["pageGoals"]
        elif packet.get("reviewPriority") == "interaction-first":
            packet.setdefault("instructions", []).append("未映射到用户目标：结论必须标 insufficient-evidence。")
        write_json(path, packet)
        updated += 1
    print(f"enriched {updated} packets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""S8: generate UX rules, transitions, transition packets and ledger."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json  # noqa: E402

RULES = [
    ("UX-01", "任务与场景", "用户是否知道在哪里、为什么来、下一步是什么"),
    ("UX-02", "可发现性", "主操作、次操作、入口是否可见可理解"),
    ("UX-03", "视觉层级", "标题、主操作、关键信息、辅助信息层级是否正确"),
    ("UX-04", "视觉语言", "颜色、字号、字重、图标、控件形态和状态样式是否统一"),
    ("UX-05", "布局与空间", "分组、对齐、留白、密度、弹窗尺寸是否合理"),
    ("UX-06", "尺寸与溢出", "截断、重叠、贴边、滚动陷阱、窄屏不可用"),
    ("UX-07", "导航与定位", "面包屑、返回、页签、跨页跳转是否可预测"),
    ("UX-08", "文案与术语", "标题、按钮、提示、错误文案是否明确统一"),
    ("UX-09", "数据相关性", "数据是否足够做当前决策"),
    ("UX-10", "数据可读性", "表头、数字、单位、空值、零、状态、时间、长文本"),
    ("UX-11", "输入与选择", "标签、默认值、必填、约束、校验时机、回显"),
    ("UX-12", "操作反馈", "loading、disabled、成功、失败、防重复提交"),
    ("UX-13", "恢复与容错", "失败、取消、返回是否可用，是否保留工作"),
    ("UX-14", "状态与上下文", "筛选、分页、选中项、版本、环境、展开状态是否保留"),
    ("UX-15", "一致性", "同一对象、状态、操作、返回方式是否一致"),
    ("UX-16", "可访问性", "颜色是否唯一线索、对比度、焦点、键盘、命名、点击区域"),
    ("UX-17", "风险与确认", "删除、停止、重跑、批量、外跳是否有确认和范围说明"),
    ("UX-18", "效率", "常用任务是否步骤过多、重复录入、缺少默认值"),
    ("UX-19", "可信与可追溯", "更新时间、数据来源、操作人、任务身份、异步进度"),
    ("UX-20", "边界状态", "默认、空、加载、禁用、部分成功、失败、无权限、超时"),
]
BASELINE_PRIORITY = ["正常态", "默认态", "初始", "列表", "空列表"]
RULES_JSON = [{"ruleId": r[0], "name": r[1], "question": r[2]} for r in RULES]


def action_types(text: str) -> list[str]:
    mapping = {
        "提交": "submit", "保存": "submit",
        "删除": "delete", "停用": "delete", "清空": "delete",
        "上传": "upload", "导入": "upload",
        "执行": "execute", "重跑": "execute",
        "批量": "batch",
        "查询": "query", "筛选": "query", "搜索": "query",
        "跳转": "navigation", "导航": "navigation", "进入": "navigation", "打开": "navigation",
    }
    return sorted({value for key, value in mapping.items() if key in text})


def baseline(screenshots: list[dict]) -> dict | None:
    if not screenshots:
        return None
    labels = {s["label"]: s for s in screenshots}
    for name in BASELINE_PRIORITY:
        if name in labels:
            return labels[name]
    return screenshots[0]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    bundle = load_json(run / "interaction-bundle.json")

    write_json(run / "ux-rules.json", {"rules": RULES_JSON})

    raw = []
    for node in bundle["nodes"]:
        base = baseline(node["screenshots"])
        if base:
            raw.append({"type": "visual-state", "page": node["id"], "from": base, "to": base,
                        "action": "基准视觉状态", "confidence": "assertion-backed"})
        for shot in node["screenshots"]:
            if base and shot["file"] == base["file"]:
                continue
            assertions = {a.get("scene") or a.get("id"): a for a in node.get("assertions", [])}
            conf = "assertion-backed" if (assertions.get(shot["label"]) or {}).get("ok") else "candidate"
            raw.append({"type": "visual-state-change", "page": node["id"], "from": base, "to": shot,
                        "action": f"触发「{shot['label']}」", "confidence": conf})
    nodes_by_id = {n["id"]: n for n in bundle["nodes"]}
    for edge in bundle["edges"]:
        src = nodes_by_id.get(edge["from"])
        dst = nodes_by_id.get(edge["to"])
        if not src or not dst:
            continue
        raw.append({"type": "source-navigation", "page": edge["from"],
                    "from": baseline(src["screenshots"]), "to": baseline(dst["screenshots"]),
                    "action": f"执行源码中定义的页面跳转或页内参数切换（{edge['from']} -> {edge['to']}）",
                    "confidence": "source-proven", "edgeId": edge["id"],
                    "actionEvidence": edge.get("evidence", []), "sourceEvidence": edge.get("evidence", [])})

    raw.sort(key=lambda t: (t["page"], t["type"], t["from"]["file"] if t.get("from") else "",
                            t["to"]["file"] if t.get("to") else "", t.get("edgeId", "")))
    packets_dir = run / "transition-packets"
    packets_dir.mkdir(parents=True, exist_ok=True)
    transitions = []
    ledger = []
    for index, item in enumerate(raw, start=1):
        tid = f"TR-{index:04d}"
        images = []
        for shot in (item.get("from"), item.get("to")):
            if shot:
                ref = f"pages/{shot['file'].split('pages/', 1)[-1]}"
                if ref not in images:
                    images.append(ref)
        types = action_types(item.get("action", ""))
        transition = {"id": tid, "type": item["type"], "pageId": item["page"],
                      "action": item["action"], "confidence": item["confidence"]}
        if item.get("edgeId"):
            transition["edgeId"] = item["edgeId"]
        packet = {
            "schemaVersion": 1,
            "transitionId": tid,
            "reviewPriority": "interaction-first" if types else "visual-first",
            "goalContext": [],
            "transition": transition,
            "assertions": [],
            "imagesToInspect": images,
            "reviewRules": [r["ruleId"] for r in RULES_JSON],
            "interactionLogic": {"actionTypes": types, "checks": []},
            "instructions": [
                "必须实际读取 imagesToInspect 中的 PNG 像素；只读文件名不算完成。",
                "分别检查转换前、转换后以及两者之间的任务连续性。",
                "按规则逐条回答；不适用也要写 not-applicable 和理由。",
            ],
            "requiredOutput": {"verdict": ["pass", "finding", "insufficient-evidence", "needs-runtime-check"]},
        }
        write_json(packets_dir / f"{tid}.json", packet)
        transitions.append(transition)
        ledger.append({"transitionId": tid, "status": "pending", "findings": []})

    write_json(run / "transitions.json", {"transitions": transitions})
    write_json(run / "transition-review-ledger.json", {"schemaVersion": 1, "entries": ledger})
    write_json(run / "coverage-report.json", {
        "schemaVersion": 1,
        "transitionCoverage": {"total": len(transitions), "reviewed": 0},
        "stepCoverage": {"total": 0, "reviewed": 0},
    })
    print(f"packets={len(transitions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

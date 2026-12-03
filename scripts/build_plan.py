#!/usr/bin/env python3
"""S4：根据范围、盘点和规格生成确定性的 preview/PLAN.md。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, load_ledger, require_root, stage_status, write_text  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    scope = load_json(run / "00-scope.json")
    inv = {
        name: (load_json(run / "02-inventory" / f"{name}.json")
               if (run / "02-inventory" / f"{name}.json").exists() else {})
        for name in ("routes", "branches", "clickmap", "navgraph", "fields", "branch-eval")
    }
    specs = {}
    for path in sorted((root / "preview/specs").rglob("*.json")):
        spec = load_json(path)
        if spec.get("page"):
            specs[spec["page"]] = spec
    env = load_json(run / "01-env.json") if (run / "01-env.json").exists() else {}
    ledger = load_ledger(root)

    pages = list(scope.get("pages") or [])
    lines = ["# 本次走查计划", ""]
    lines += ["## 范围与环境", "",
              f"- 设备：{scope.get('device', '')}",
              f"- 视口：{json.dumps(scope.get('viewports', {}), ensure_ascii=False, sort_keys=True)}",
              f"- 范围页面：{len(pages)}",
              f"- 排除页面：{len(scope.get('excluded') or [])}",
              f"- 挂载点：{(scope.get('ownership') or {}).get('mount', '')}",
              f"- Playwright：{env.get('playwrightOk')}",
              f"- 字体：{', '.join(env.get('allowedFonts') or [])}",
              ""]

    lines += ["## 页面与预估", "", "| 页面 | 页键 | 主流 | 边界 | 变化轴 | 覆盖方式 |", "|---|---|---|---|---|---|"]
    missing_specs = []
    for page in pages:
        spec = specs.get(page)
        if not spec:
            missing_specs.append(page)
            lines.append(f"| {page} | {scope.get('pageKeys', {}).get(page, '')} | 缺规格 | 缺规格 | - | - |")
            continue
        est = (spec.get("estimate") or {}).get("expected") or {}
        lines.append(
            f"| {page} | {scope.get('pageKeys', {}).get(page, '')} | "
            f"{est.get('main', '?')} | {est.get('edge', '?')} | "
            f"{(spec.get('estimate') or {}).get('axis', '')} | "
            f"{(spec.get('estimate') or {}).get('coverage', '')} |"
        )
    lines.append("")

    branch_ids = [b.get("id") for b in (inv["branches"].get("branches") or []) if b.get("id")]
    owned = set()
    for spec in specs.values():
        for scene in spec.get("scenarios") or []:
            owned.update(scene.get("covers") or [])
        for item in spec.get("blocked") or []:
            if item.get("branchId"):
                owned.add(item["branchId"])
    unowned = sorted(set(branch_ids) - owned)
    eval_ids = {r.get("id") for r in (inv["branch-eval"].get("results") or [])}
    missing_eval = sorted(set(branch_ids) - eval_ids)

    lines += ["## 缺失与阻塞", ""]
    if missing_specs:
        lines.append(f"- 缺规格页面：{', '.join(missing_specs)}")
    if unowned:
        lines.append(f"- 无归属分支：{len(unowned)} 个，例如 {', '.join(unowned[:5])}")
    if missing_eval:
        lines.append(f"- 分支求值未覆盖：{len(missing_eval)} 个")
    if not (inv["navgraph"].get("edges")):
        lines.append("- navgraph 为空：需要项目专用扫描器，否则无法证明跳转闭包")
    if not (inv["fields"].get("fields")):
        lines.append("- fields 为空：需要项目专用扫描器，否则无法证明字段喂养")
    if not lines[-1].startswith("-"):
        lines.append("- 暂无脚本可识别的缺失项")
    lines.append("")

    lines += ["## 需要人工确认", ""]
    boundary = [e.get("page") for e in scope.get("excluded") or [] if e.get("boundary")]
    if boundary:
        lines.append(f"- 边界页：{', '.join(boundary)}")
    if not (scope.get("diagrams") or {}).get("asked"):
        lines.append("- 尚未确认是否需要流程图/总图/分区图")
    lines.append("- 页面边界、业务预期、issue 采纳、MR 合并和发布由人负责")
    lines.append("")

    lines += ["## 工具链与启动", "",
              f"- Node 脚本目录：preview/tmp/tools",
              f"- 渲染命令：node preview/tmp/tools/render-scene.js --root . --page <页面> --scene <场景> --url <本地页面URL>",
              f"- 截图命令：node preview/tmp/tools/render.js --root .",
              f"- 审计命令：node preview/tmp/tools/gate.js audit --root .",
              f"- 当前阶段：{ledger.get('currentStage')}",
              ""]

    write_text(root / "preview/PLAN.md", "\n".join(lines))
    print(f"plan written to {root / 'preview/PLAN.md'} pages={len(pages)} missingSpecs={len(missing_specs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

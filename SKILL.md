---
name: h5-interaction-review
description: 从源码盘点、真实页面还原、离线快照、真实站校准到 UX 审查与现场复现的 H5/PC 前端交互质量走查。用于需要页面状态覆盖、带证据的交互/UX 结论，或可审计审查流程而不是临时点点的任务。
metadata:
  short-description: 源码盘点 + 真实页面还原的 H5 交互走查
---

# H5 交互走查

把一个 H5 前端变成可审计的证据链：

```text
源码 -> 页面/条件/点击/跳转/字段盘点 -> 场景规格 -> mock 驱动的真实渲染
     -> 离线快照 + PNG -> 真实站校准 -> UX 审查包 -> 现场复现 -> issue/修复/回归
```

最终交付不是截图，而是一份能回答“查了什么、为什么这么判、证据是什么、还缺什么”的记录。

## 不可违反的规则

1. 源码是事实来源；图片是证据，不是猜测。
2. 状态按用户可见差异拆，不按每个代码分支机械拆。
3. mock 只控制输入，绝不替换页面结构、样式或交互实现。
4. 快照必须能离线打开，并且和 PNG 在布局上逐像素对应。
5. 真实站校准必须有脱敏证据和可解释的保真度分数。
6. 审查必须实际打开引用的图片；只写文件名不算完成。
7. finding 必须经过现场复现，或明确标为 `static-proven`。
8. 只有人工确认的问题才能进入实现。
9. 修复后要对完整状态集回归，不能只回归被改页面。
10. 任何“完成/全量”声明都必须有扫描器、门禁和可核验证据支撑。

## 阶段与门禁

| 阶段 | 名称 | 主要产物 | 通过条件 |
|---|---|---|---|
| S0 | 锁范围 | `preview/run/00-scope.json` | 设备、视口、页面、挂载点、证据仓、页键、重扫命令齐全 |
| S1 | 环境 | `preview/run/01-env.json`、`preview/tmp/` | Playwright 能开页面、服务/构建可用、字体通过 |
| S2 | 盘点 | `preview/run/02-inventory/*.json` | 五份盘点有非空 `scanner`，ID 稳定，能重扫 |
| S3 | 规格 | `preview/specs/<页面>.json` | 每个分支有归属，每页有主流/边界两档预估 |
| S3b | 分支求值 | `branch-eval.json` | 覆盖全部分支 ID，结果可追溯 |
| S4 | 计划 | `preview/PLAN.md` | `gate.js plan` 退出 0 |
| S5 | 溯源 | `preview/run/sources/<页面>.json` | 主流场景每条可见文案都有可核验 `from` |
| S6 | 渲染 | `snapshots/*.html`、`pages/*.png`、`assertions/*` | 主流场景齐全，动作场景断言 `ok: true` |
| S6b | 真实站校准 | `live-calibration.json`、`fidelity-report.json` | 每页真实校准或合法豁免，保真度达标 |
| S7 | 审计 | `preview/run/AUDIT.json` | `gate.js audit` 连续两次通过且 `bodySha256` 一致 |
| S8 | UX 审查 | `transition-packets/`、`ai-findings.json` | 每个 packet 都有看图后的规则结论 |
| S8.5 | 现场复现 | `liveCheck` | 每条 finding 有确定状态和证据 |
| S9 | 修复与回归 | issue、MR、发布、正式站验证 | 只有合入、发布、现网验证后才关闭 |

不能跳阶段。`update_stage.py` 会检查依赖；门禁失败时退回产生该产物的阶段，而不是退回审计。

## 角色

- **固定程序**（脚本）：路由/分支/点击扫描、截图、门禁、ID 生成、集合差。同样输入必须逐字相同。
- **Agent**：解释条件含义、合并等价状态、准备业务数据、看图和源码判断 UX 问题。
- **人**：页面边界、业务预期、issue 采纳、MR 合入、发布。

Agent 写的脚本，只有在有测试、正负样本、重跑一致性检查和已知限制记录后，才算固定程序。

## 入口

从目标前端仓根目录执行：

```bash
python3 <skill>/scripts/init_run.py --root . --pages src/views/home
python3 <skill>/scripts/bootstrap_preview.py --root .
python3 <skill>/scripts/check_readiness.py --root .
python3 <skill>/scripts/build_plan.py --root .
node preview/tmp/tools/gate.js plan --root .
node preview/tmp/tools/gate.js audit --root .
node preview/tmp/tools/gate.js audit --root . --final --rescan
node preview/tmp/tools/render-scene.js --root . --page <页面> --scene <场景> --url <本地页面URL>
```

JSON 里的路径一律是项目根相对路径。绝对路径只允许出现在 `00-scope.json.projectRoot` 和日志里。

## 参考文档

只读当前阶段需要的内容：

- `README.md` — 项目总览、目录、快速开始、验证与试点。
- `references/workflow.md` — 阶段机、角色分工、失败退回。
- `references/scope.md` — S0 结构、页键算法、确定性规则。
- `references/inventory.md` — S2 扫描器契约和五份盘点。
- `references/spec.md` — S3/S3b 场景、动作、断言、阻断原因。
- `references/render.md` — S6 mock 顺序、动作、序列化、快照、PNG。
- `references/live-fidelity.md` — S6b 校准、阈值、豁免。
- `references/review.md` — S8 审查包与提交拒绝规则。
- `references/ux-rules.md` — 20 条 UX 规则（中文权威表）。
- `references/reproduction.md` — S8.5 六种状态、队列、门禁、issue 资格。
- `references/failure-modes.md` — 常见错误与门禁如何发现。
- `references/scripts-index.md` — 脚本表、确定性边界、已知限制。

## 已知未实现

- `state/*.cjs` 状态分析模块未实现；附录 A 将其标为可选窄子集，本 Skill 不提供状态模型保证。
- `preview/tmp/flows/*.js`、`_sitemap.js` 的生成器未实现；`flow.js`、`sitemap.js` 只消费已有定义。
- `render-scene.js` 不自动生成字段翻译 `roundtrip/<page>.json`；`mapping: true` 时必须由项目脚本或 Agent 写出并通过 `gate.js audit`。
- Hoppscotch 类 monorepo 的完整 mock 渲染未跑通；现有试点是只读线上校准 + 冷冻快照，不能当作 S6 mock 证据。
- 未实现的能力不会在门禁里假装通过：缺少对应产物时 `--final` 直接失败。

## 不在范围内

本 Skill 只覆盖 PC/手机 H5 前端。LiteApp、原生渲染器和其他宿主形态不在范围内。
它不会自动判断业务正确性、严重级别、issue 采纳、合并或发布。

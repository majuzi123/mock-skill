# 脚本总索引

“确定性”只表示同样输入得到同样输出，不表示结果正确。未列入本表的脚本不作为交付证据。

## 编排与门禁

| 脚本 | 作用 | 确定性 | 输入 | 输出 | 已知限制 | 测试 |
|---|---|---|---|---|---|---|
| `scripts/init_run.py` | 创建 run 目录、manifest、阶段账本、范围骨架 | 确定性 | CLI/仓库 | `00-scope.json`、账本 | 需要确认过的范围事实 | `test_scope.py` |
| `scripts/start_run.py` | 一次完成 init + readiness | 确定性 | CLI | run + readiness | 网络/权限会阻塞 | smoke |
| `scripts/prepare_workspace.py` | 克隆/检出隔离工作区 | 确定性 | 仓库 URL/commit | workspace | 需要网络 | smoke |
| `scripts/bootstrap_preview.py` | 拷贝工具链、生成起步盘点 | 确定性 | root | `preview/tmp/`、inventory | 起步器不代表完整扫描 | `test_scanner_determinism.py` |
| `scripts/build_plan.py` | 生成 `preview/PLAN.md` | 确定性 | scope/inventory/specs | `PLAN.md` | 缺失项只报已编码规则 | `test_render_gate.py` |
| `scripts/preview_scanner.py` | 起步扫描路由、分支、点击 | 确定性 | 源码树 | 5 份 JSON | navgraph/fields 为空 | `test_scanner_determinism.py` |
| `scripts/check_readiness.py` | 检查 Python/Node/Git/浏览器/工具链 | 确定性 | root | `01-env.json` | 只检查已编码条件 | `test_render_gate.py` |
| `scripts/build_page_scope.py` | 从 routes + 用户页面构建 scope | 确定性 | routes/CLI | `00-scope.json` | 需要先有 routes | `test_scope.py` |
| `scripts/build_page_use_cases.py` | 从 scope 生成页面级用例 | 确定性 | scope | `use-cases.json` | 业务语义仍需复核 | `test_scope.py` |
| `scripts/check_review_context.py` | 检查审查上下文覆盖 | 确定性 | bundle | coverage | 只核已声明维度 | `test_review_queue.py` |
| `scripts/update_stage.py` | 推进阶段，拒绝越级 | 确定性 | 账本 | 账本 | 阶段依赖写死 | `test_scope.py` |
| `scripts/validate_run.py` | 校验账本和产物索引 | 确定性 | run 目录 | report | 不能证明业务正确 | `test_scope.py` |
| `scripts/finalize_run.py` | 收口 run，写索引 | 确定性 | run 目录 | `run-index.json` | — | `test_scope.py` |
| `scripts/bootstrap_audit.py` | 审计入口 | 确定性 | root | AUDIT 骨架 | — | `test_render_gate.py` |
| `tools/gate.js` | plan/audit 集合差 | 确定性 | root | 退出码、AUDIT | 只检查已编码项 | `test_negative.py` |
| `scripts/selftest_guards.py` | 自测门禁规则 | 确定性 | 仓库 | 退出码 | 只覆盖已写测试 | `test_negative.py` |

## 渲染与保真

| 脚本 | 作用 | 确定性 | 已知限制 |
|---|---|---|---|
| `tools/render-scene.js` | 安装 mock、打开真实前端、执行动作、断言、检查主流场景溯源、序列化、normalize、写 `assertions/<page>.json`、出快照和 PNG | 确定性 | 不自动做字段翻译 roundtrip；纯 CSS `:hover` 写回和 `shotViewport` 浮层策略未实现；`--allow-missing-sources` 仅用于 smoke，不用于交付 |
| `tools/shot.js` | 打开已有快照并截图 | 确定性 | 不建页面、不点击、不 mock |
| `tools/render.js` | 按 specs 批量重截已有快照 | 确定性 | 需要先用 render-scene 生成快照 |
| `tools/normalize-snapshot.js` | 修复被提升的布局/列表/页头/图片；被 `render-scene.js` 在出图前调用 | 确定性 | 只处理已识别 DOM 问题；统计写入 render-scene 报告 |
| `tools/fonts.js` | 字体栈与回退 | 确定性 | 需要字体文件存在 |
| `tools/browser.js` | 解析锁定版 Playwright/Chromium | 确定性 | 需要 lockfile 安装 |
| `tools/embed-check.js` | 检查 PDF 图片是否被降采样 | 确定性 | 只比宽度 |
| `tools/flow.js` | 业务流程图 PDF | 确定性 | 需要流程定义 + 截图 |
| `tools/sitemap.js` | 页面关系总图 PDF | 确定性 | 需要 navgraph + sitemap + 截图 |
| `tools/load-specs.js` | 读取并检查 specs | 确定性 | — |
| `scripts/check_live_fidelity.py` | 校验校准记录 | 确定性 | 不采集真实站 |

## 可选状态模块（未实现）

附录 A 的 `state/*.cjs` 是可选、窄子集能力，本仓库**没有实现**：

| 脚本 | 状态 | 说明 |
|---|---|---|
| `state/analyze.cjs`、`state/construct.cjs`、`state/cover.cjs`、`state/partition.cjs`、`state/refine.cjs` | 未实现 | 条件分析、状态构造、覆盖、分片 |
| `state/core.cjs`、`state/runtime.cjs`、`state/run.cjs`、`state/verify.cjs` | 未实现 | 运行核验、checkpoint、receipt |
| `state/lineage.cjs` | 未实现 | 源码映射/来源链；当前由 `gate.js` 的 `provenance` 检查承担 |
| `state/fixtures.cjs`、`state/observe.cjs`、`state/assist.cjs`、`state/preserve.cjs`、`state/gate.cjs`、`state/cli.cjs` | 未实现 | 夹具、观察、辅助、保留、门禁、CLI |

未实现的脚本不作为交付证据；需要时由项目自行实现并补正负样本测试。

## gate.js 检查范围

`plan`：
- 六份盘点、scanner/rescan、pageKeys、规格、两档预估、分支归属、scene ID；
- 设备与视口声明；
- `preview/PLAN.md` 存在，且包含范围与环境、视口、页面与预估、缺失与阻塞、需要人工确认、工具链与启动，并列出每个范围页面。

`audit`：
- 范围/设备/视口/归属/排除、分支覆盖、字段喂养、外链出口、未识别点击；
- 产物文件、快照离线、设备场景、图标宽高、动作断言；
- `mapping: true` 页面的 `roundtrip/<page>.json`；
- 溯源 `from` 存在、文件存在、行号不越界；`@名字/路径:行` 必须命中 `evidenceRoots`；`blocked` 必须有原因和证据；
- 字体探针必须至少有一个非空字体样本，且字体在允许集合；
- 导航闭包、entry 类型、两次哈希一致。

`audit --final` 追加：
- `PLAN.md`、边界图/流程图/总图/分区图、diagram-sources；
- 每个 transition packet 有审查结果，`imagesInspected` 与 `imagesToInspect` 完全一致，规则覆盖完整，ledger 无 pending；
- `component-layout-audit.json`、`interaction-logic-audit.json`、`reproduction-gate.json` 的 `ok=true`；
- `style-deps.json` 的 `missingCss` 非空时，必须已在 `productDefects.json` 登记。

## 审查、复现与报告

| 脚本 | 作用 | 确定性 | 已知限制 |
|---|---|---|---|
| `scripts/build_review.py` | 构建 nodes/edges/actions + HTML | 确定性 | 输入缺失会留下证据缺口 |
| `scripts/proposal_audit.py` | 把模型目标、候选、浏览器执行和内容块命中逐目标对账，生成二轮补提去重结果 | 确定性 | 需要 targets、候选、skipped 和渲染报告；不判断业务正确性 |
| `scripts/quality_metrics.py` | 汇总提案、深度、审查、时间与稳定性指标，并归并页面/接口/操作/现象根因 | 确定性 | 不代替人工核查，误报抽样需要人工填写 |
| `scripts/review_method.py` | 生成规则、转换、packet | 确定性生成 | 结论由 Agent 填写 |
| `scripts/ai_inputs.py` | 生成 evidence cards、journeys、coverage | 确定性 | 依赖输入完整性 |
| `scripts/review_queue.py` | 领取 packet、校验结果、写回 | 确定性校验 | 不能判断业务对错 |
| `scripts/enrich_review_packets.py` | 附源码锚点、页面目标、义务 | 确定性 | 映射缺失写 insufficient-evidence |
| `scripts/audit_component_layout.py` | 检查布局观察是否充分 | 确定性 | 只检查已编码组件词/布局词 |
| `scripts/audit_interaction_logic.py` | 检查动作类型是否回答必查问题 | 确定性 | 不能替代真实交互 |
| `scripts/check_style_deps.py` | 扫描组件库样式入口 | 确定性 | 项目别名需适配 |
| `scripts/human_report.py` | 生成人读报告 | 确定性 | — |
| `scripts/build_live_review_queue.py` | 生成复现队列 | 确定性 | 写操作识别基于规则 |
| `scripts/apply_live_review.py` | 写回现场观察 | 确定性 | 观察由 Agent 提供 |
| `scripts/apply_review_updates.py` | 重新提交修正后的审查结果 | 确定性 | 仍需通过 review_queue 校验 |
| `scripts/check_reproduction_gate.py` | 校验 liveCheck | 确定性 | — |
| `scripts/dedupe_findings.py` | 按修复对象辅助去重 | 确定性 | 最终合并需人工确认 |
| `scripts/annotate_screenshot.py` | 标注截图区域 | 确定性 | 需要 Pillow |
| `scripts/check_issue_evidence.py` | 校验 issue 证据图可访问 | 确定性 | 依赖平台返回 |

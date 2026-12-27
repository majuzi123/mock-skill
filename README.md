# H5 交互走查 Skill

把 H5/PC 前端变成一条可复核的证据链：

```text
源码 -> 页面/条件/点击/跳转/字段盘点 -> 场景规格 -> 真实前端渲染
     -> 离线快照 + PNG -> 真实站校准 -> UX 审查包 -> 现场复现 -> issue/修复/回归
```

这个仓库实现的是《交互问题走查：从源码盘点到上线回归》附录 A 的 H5 工程规格，不是“让 Agent 随便点点”。

## 这个 Skill 解决什么

- 用源码盘点出页面、条件、点击、跳转和字段，避免只靠人工点点导致漏页。
- 用可控 mock 让空数据、失败、无权限等难构造状态真实出现。
- 把每个状态保存成可离线打开的 HTML 和固定视口 PNG。
- 用 20 条统一 UX 规则逐条审查转换，而不是凭感觉。
- 每条 finding 必须经过真实站复现，或明确标为 `static-proven`。
- 门禁检查“查了多少、缺了什么、证据是否真的打开过”，而不是“看起来差不多”。

## 怎么实现的

| 层 | 目录 | 职责 |
|---|---|---|
| 规范层 | `SKILL.md`、`references/` | 定义阶段、角色、字段、门禁、禁止事项 |
| 编排层 | `scripts/init_run.py`、`update_stage.py`、`validate_run.py`、`finalize_run.py` | 推进 S0–S9，拒绝越级，收口产物 |
| 扫描层 | `scripts/preview_scanner.py` | 起步扫描路由、`v-if`、`@click`、`href`；项目专用扫描器另行补充 |
| 运行层 | `tools/render-scene.js`、`tools/render.js`、`tools/shot.js`、`tools/normalize-snapshot.js` | mock 拦截、动作、断言、DOM 序列化、快照、PNG |
| 审计层 | `tools/gate.js` | 做集合差：分支归属、字段喂养、外链出口、未识别点击、快照离线、产物一一对应、重扫一致 |
| 审查层 | `scripts/build_review.py`、`review_method.py`、`ai_inputs.py`、`review_queue.py` | 建节点/边/动作、20 条规则、转换包、证据卡、提交校验 |
| 复现层 | `scripts/build_live_review_queue.py`、`apply_live_review.py`、`check_reproduction_gate.py` | 现场复现队列、写回观察、六种状态门禁 |
| 测试层 | `tests/` | 正向链路 + A.19 的 12 条负向测试 |

## 目录结构

```text
SKILL.md                      # 入口：状态机、角色、门禁、禁止事项
README.md                     # 本文件
references/
  workflow.md                 # 阶段机与失败退回
  scope.md                    # S0 范围、页键算法、确定性
  inventory.md                # S2 五路盘点契约
  spec.md                     # S3 场景、动作、断言、阻断原因
  render.md                   # S6 mock 顺序、动作、快照、PNG
  live-fidelity.md            # S6b 校准与保真阈值
  review.md                   # S8 审查包与提交校验
  ux-rules.md                 # 20 条 UX 规则（中文）
  reproduction.md             # S8.5 六种复现状态与 issue 资格
  failure-modes.md            # 常见错误与门禁如何发现
  scripts-index.md            # 脚本清单、确定性边界、已知限制
scripts/                      # 编排、扫描、审查、复现、报告
tools/                        # Playwright 截图、gate、流程图、站点图
tests/                        # pytest 正向/负向测试
```

## 快速开始

在目标前端仓根目录执行：

```bash
python3 <skill>/scripts/init_run.py --root . --pages src/views/home --device both
python3 <skill>/scripts/bootstrap_preview.py --root .
python3 <skill>/scripts/check_readiness.py --root . --url https://example.com
python3 <skill>/scripts/build_plan.py --root .
node preview/tmp/tools/gate.js plan --root .
node preview/tmp/tools/gate.js audit --root .
node preview/tmp/tools/gate.js audit --root . --final --rescan
```

S1 需要在目标仓 `preview/tmp/` 下安装锁定版 Playwright：

```bash
cd preview/tmp && npm install
```

渲染单个场景：

```bash
node preview/tmp/tools/render-scene.js --root . --page src/views/home --scene 空列表 \
  --url http://127.0.0.1:5173/home
```

`scene.cgi` 控制接口返回，`preview/mocks/endpoints.json` 把 endpoint 名映射到请求路径；`scene.actions` 执行点击/填写等动作；`scene.assert` 证明状态独有特征。

S2 之后按 `references/workflow.md` 推进 S3–S9。没有 specs、mocks、快照和来源时，门禁会拒绝放行。

## UX 规则在哪里

- 中文规则表：`references/ux-rules.md`
- 规则数据源（脚本生成转换包时使用）：`scripts/review_method.py` 的 `RULES`
- 审查包与提交拒绝规则：`references/review.md`
- 组件布局、交互逻辑、样式依赖审计：同一份 `references/ux-rules.md`

20 条规则覆盖：任务与场景、可发现性、视觉层级、视觉语言、布局与空间、尺寸与溢出、导航与定位、文案与术语、数据相关性、数据可读性、输入与选择、操作反馈、恢复与容错、状态与上下文、一致性、可访问性、风险与确认、效率、可信与可追溯、边界状态。

## 验证

```bash
python3 -m pytest -q
python3 /Users/egbert/.codex/skills/.system/skill-creator/scripts/quick_validate.py .
```

当前结果：

- `pytest`：46 项通过。
- `quick_validate.py`：`Skill is valid!`
- 正向链路：plan -> audit -> audit --final --rescan，包含 review packet、全 pass 结果提交、组件布局/交互逻辑/样式依赖/复现门禁。
- 负向测试覆盖：删 PNG、删分支归属、删外链出口、快照加外链、快照加回 script、断言 `ok=false`、宋体、字体探针空、synthetic 30%、liveCheck 只有 status、少写 `imagesInspected`、少写规则、`proven` 只写源码不写截图、删 `PLAN.md`、审查未完成、组件布局审计失败、复现门禁失败、未知 evidenceRoot、blocked 缺证据、样式依赖未登记 productDefects。

## 真实站点只读试点

- 项目：Hoppscotch（Vue 3 前端 + NestJS 后端）
- 源码：`github.com/hoppscotch/hoppscotch`，commit `f690151`
- 线上站：`https://hoppscotch.io`
- 完成：S0 锁范围、S1 Playwright 真机打开、S2 盘点、S6b 线上证据、S8 审查包生成
- 盘点：20 个页面、60 个模板条件、22 个点击/链接；生成 20 nodes、22 actions、2 packets、21 evidence cards
- 门禁：缺 specs、分支无归属、点击未识别时按预期退出非 0，并给出可定位 ID
- 试点发现并修复：`v-if="protocol === 'ws'"` 内嵌引号表达式被旧正则截断；修复后 60 个条件全部保留完整表达式
- 注意：Hoppscotch 试点只完成了“只读线上采集 + 冷冻 DOM 快照”的序列化验证，**不是 S6 的 mock 驱动真实前端渲染**。完整 monorepo mock 需要 pnpm 安装、环境变量和 GraphQL/REST 契约夹具，本次未完成。
- S6 mock 能力另有独立验证：`/Users/egbert/Documents/Codex/2026-10-17/new-chat/h5-trial/mock-demo/preview`，三个场景分别渲染出“正常 / 空列表 / 失败”状态，PNG 哈希不同、快照只含各自状态文案。

试点证据与报告：

- `/Users/egbert/Documents/Codex/2026-10-17/new-chat/h5-trial/hoppscotch/preview/run/trial-report.md`
- `/Users/egbert/Documents/Codex/2026-10-17/new-chat/h5-trial/hoppscotch/preview/run/interaction-path-review.html`

## 从功能图规划单页面多步交互

用 `python3 main.py functions --root <项目目录> --stage graph --out <输出目录>` 直接从源码生成 `functional/GRAPH.md`，无需手写业务契约。去掉 `--stage graph` 可继续规划同一页面内的跨功能假设，按需展开到具体状态、按钮和 Mock。支持只读源码建图、复用旧实验、规则或 LLM 规划，以及逐步截图和断言。使用方法和公告管理示例见 [FUNCTIONS.md](FUNCTIONS.md)。

## 单页面 UX 测试

从仓库根目录运行。请先按 [PIPELINE.md](PIPELINE.md#一准备) 准备依赖、示例项目和开发服务。以下命令会给测试副本的 Vue 源码打标，执行单页状态探索、程序检查和页内多步测试，默认每页上限为 600 秒。

```bash
mkdir -p -m 700 ../tmp
export TMPDIR="$(cd ../tmp && pwd)"
export TMP="$TMPDIR" TEMP="$TMPDIR"
OUT="$(mktemp -d "$TMPDIR/webdetector.XXXXXXXX")"
python3 main.py run --config examples/vue-manage-system.json --page /system-user \
  --out "$OUT" --skip-llm --profile-render
```

打开 `$OUT/SUMMARY.md` 查看汇总。模型走查、续跑、源码还原和七项目对照见 [PIPELINE.md](PIPELINE.md)，默认风险模式和各项关闭方式见 [RISK.md](RISK.md)。这条流程可独立于上面的 S0–S9 编排使用。

## 已知边界与未实现清单

- `preview_scanner.py` 是起步器：`navgraph.json`、`fields.json` 默认空；变量跳转、helper 闭包、数据驱动点击需要项目专用扫描器。
- `state/*.cjs`（analyze/assist/cli/construct/core/cover/fixtures/gate/lineage/observe/partition/preserve/refine/run/runtime/verify）**未实现**。附录 A 本身也把它们标为可选、窄子集；本仓库不声称具备状态模型能力。源码来源链校验目前只由 `gate.js` 的 `provenance` 检查承担。
- `preview/tmp/flows/*.js` 和 `_sitemap.js` 的**生成器未实现**。`tools/flow.js`、`tools/sitemap.js` 只消费人工或 Agent 写好的定义；没有定义时 `--final` 会失败。
- `render-scene.js` 已实现 mock 拦截、状态注入、动作、断言、序列化、规范化、`assertions/<page>.json` 写回和主流场景溯源检查；**未实现**自动字段翻译往返（`roundtrip/<page>.json` 需要项目脚本或 Agent 生成）、纯 CSS `:hover` 计算样式写回、`shotViewport` 专用浮层滚动策略。
- Hoppscotch 这类 monorepo 的**完整 mock 渲染未跑通**：需要安装依赖、配置环境、准备 GraphQL/REST 契约夹具；当前只做了只读线上校准和冷冻快照。
- 真实站默认只读；写操作必须停下来等授权。
- 标准化只能消除“每次跑不一样”，不能消除“每次都错得一样”；脚本仍需测试、样本对照和已知限制记录。
- S9 的 MR 合入、发布、现网验收必须由人负责，不能全自动。

## 语言约定

- 文档、规则、报告、产物字段说明以中文为主。
- 代码标识符、CLI 参数、JSON 键名、门禁检查 ID 保持英文，便于跨项目和脚本消费；脚本 docstring、注释和用户提示已改为中文。
- 同一份规则同时存在于脚本数据源和中文规则文档中；修改规则时必须两处同步，并跑测试。

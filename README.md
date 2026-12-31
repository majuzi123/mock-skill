# webDetector · Vue 单页面 UX 自动化测试

webDetector 结合 Vue 源码和浏览器中的实际操作，检查用户在正常、异常和重试路径上能否完成任务。它从源码定位交互入口，用 Playwright 操作页面、模拟接口响应，再根据实际观察到的点击和请求生成多步对照，保存每一步的截图与请求记录。默认启用模型增强，无需手写业务契约。

[快速开始](#快速开始) · [接入自己的项目](#接入自己的项目) · [查看结果](#查看结果) · [常用参数](#常用参数) · [实验结果](#实验结果) · [详细文档](#详细文档)

## 能发现什么

| 用户任务 | 测试方式 | 需要复核的现象 |
|---|---|---|
| 查看列表 | 对比加载中、空数据、无权限和服务器错误 | 请求已失败，页面仍在加载，或显示与空列表相同的反馈 |
| 重复提交 | 首次提交请求保持等待，分别观察等待和再次确认 | 同一表单在首次请求结束前再次发出相同写请求 |
| 异常后继续操作 | 请求等待或返回 HTTP 500 后继续点击，与只等待的情况对照 | 点击后出现成功提示，但没有观察到对应的新请求 |

**状态图**记录用户点击前后的画面、按钮和请求。默认深度测试比较重复操作、失败恢复、响应乱序、并发干扰、中断操作和取消后的状态残留。搜索与取消入口可以从同页源码补充，执行时再用请求、可见内容和逐步截图核实。每条路径限定在同一页面内。需要验证业务假设时，可单独使用[功能图模式](FUNCTIONS.md)。

```mermaid
flowchart LR
    A["Vue 源码与正常页"] --> B["识别入口、条件与接口"]
    B --> C["探索页面状态"]
    C --> D["单页检查与状态对比"]
    C --> E["提取点击状态图与请求记录"]
    E --> F["多步操作与时序对照"]
    C --> G["模型补充与走查"]
    E --> I["模型规划新路径"]
    I --> F
    D --> H["报告与复核证据"]
    F --> H
    G --> H
```

## 快速开始

以下命令使用 Bash。建议在 Linux 上使用 Python 3.10+、Node.js 22 和 npm。已验证 Python 3.12、Node.js 22.14。主流程使用 Python 标准库。请确保仓库的上一级目录可写，工具会在这里创建 `tmp/`。

### 1. 获取代码并安装依赖

```bash
git clone https://github.com/majuzi123/mock-skill.git
cd mock-skill
```

以下命令都在仓库根目录执行。请在同一个终端继续操作。

```bash
mkdir -p -m 700 ../tmp
export TMPDIR="$(cd ../tmp && pwd)"
export TMP="$TMPDIR" TEMP="$TMPDIR"
DEPS="$TMPDIR/webdetector-deps"
mkdir -p "$DEPS"
npm install --prefix "$DEPS" --ignore-scripts --no-audit --no-fund \
  playwright-core@1.49.1 @vue/compiler-sfc@3 @babel/parser@7 @babel/traverse@7 \
  typescript@5.9 @vue/language-core@3.4 @volar/typescript@2.4 vue@3
export NODE_PATH="$DEPS/node_modules"
"$DEPS/node_modules/.bin/playwright-core" install chromium
export PW_CHANNEL=chromium
```

如果已安装可用的 Google Chrome，可省略最后两行，保持 `PW_CHANNEL` 未设置。重新打开终端后，需重新设置上述目录和环境变量。

### 2. 用内置页面验证环境

```bash
python3 tests/benchmark_render.py --pipeline --repeat 0
```

命令会启动临时本地服务，运行一次精简的浏览器测试，打印 `Summary` 和 `Findings`。它无需额外下载被测项目，也不会调用模型。看到 `failure-looks-like-loading` 表示工具识别出了演示页中故意保留的异常反馈。以退出码 0 判断环境验证成功。

演示结束后会自动清理临时报告。要保留报告和截图，请按下一节指定输出目录。

## 接入自己的项目

**请使用隔离的测试环境和可还原的源码副本。** `run` 会向被测项目的 Vue 文件写入 `data-u` 和 `data-uxb` 标记。登录与录制会访问实际服务。请使用测试账号和测试数据，并确保开发服务器运行的是这份源码。

### 1. 配置页面

下面假设 `my-app/` 与 `mock-skill/` 同级。用户列表位于 `my-app/src/views/Users.vue`，页面地址为 `http://127.0.0.1:5173/users`。先按被测项目的说明启动开发服务，确认能打开该页面并获取接口数据。

```bash
WORK="$(mktemp -d "$TMPDIR/webdetector.XXXXXXXX")"
CFG="$WORK/project.json"
OUT="$WORK/users"
echo "$WORK"

cat > "$CFG" <<'JSON'
{
  "root": "../../my-app",
  "base": "http://127.0.0.1:5173",
  "pages": {
    "/users": "src/views/Users.vue"
  }
}
JSON
```

根据项目修改以下三个字段。保留终端打印的 `WORK` 路径，方便查找报告和续跑。

| 字段 | 如何填写 |
|---|---|
| `root` | 被测项目根目录，必须包含 `src/`。相对路径以配置文件所在目录为基准，也可以直接使用绝对路径 |
| `base` | 与路由拼接得到页面地址。使用 Hash 路由时可填 `http://127.0.0.1:5173/#` |
| `pages` | 键为实际路由，值为相对 `root` 的 Vue 文件路径。下方命令中的 `/users` 需与这里的键一致 |

需要登录时，参考[登录配置模板](examples/project.example.json)填写 `login`。使用静态 JSON 文件模拟接口时，设置 `"jsonIsApi": true`。`examples/` 中的具名项目配置依赖对应的外部源码和服务，单独克隆本仓库时请替换其中的路径与地址。

### 2. 运行单页测试

```bash
python3 main.py run --config "$CFG" --page /users --out "$OUT" --profile-render
python3 main.py status --out "$OUT"
```

**默认启用模型补充隐藏界面、整页路径规划和 V4 两阶段走查。** 每批先逐包检查，再对比同页相关状态，最后一次提交。可用环境变量 `WEBDETECTOR_LLM_CMD` 配置受信任的代理命令，也可以用 `--llm-cmd` 为本次运行指定命令。未配置命令时，需要模型的步骤会给出提示文件并以退出码 3 暂停。让代理按提示写入结果，再用同一个 `$OUT` 重跑原命令即可续跑。

这条命令默认执行风险优先的状态探索、程序检查和多步测试，**每页最多 600 秒**。配置中有多个页面时，省略 `--page` 会按顺序逐页运行。每页拥有独立预算和结果目录，`$OUT/pages.json` 记录路由与子目录的对应关系。

只想先看源码中能识别哪些功能时，可以单独运行以下命令。只读建图无需启动开发服务，不会给源码打标。

```bash
python3 main.py functions --config "$CFG" --route /users \
  --stage graph --out "$WORK/graph"
```

打开 `$WORK/graph/functional/GRAPH.md` 核对功能和依赖。改用 `--stage plan` 可生成测试假设与可执行计划，`--stage run` 会继续在浏览器中执行。独立 `functions` 命令用 `--route` 选页，主流程 `run` 用 `--page`。

## 查看结果

从单页目录的 `SUMMARY.md` 开始，找到需要复核的状态或场景，再查看对应步骤的截图、请求和正常对照。

| 问题 | 查看文件 |
|---|---|
| 哪些步骤已完成，有没有超时 | `state.json`、`budget.json` |
| 哪些状态触发了异常，怎样复现 | `6-checks/page-problems.json`、`6-checks/relations.json` 和 `5-render/` 下的报告与截图 |
| 哪些点击被组合成多步对照 | `transitions/graph.json`、`transitions/pairs.json` |
| 模型补充了哪些路径 | `transitions/llm/planning.json` 记录接纳和拒绝情况。有效路径与逐步证据见 `llm/pairs.json` 和 `llm/render/report.json` |
| 模型提案为什么没命中 | `4-propose/proposal-ledger.json` 逐目标记录提出、执行、动作错误、内容块命中和未命中原因；`supplement-decision.json` 记录二轮补提预算与去重 |
| 具体看到了什么，哪些受限或未执行 | `transitions/REPORT.md`、`transitions/results.json` 和 `transitions/render/report.json` |
| 可选功能图模式的假设及断言 | `functional/GRAPH.md`、`functional/FUNCTIONS.md`、`functional/skipped.json` |
| 模型走查报告了什么 | 启用模型后查看 `7-review/preview/run/ai-findings.json` |
| 深度对照怎样进入模型审查 | `7-review/preview/run/transition-packets/DR-*.json` 保存两组逐步截图、请求时序、操作错误、受限原因和可见差异；finding 的 `depthTrace` 指回对照编号、路径、接口和截图 |
| 哪些状态出现了同一个问题 | V4 的归并结果、对照截图和表格待核查线索见 `7-review/preview/run/comparison-findings.json` |
| 质量、耗时和稳定性指标 | `summary/quality-metrics.json` 单列提案转化、内容块命中、深度可复核率、失败原因、整轮跨度、自动累计时间、模型审查耗时和调用批次 |

`observed` 表示完成观察，`candidate` 表示有待复核的现象。`guarded` 表示两次采样都确认控件受限，未执行该次点击。`inconclusive` 表示证据不足，`skipped` 表示因时间预算跳过。对照数为零时本页未做多步验证。重新执行深度阶段会另建 `transitions-2/` 等目录，请跟随 `SUMMARY.md` 的链接查看本次证据。

### 续跑与还原源码

- **退出码 0** 表示所选流程完成，仍需查看报告中的异常。
- **退出码 3** 表示等待模型交接。按终端提示生成所需文件，再执行原命令。
- **退出码 124** 表示单页达到时限。检查已完成的步骤，续跑会重新计时。

相同配置和输出目录可续跑。切换源码版本、路由或模型模式时，建议使用新的输出目录。全部测试结束后，先核对被测项目的源码差异，再清理标记。

```bash
python3 main.py restore --config "$CFG"
```

`restore` 会扫描整个被测项目 `src/` 下的 Vue 文件。若项目本身已有同名属性，请先备份并核对。配置、接口响应、截图和冻结页面可能含敏感信息，分享前请检查并脱敏。

## 常用参数

| `main.py run` 参数 | 默认行为与调整方式 |
|---|---|
| `--page-seconds N` | 每页 600 秒，可设为 1 到 600 秒 |
| `--jobs N` | 最多并发打开 8 个页面。机器资源紧张时可调低 |
| `--click-depth N` | 最多探索 4 层点击路径。此值不限制功能场景的操作步数 |
| `--max-fields N`、`--max-clicks N`、`--max-probe-clicks N` | 默认均为 0，不额外限制基础字段变体、每层点击路径和探测入口数量 |
| `--depth-mode` | 默认 `transitions`。指定 `functions` 使用原功能图方案。旧命令的自动选择规则见 [PIPELINE.md](PIPELINE.md#时间数量和覆盖范围) |
| `--depth-limit N` | 默认 0，执行全部可用对照。正整数限制对照组数，`--no-depth` 只做广度探索 |
| `--depth-seconds N` | 软预算到期后只完成已启动的组，仍受单页硬时限约束 |
| `--propose-supplement-budget N` | 首轮提案命中率低时，第二轮定向补提最多覆盖 N 个未命中目标；默认 8，0 关闭 |
| `--review-limit N` | 默认 0，全部可审查状态进入模型走查队列。正整数限制异常状态数量，正常页另计 |
| `--no-compare-review` | 关闭默认的 V4 状态对比，保留独立走查。`--legacy` 或 `--review-batch-size 1` 自动使用逐包走查 |
| `--review-batch-size N` | 同一页面、同一基准截图的审查包分批处理，默认每批最多 6 个 |
| `--review-jobs N` | 自动走查默认最多 4 个任务并发，同一页面的不同批次可同时审查，设为 1 改为串行 |
| `--profile-render` | 记录渲染分项耗时，便于分析等待、页面操作和截图开销 |

例如同一页面、同一基准截图有 24 个待审包时，默认分成 4 批。配置代理命令后，4 批可同时走查。只想运行程序检查时可指定 `--skip-llm`。

默认单页模式会把整页点击图和已测路径交给模型，最多补充 5 组新对照。配置代理命令后，规划与规则回放并行。`--llm-paths 0` 只关闭这项规划。模型补充提案先做目标台账和可执行性检查；低命中页面可再做一次有预算、去重的定向补提。也可[单独导出规划提示或回放已有路径](PIPELINE.md#整页点击图的模型规划)。功能图模式仍可用 `main.py functions --strategy hybrid` 或 `--strategy llm`。

遇到启动问题时，先检查 `NODE_PATH` 和 `PW_CHANNEL`。在 Linux 上若 Chromium 启动后立即退出，可尝试将仓库移到较短的可写路径。若页面被重定向或未录到接口，先查看 `0-record/` 中的正常页截图，再检查登录和接口配置。

## 实验结果

一次覆盖 7 个 Vue 管理后台、27 个页面的历史对照实验关闭了模型，按页比较浏览器探索和程序检查。累计优化版在 26 个页面上更快，配对运行总耗时下降 **31.49%**。

| 指标 | 优化前 | 第 26 轮累计版 |
|---|---:|---:|
| 27 页耗时之和 | 6,997.7 秒 | 4,794.0 秒 |
| 广度状态数，排除正常页 | 1,158 | 1,208 |
| 触达功能数 / 识别功能数 | 86 / 96 | 90 / 96 |
| 严格匹配的历史问题组 | 37 / 66 | 39 / 66 |

以上数据对应当时的版本和测试环境。后续默认配置已有调整。实验条件、未命中的问题和独立模型走查结果见[实验结果与局限](PIPELINE.md#七实验结果与局限)。

## 详细文档

- [完整流程与排错](PIPELINE.md) · 各阶段输入输出、模型交接、恢复与复核
- [单页面多步测试](FUNCTIONS.md) · 功能图、规则与模型规划、逐步断言和复跑
- [风险优先探索](RISK.md) · 调度、早停、复用条件和对照实验
- [UX 规则表](references/ux-rules.md) · 模型走查使用的 20 条体验规则
- [Skill 集成](SKILL.md) · 需要按阶段组织审查与交付时使用

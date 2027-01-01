# 页面状态证据流水线

## 1. 要解决的问题

当前流程已经能稳定完成 mock 渲染、离线快照、截图和门禁，但仍有三个薄弱点：

1. 页面可见义务、字段来源和接口关系主要靠扫描器与 Agent 补充，证据粒度不够细。
2. 状态清单是人工/Agent 设计的，容易漏状态，也容易把相似状态重复展开。
3. mock 响应是否满足页面真实消费、是否命中请求，缺少统一的机器判定。

目标不是再增加一个更大的提示词，而是把“页面状态为什么成立”变成可复算的中间产物。

```text
可见义务 -> 字段血缘 -> 有限状态 -> 响应见证 -> 运行时观测 -> 证据判定
```

Agent 只处理 `unresolved` 和 `unsupported`，不能直接把状态标成 `verified`。

## 2. 可借鉴的方法

### 2.1 页面状态与状态转换

- Mesbah 等人的 Crawljax 通过动态分析 UI 状态变化来爬取 AJAX 应用，核心是“状态去重 + 事件触发 + 状态图”。
  - Crawling AJAX by Inferring User Interface State Changes: https://doi.org/10.1109/ICWE.2008.24
  - Crawling Ajax-Based Web Applications through Dynamic Analysis of User Interface State Changes: https://doi.org/10.1145/2109205.2109208
  - Crawljax: https://github.com/crawljax/crawljax
- Mesbah 等人的 invariant-based testing 用页面不变量而不是逐像素比较来判断状态是否成立。
  - https://doi.org/10.1109/ICSE.2009.5070522
- Marchetto 等人的 state-based Ajax testing 把 UI 状态、DOM 变化和事件序列显式建模。
  - https://doi.org/10.1109/ICST.2008.22
- PICT 用成对组合覆盖减少状态矩阵爆炸，适合“元素类型 × 页签 × 弹窗 × 设备”这类组合。
  - https://github.com/microsoft/pict

对本项目的启示：

- 状态不能只按代码分支机械拆，也不能全组合穷举。
- 先按“页面可见差异”合并等价状态，再用成对组合补齐交互维度。
- 每个状态必须能落到一条可执行的响应见证，否则是 `no-witness`，不能算覆盖。

### 2.2 静态分析与数据流

- Babel Parser：可靠解析 JS/JSX/TS/TSX，避免正则扫描模板和表达式。
  - https://github.com/babel/babel/tree/main/packages/babel-parser
- Vue Compiler SFC/DOM：解析 `.vue` 模板、指令、条件与表达式。
  - https://github.com/vuejs/core/tree/main/packages/compiler-sfc
- TypeScript Compiler API / ts-morph：类型、导入、调用关系和字段访问分析。
  - https://github.com/microsoft/TypeScript
  - https://github.com/dsherret/ts-morph
- CodeQL / Semgrep：把“字段 -> 变量 -> service -> request”做成可查询的数据流或结构规则。
  - https://codeql.github.com/
  - https://github.com/semgrep/semgrep

对本项目的启示：

- 第一层必须用 AST，不再用正则找 `v-if`、JSX 条件和 fetch 调用。
- 第二层做“有限深度”的数据流：直接调用、一层 service 包装、直接字段访问可以高置信度；
- 超过一层、动态拼接、store/context/SDK、计算属性等一律降级为 `candidate` 或 `unresolved`。

### 2.3 契约与 mock 响应

- JSON Schema + Ajv：校验生成响应是否满足字段、类型和必填约束。
  - https://github.com/ajv-validator/ajv
- ts-json-schema-generator：从 TypeScript 类型生成 JSON Schema。
  - https://github.com/vega/ts-json-schema-generator
- json-schema-faker：从 JSON Schema 生成基础 mock 数据。
  - https://github.com/json-schema-faker/json-schema-faker
- Prism：从 OpenAPI 生成 mock server，适合后端契约已经存在的项目。
  - https://github.com/stoplightio/prism
- Pact：消费者驱动契约，适合前后端可协同维护契约的项目。
  - https://github.com/pact-foundation/pact-js
- MSW / Playwright route：浏览器侧请求拦截和 mock。
  - https://github.com/mswjs/msw
  - https://playwright.dev/docs/network
- Schemathesis / RESTler：基于 OpenAPI 的 API 属性测试和状态化 API 测试。
  - https://github.com/schemathesis/schemathesis
  - https://github.com/microsoft/restler-fuzzer
  - RESTler: https://doi.org/10.1109/ICSE.2019.00083

对本项目的启示：

- mock 不能只是“能跑起来的 JSON”。
- 每个响应要同时满足：结构合法、字段齐全、跨字段一致、页面目标成立。
- 真实接口响应可以作为一个 witness，但不能自动推导出后端契约；
- 有 TypeScript 类型/OpenAPI/后端 DTO 时才允许 `backend-confirmed`，否则最高只能是 `frontend-verified`。

## 3. 六段式流水线

### 3.1 可见义务 `obligations`

从路由、模板和组件 AST 提取：

- 必显文本；
- 列表总数、卡片、空态、错误态；
- 条件渲染条件；
- 用户可操作控件；
- 来源文件和行号。

产物：`preview/run/state/obligations.json`

### 3.2 字段血缘 `lineage`

建立有限深度的数据流：

```text
UI 字段访问 -> 组件变量 -> service 函数 -> fetch/axios 调用 -> 请求路径
```

每条边携带：

- `source`；
- `confidence: static | candidate | unresolved`；
- `evidence`；
- 无法证明时明确写原因。

产物：`preview/run/state/lineage.json`

### 3.3 有限状态 `partition`

- 从条件、枚举、常量、路由参数和设备维度生成状态轴。
- 用可见义务签名合并等价状态。
- 用 PICT/成对组合生成必要组合。
- 每个状态必须绑定请求见证或明确标成 `no-witness`。

产物：`preview/run/state/partitions.json`

### 3.4 响应见证 `witness`

响应来源优先级：

1. 真实接口响应快照；
2. TypeScript/OpenAPI 契约生成；
3. JSON Schema + 项目不变量生成；
4. Agent 候选，必须降级，不能直接成为 verified。

每个见证记录：

- 请求方法、路径、查询参数；
- 响应字段和摘要哈希；
- 字段覆盖；
- 跨字段不变量；
- 如来自真实接口，记录抓取时间、URL 和脱敏状态。

产物：`preview/run/state/witnesses.json`

### 3.5 运行时观测 `runtime`

Playwright 执行时记录：

- 实际命中的 mock 请求；
- 请求方法和路径；
- 响应哈希；
- 页面目标文本/选择器回读；
- 快照和 PNG 哈希。

产物：`preview/run/state/observations.json`

### 3.6 证据判定 `verify`

只允许以下终态：

- `frontend-verified`：请求命中 + 响应契约通过 + 页面回读成立；
- `backend-confirmed`：在 frontend-verified 基础上，后端路由/DTO/校验也一致；
- `rejected`：运行时与声明冲突；
- `no-witness`：没有可用响应见证；
- `unresolved`：静态关系追不下去；
- `candidate`：Agent/启发式候选，不能被算作通过。

产物：`preview/run/state/verdicts.json`

## 4. Agent 的边界

Agent 可以做：

- 解释业务语义；
- 补充无法静态推导的候选字段关系；
- 标记 `unresolved` 的问题；
- 审阅 finding 和推荐修复。

Agent 不能做：

- 直接把状态标成 `verified`；
- 用“看起来对”替代请求命中；
- 在缺少后端契约时声称 `backend-confirmed`；
- 把猜测的字段关系写成 `static`。

## 5. 第一版 MVP

第一版不做完整通用数据流，先做可验证的窄闭环：

1. 用 Babel/Vue AST 重做页面、可见义务、条件和请求调用扫描。
2. 实现一层 service -> fetch 的请求追踪。
3. 把现有 mock fixture 接入 JSON Schema/Ajv 校验。
4. 扩展 Playwright 报告，记录请求命中和页面回读。
5. 输出六类终态，并用负向测试证明 Agent 不能伪造 `verified`。
6. 先在周期表项目跑通，再补一个 Vue 示例验证跨框架能力。

## 6. 验收指标

- 所有 `frontend-verified` 必须有请求命中和页面回读。
- 所有 `backend-confirmed` 必须有后端路由和契约证据。
- 所有 mock 响应必须通过 schema 和项目不变量校验。
- 状态清单必须区分 `witnessed`、`no-witness`、`unresolved`。
- 同输入连续运行，证据 JSON 和状态判定保持一致。
- Agent 不能通过手写 `verified` 绕过门禁。

## 7. 主要风险

- 前端数据流可能被 store、context、hook、动态 import、SDK 和运行时拼接打断。
- 后端可选时只能得出 `frontend-verified`，不能把本地 mock 当成后端契约。
- 随机动画、时间和 Canvas 会造成视觉差异，视觉判定必须遮罩动态区域。
- 从真实响应推断 schema 只能证明“当前返回过”，不能证明“后端允许返回”。
- 组合状态仍可能爆炸，必须用等价类合并和成对覆盖控制成本。


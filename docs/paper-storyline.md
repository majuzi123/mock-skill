# StateProof：面向交互回归的证据化 UI 状态构造

> 英文工作名：**StateProof: Evidence-Grounded UI State Construction for Interaction Regression**
>
> 一句话故事：现有方法回答“能不能到达这个页面”；我们回答“状态是否被构造、变化是否违反 UX 规则、问题是否在目标环境复现”。

## 摘要

现代 Web 应用的交互缺陷越来越多地出现在状态组合中，而不是出现在页面是否能打开这一层。空列表、接口失败、无权限、加载中、边界数据、多步流程和移动端首屏等状态，往往才是用户真正遇到问题的位置。现有动态爬虫和 LLM Agent 能够进入较深的业务流程，但状态发现是探索的副产品：它依赖任务设计、页面可达性和模型决策，难以稳定复现，也无法证明一个状态为什么成立。现有静态分析能够恢复代码中的数据流和条件关系，但它的产物是代码事实，不是可执行的 UI 状态。现有 mock 渲染能够生成截图，但“看起来像”不等于“状态成立”；没有契约、字段一致性和运行时回读，截图只能算候选证据。

本文提出 StateProof，一种面向交互回归的证据化 UI 状态构造方法。我们把 UI 状态从一张截图提升为一个可检验的证据主张：状态由可见义务、数据见证、运行时观测和可选的后端契约共同定义。StateProof 首先用框架感知的静态分析提取页面可见义务和字段血缘；其次用可见差异合并状态等价类，并用成对组合控制状态爆炸；然后从真实响应快照、TypeScript/OpenAPI 契约或 JSON Schema 与项目不变量中合成响应见证；接着用 Playwright 驱动真实前端，记录请求命中、响应哈希和 DOM 回读；再对验证后的状态转换执行 20 条 UX 规则审查，要求每条 finding 绑定规则、观察、证据和严重级别；最后在测试环境或获授权的现网只读环境中复现，只有 `confirmed` 和 `static-proven` 的 finding 才进入 issue。Agent 只负责解释业务语义、补充无法静态推导的候选关系和处理 `unresolved`，不能直接把状态写成 `verified`，也不能绕过 UX 规则和现场复现门禁。

我们将在 React/Vue 开源应用和带后端的真实项目上评估 StateProof，重点衡量状态覆盖率、见证有效率、伪 verified 数量、UX finding 的规则命中质量、真实环境复现率、证据可复现性和单位状态成本。本文的目标不是宣称全自动发现所有 UI 状态，而是建立一条从“状态成立”到“规则审查”再到“现场确认”的可复核证据链。

## 1 引言

### 1.1 问题：交互缺陷发生在状态里，而不是页面里

传统 Web 测试和交互走查通常从“页面”出发：打开首页、进入列表、点击详情、提交表单。这样的路径能够证明主流程可用，却不能证明页面在异常和边界条件下仍然可用。一个列表页至少可能包含以下状态：

- 首次加载；
- 有数据；
- 空列表；
- 搜索无结果；
- 接口失败；
- 无权限；
- 分页边界；
- 长文本或字段缺失；
- 移动端首屏与桌面端首屏。

这些状态并不都能通过正常点击到达。它们依赖后端返回、权限上下文、路由参数、设备视口和前置操作。人工穷举成本高，Agent 探索又不稳定，因此需要一个能够主动构造状态并证明状态成立的方法。

### 1.2 现有方法的四个缺口

**第一，动态探索能到达，但不能证明。** 任务驱动的爬虫和 LLM Agent 可以完成多步流程，进入传统 BFS 到不了的深层页面。但状态是探索过程的副产品：Agent 走到哪里，系统就看到哪里。Agent 可能因为前置状态缺失、动作偏差或提前停止而漏掉状态；同一个任务重复运行也可能得到不同结果。更重要的是，即使 Agent 打开了一个空列表页面，也不能说明这个空态是由正确的响应、正确的权限和正确的页面条件共同产生的。

**第二，静态分析能恢复关系，但不能直接产出状态。** 框架感知的静态分析可以恢复模板条件、组件参数、service 调用和请求字段之间的关系。但静态分析的产物是“代码上可能如此”，不是“运行时确实如此”。它可能被 store、context、hook、动态 import、SDK 和运行时拼接打断，也可能因为过度近似而产生误报。静态分析可以告诉我们某个字段可能来自哪个接口，却不能单独证明页面已经消费了这个字段。

**第三，mock 渲染能出图，但截图不是证据。** 现有 mock 和截图工具可以构造空态、失败态和正常态，但如果 mock 是手写的、Agent 猜测的，或者只是“能渲染”的 JSON，那么截图只能证明“某个页面曾经这样显示过”。它不能证明响应满足页面契约，不能证明跨字段一致，也不能证明页面真的读取了目标字段。一个 `items=[]`、`total=100` 的响应可能渲染出一个看似正常的空列表，但它本身是自相矛盾的状态。

**第四，状态成立不等于交互质量合格，离线 finding 也不等于现场成立。** 即使一个空态被正确构造出来，页面仍可能存在主操作不可发现、空态文案不可行动、错误恢复缺失、移动端首屏被遮挡等问题。这些问题必须由明确的 UX 规则和状态转换审查来判定，而不能只靠“看图感觉不对”。反过来，离线 mock 中发现的布局或交互问题，也可能来自夹具、视口或数据条件，而不是目标环境的真实缺陷。没有真实站复现，finding 只能停留在候选状态。

### 1.3 核心洞察：把状态当作证据主张

本文的核心洞察是：**UI 状态不是页面快照，而是一个可以被支持和反驳的证据主张；交互 finding 也不是一句主观评价，而是状态证据、规则证据和现场证据的交汇。**

一个状态至少需要四类证据：

1. **可见义务**：这个状态应该出现什么文本、控件、空态、错误态、加载态或数量约束；
2. **数据见证**：什么响应、路由参数、权限和上下文能够触发这个状态；
3. **运行时观测**：真实前端是否命中了目标请求，是否读取了目标响应，页面是否回读出预期义务；
4. **后端契约**：如果有后端路由、DTO、Schema 或校验规则，响应是否与后端允许的行为一致。

只有这四类证据被显式记录，状态才从“看起来对”变成“可以被复核地成立”。在此基础上，StateProof 还要求两层外部证据：

5. **规则证据**：状态或状态转换必须逐条回答 20 条 UX 规则，finding 必须绑定 `ruleId`、观察、截图/源码证据、`severity` 和 `confidence`；
6. **现场证据**：离线 finding 必须在目标测试环境或获授权的现网只读环境中复现，只有 `confirmed` 或 `static-proven` 才具备 issue 资格。

这三层证据分别回答三个不同问题：状态是否成立、变化是否合格、问题是否真实。这也是 StateProof 与 Agent 编排式方案的根本区别：Agent 可以提出假设，但不能替代证据。

### 1.4 本文贡献

本文拟做出以下贡献：

1. **问题形式化**：把 UI 状态定义为“可见义务 + 数据见证 + 运行时观测 + 可选后端契约”的证据对象，并给出 `frontend-verified`、`backend-confirmed`、`rejected`、`no-witness`、`unresolved`、`candidate` 六类判定。
2. **框架感知的义务与血缘提取**：用 AST、Vue 模板编译器和 TypeScript 类型信息提取页面可见义务与有限深度字段血缘，显式记录 `static`、`candidate`、`unresolved` 三种置信度。
3. **可控制的状态划分**：用可见义务签名合并等价状态，用关键状态优先和成对组合控制状态爆炸，并让每个状态绑定响应见证或明确标记为 `no-witness`。
4. **契约化 mock 与运行时证据链**：从真实响应、类型/OpenAPI 契约、JSON Schema 与项目不变量合成响应见证，用 Ajv 和跨字段不变量校验，再用 Playwright 记录请求命中、响应哈希和 DOM 回读。
5. **规则约束的 UX 走查**：把相邻状态组成 transition packet，用 20 条 UX 规则逐条审查；规则结果必须区分 `pass`、`finding`、`not-applicable`、`insufficient-evidence` 和 `needs-runtime-check`，并对组件布局、交互逻辑和样式依赖做专项审计。
6. **真实环境确认**：把离线 finding 放进测试环境或获授权的现网只读环境复现，使用 `confirmed`、`static-proven`、`not-reproduced`、`insufficient-evidence`、`blocked-environment`、`blocked-write-authorization` 六种状态；只有前两种进入 issue。
7. **非绕过式证据门禁**：把 Agent 限制在候选生成和 `unresolved` 处理上，禁止 Agent 直接把状态写成 `verified`，也不能绕过规则结果和现场复现门禁。
8. **可消融的评估协议**：围绕状态覆盖率、见证有效率、伪 verified 数量、规则命中质量、现场复现率、可复现性和成本设计评估，与 Agent-only、纯静态、mock-only、rule-only 和人工代表状态集对比。

本文明确不声明以下内容：

- 不声明能够自动发现所有 UI 状态；
- 不声明 mock 图与生产页面像素级一致；
- 不声明没有后端契约时也能得出 `backend-confirmed`；
- 不声明静态分析可以替代运行时验证；
- 不声明 Agent 的判断可以作为最终证据。
- 不声明 20 条 UX 规则可以替代业务上下文和人工裁决；
- 不声明所有 finding 都能在现网复现，环境阻塞和证据不足必须如实保留。

## 2 相关工作

本文处在四条研究脉络的交汇处：Web UI 状态探索、框架感知静态分析、契约化 mock 与 API 测试、UX 规则审查与视觉回归。我们不以“发明一个全新组件”为叙事，而是以一个可复核的证据契约把已有能力组织起来。

### 2.1 Web UI 状态探索与任务驱动测试

Web 应用爬取和 GUI 测试长期关注“如何到达更多状态”。Crawljax 通过推断 AJAX 页面的 UI 状态变化构建状态图，jÄk 通过触发 JavaScript 事件扩展可探索状态，Black Widow 进一步把动态导航模型和污点检测结合。这些工作说明：状态图、事件触发和动态导航是发现深层交互的基础。

近年，任务驱动的 LLM 浏览器 Agent 把“用户目标”引入探索过程。YURA Scanner（NDSS 2025）把扫描器建模为 goal-based agent，通过任务提取、页面抽象、动作记忆和表单执行进入传统 BFS 难以到达的工作流。Mind2Web、WebArena 等工作则提供了通用 Web Agent 的评测环境。它们共同证明：Agent 可以处理多步语义任务，适合补充传统爬虫的探索能力。

但这类工作主要优化“可达性”和“任务完成率”，而不是“状态是否被可控地构造”。Agent 看到的状态依赖任务设计、页面可达性、前置数据和模型决策；同一个任务重复运行也可能不同。它们通常不提供字段级响应见证、跨字段不变量、状态证据分级和真实环境复现门禁。因此，Agent 适合做探索器和候选生成器，不适合做最终证据源。

### 2.2 框架感知的静态分析与数据流

SPA 框架把 DOM 操作、组件参数、模板语法和运行时数据流重新组合，传统正则和通用 JavaScript 分析往往看不到完整路径。TRANSPARENT（NDSS 2026）通过框架抽象、autostitch、反向污点分析和模板映射，自动发现 Vue/React/Angular 中的中间 SPA sink，再用 CodeQL 做应用级分析。CodeQL、ReactAppScan 以及针对 JavaScript 框架的静态分析工作也说明：框架感知、模板到运行时的映射和有限深度数据流是提高精度的关键。

这类工作为 StateProof 提供了重要基础：用 AST/模板编译器而不是正则；用框架适配器而不是项目专用规则；用动态 trace 修补静态调用图；用置信度和消融实验控制过度近似。但静态分析的产物是代码事实，不是可执行的 UI 状态。一个字段被静态判定为“可能来自某个接口”，不等于页面真的消费了它；一条 taint path 存在，也不等于某个空态、失败态或权限态可以被构造。StateProof 借鉴其框架感知思想，但分析对象从 sink 扩展为可见义务和字段血缘，并把最终判定交给运行时证据。

### 2.3 契约化 mock 与 API 测试

mock 和契约测试已经形成成熟工具链。Pact 支持消费者驱动契约，Prism 可以从 OpenAPI 生成 mock server，MSW 和 Playwright route 可以在浏览器侧拦截请求，Ajv 可以按 JSON Schema 校验响应，Schemathesis 和 RESTler 可以做基于 API 契约的属性测试和状态化测试。这些工具解决了“响应是否结构合法”和“接口是否可测”的问题。

但它们通常不知道页面在某个状态下“必须看到什么”。一个响应可以通过 Schema，却仍然无法触发目标空态；一个 mock 可以渲染成功，却可能和 `total`、`items`、`status` 等字段的业务不变量冲突。StateProof 不是重新实现 mock server，而是把契约、Schema 和项目不变量组合成“响应见证”，再要求真实前端消费它并回读页面义务。

### 2.4 UX 规则审查、启发式评估与视觉回归

UX 质量评估有两条常见路线。第一条是启发式评估：Nielsen 和 Molich 提出的 usability heuristics 通过一组可解释规则审查界面，强调一致性、反馈、错误恢复、用户控制和可发现性。第二条是自动化视觉回归：BackstopJS、Percy、Chromatic 等工具通过截图差异发现布局变化；axe-core 和 WCAG 则把可访问性规则工程化。

这两条路线各有缺口。启发式评估依赖评审者经验，规则结果往往是主观描述；视觉回归能发现“像素变了”，却不能说明“变化是否违反交互义务”。StateProof 把 20 条 UX 规则绑定到状态转换上：每条规则必须回答，finding 必须绑定 `ruleId`、观察、截图/源码证据、`severity` 和 `confidence`；组件布局、交互逻辑和样式依赖还有专项门禁。这样既保留启发式评估的解释性，又把它变成可复核的规则证据。

### 2.5 状态空间约简与组合测试

状态爆炸是 UI 测试的核心难题。PICT 等成对组合工具用 pairwise 覆盖降低组合数量；Crawljax 的状态图、Marchetto 等人的 state-based AJAX testing、Mesbah 等人的 invariant-based testing 则分别从状态去重、DOM 变化和页面不变量角度处理状态识别。

StateProof 采用“可见义务签名 + 等价类合并 + 关键状态优先 + 成对组合”的折中方案。我们不声称覆盖所有状态，而是要求每个被保留的状态都能解释为什么与其他状态不同，并绑定响应见证或明确标记为 `no-witness`。

### 2.6 本文定位

| 能力 | 动态爬虫/Agent | 框架感知静态分析 | 契约化 mock | UX 规则/视觉回归 | StateProof |
|---|---|---|---|---|---|
| 到达深层流程 | 强 | 弱 | 不涉及 | 不涉及 | 借 Agent 补探索 |
| 恢复代码关系 | 弱 | 强 | 弱 | 弱 | 强，且限定深度 |
| 构造目标状态 | 偶然 | 不直接 | 强，但缺少 UI 义务 | 不涉及 | 强，要求响应见证 |
| 证明页面消费 | 弱 | 弱 | 弱 | 弱 | 请求命中 + DOM 回读 |
| 审查交互质量 | 弱 | 不涉及 | 不涉及 | 强，但常缺状态证据 | 20 条规则 + transition packet |
| 现场确认 | 中 | 不涉及 | 不涉及 | 中 | 六种 liveCheck 状态 |
| 防止过度声明 | 弱 | 中 | 弱 | 弱 | 分级证据 + Agent 门禁 |

本文的新颖性不在于单独发明 crawler、静态分析、mock 或 UX 规则，而在于提出一个可执行的证据契约，把这四类能力组织成“状态成立 → 规则审查 → 现场确认”的闭环，并用消融实验证明每个环节解决的具体失败模式。

## 3 问题定义与动机

### 3.1 UI 状态的定义

设一个前端应用为 `A`，页面路由为 `r`，运行上下文为 `c`（权限、设备、视口、特性开关等），数据响应为 `d`，页面渲染结果为 `u`。一个 UI 状态可以表示为：

```text
s = (r, c, d, u)
```

其中 `u` 不是整棵 DOM 的原始快照，而是从页面中抽取出的、与交互相关的可见事实。

对状态 `s`，定义：

- `O(s)`：可见义务集合，包括必显文本、控件、空态/错误态/加载态标记、列表数量、禁用条件、布局约束等；
- `W(s)`：数据见证，包括响应字段、字段值、请求路径、路由参数、权限和上下文；
- `R(s)`：运行时观测，包括请求是否命中、响应哈希、DOM 回读结果、快照和 PNG 哈希；
- `C(s)`：可选的后端契约，包括路由、DTO、Schema、校验规则和后端不变量。

状态判定不是看截图是否“像”，而是看这些证据是否同时成立。

### 3.2 证据分级

| 判定 | 含义 | 最低证据要求 |
|---|---|---|
| `candidate` | 静态分析或 Agent 提出的候选，还没有被验证 | 有来源、有假设、有解释 |
| `no-witness` | 知道状态可能存在，但没有可用的数据见证 | 有义务或状态轴，但没有响应见证 |
| `unresolved` | 静态关系追不下去，无法判断 | 明确记录断点和原因 |
| `frontend-verified` | 真实前端消费了见证，并回读出预期义务 | 请求命中 + 响应校验 + DOM 回读 |
| `backend-confirmed` | 在前端验证基础上，后端契约也一致 | 后端路由/DTO/Schema/校验证据 |
| `rejected` | 运行时与声明冲突 | 运行时观测推翻候选 |

这六类判定是本文的核心数据结构。它们把“通过”“未知”“缺证据”“被否定”分开，避免把没有覆盖的状态误报成通过。

### 3.3 从状态到交互 finding

状态证据回答“这个状态是否存在”，但不回答“这个状态是否好用”。因此，StateProof 把相邻状态和用户动作组成一个 **transition**：

```text
t = (from_state, action, to_state)
```

每个 transition 生成一个审查包，包含从态和到态截图、断言、动作类型、相关源码位置和需要回答的 UX 规则。20 条规则覆盖任务与场景、可发现性、视觉层级、视觉语言、布局与空间、尺寸与溢出、导航与定位、文案与术语、数据相关性、数据可读性、输入与选择、操作反馈、恢复与容错、状态与上下文、一致性、可访问性、风险与确认、效率、可信与可追溯、边界状态。

规则结果不是简单的 `pass/fail`，而是：

- `pass`：有证据表明该规则在当前转换中成立；
- `finding`：有证据表明存在交互问题；
- `not-applicable`：该规则不适用于当前转换，必须写理由；
- `insufficient-evidence`：证据不足；
- `needs-runtime-check`：需要真实环境或运行时确认。

finding 必须绑定 `ruleId`、观察、截图或源码证据、`severity` 和 `confidence`。`proven` 级别的 finding 必须引用实际检查过的截图；组件布局规则不能只写“布局合理”，而要写清控件组、朝向、每行控件数、字号、换行、溢出和遮挡。这样，UX 规则审查就从“评审者感觉”变成了有输入、有规则、有证据、有拒绝条件的结构化产物。

### 3.4 目标环境确认

即使状态和规则都成立，finding 仍然只能在离线环境中被称为“候选”。StateProof 在 issue 之前增加目标环境确认：

- `confirmed`：在目标测试环境或获授权的现网只读环境中，按步骤复现出相同问题；
- `static-proven`：截图或源码锚点无需运行时即可独立证明；
- `not-reproduced`：按步骤操作但没有出现；
- `insufficient-evidence`：数据、权限或状态不足；
- `blocked-environment`：环境、登录态或构建信息不可用；
- `blocked-write-authorization`：复现需要写操作但未获授权。

只有 `confirmed` 和 `static-proven` 可以进入 issue。`not-reproduced` 要保留在报告中，但不能转 issue；`insufficient-evidence` 要继续调查；`blocked-*` 是阻塞，不是通过。对于 mock 与真实站的差异，还要区分 `mock_state_defect`、`live_defect`、`fixture_effect` 和 `insufficient_evidence`，避免把夹具问题误判为产品问题。

真实站校准使用结构、数据和视觉三类保真度：结构 ≥ 0.95、数据 ≥ 0.85、视觉 ≥ 0.80；范围内 synthetic 夹具比例不得超过 20%。默认只读，任何新建、编辑、删除、导入、执行、重跑、发布或改权限操作都必须先获得即时授权。

### 3.5 一个动机例子

考虑一个商品列表页。页面有三个关键字段：`items`、`total` 和 `status`。正常状态显示列表和总数；空状态显示空态文案；失败状态显示错误提示；无权限状态显示权限说明。一个只跑正常流程的 Agent 很可能只看到“有数据”状态。一个手写 mock 可以轻松造出 `items=[]`，但如果同时返回 `total=100`，页面可能仍然显示“共 100 条”，于是截图里既有空态文案又有 100 条总数。这个状态“看起来能渲染”，但它是自相矛盾的。

StateProof 的处理方式是：

1. 从模板中提取 `items`、`total`、`status` 的可见义务；
2. 从组件和 service 中追踪字段血缘，确认它们来自同一个列表接口；
3. 从真实响应、类型或 Schema 中得到字段约束；
4. 加入项目不变量，例如 `total >= items.length`、空列表时 `total` 必须为 0、失败态不能同时显示成功总数；
5. 用 Playwright 命中请求并回读页面；
6. 只有响应校验和 DOM 回读同时通过，才标记为 `frontend-verified`；否则标记为 `rejected` 或 `unresolved`。

这个例子说明：状态构造的难点不是“生成一个 JSON”，而是“生成一个与页面义务、字段关系和运行时行为同时一致的见证”。

### 3.6 研究问题

本文围绕以下六个研究问题展开：

**RQ1：框架感知的静态分析能否准确恢复页面可见义务和字段血缘？**

衡量指标：义务提取的 Precision/Recall/F1、字段血缘的 Precision/Recall、`unresolved` 比例、跨框架一致性。

**RQ2：基于可见义务的等价类合并和成对组合，能否在控制状态数量的同时保留代表性状态？**

衡量指标：状态压缩率、人工状态集的覆盖率、关键状态召回率、重复状态比例、漏状态数量。

**RQ3：契约化响应见证能否稳定构造目标 UI 状态？**

衡量指标：Schema 通过率、跨字段不变量通过率、请求命中率、DOM 回读成功率、状态区分度。

**RQ4：分级证据门禁能否减少伪 verified 和伪通过？**

衡量指标：伪 verified 数量、错误通过率、错误拒绝率、`unresolved` 保留率、Agent 绕过尝试的拦截率。

**RQ5：规则约束的 UX 审查能否在验证后的状态转换上稳定产出可解释、可复核的 finding？**

衡量指标：规则覆盖率、finding 的 Precision/Recall、规则结果一致性、`insufficient-evidence` 比例、组件布局/交互逻辑/样式依赖专项审计通过率、finding 证据完整率。

**RQ6：经过 UX 审查的 finding 能否在目标环境复现，并与 Agent-only、mock-only、rule-only 方案相比改善端到端效用与成本？**

衡量指标：`confirmed`/`static-proven`/`not-reproduced`/`insufficient-evidence` 比例、环境阻塞率、mock 与真实差异分类、真实 issue 数、每个 finding 的成本、运行时间、LLM 调用次数、重复运行一致性。

## 4 方法

### 4.1 总体流程

StateProof 的流水线如下：

```text
源码
  -> 框架适配与页面模型
  -> 可见义务 obligations
  -> 字段血缘 lineage
  -> 有限状态 partition
  -> 响应见证 witness
  -> 运行时观测 runtime
  -> 证据判定 verify
  -> 状态图与转换 transition
  -> UX 规则审查
  -> 目标环境确认
  -> 状态矩阵、证据卡与 issue 候选
```

这条流水线有五个设计原则：

1. **静态分析负责提出可解释的结构，不负责宣布状态成立；**
2. **mock 负责提供受控刺激，不负责证明页面真的消费了它；**
3. **运行时负责证明消费和回读，但不能脱离义务和契约单独成立；**
4. **UX 规则负责判断状态变化是否合格，但不能替代状态证据和业务上下文；**
5. **真实环境确认负责区分产品缺陷和夹具/环境差异，但不能把环境阻塞当成通过。**

### 4.2 框架适配与页面模型

第一层不是直接扫字符串，而是建立框架感知的页面模型。对 React/Vue 应用，分别使用 Babel/TypeScript AST 和 Vue SFC 编译器解析：

- 路由与页面入口；
- 组件树与模板条件；
- 状态变量、props、computed、store 访问；
- 事件绑定与动作；
- service 调用与请求入口；
- 模板语法到运行时语义的映射。

这一层的目标不是做 whole-program 分析，而是做有限深度、可解释、可退化的分析。对无法解析的动态拼接、运行时 SDK、复杂高阶函数，显式记录为 `unresolved`，而不是猜成 `static`。

框架适配器的价值在于复用：同一套 React/Vue 适配器可以服务多个项目，避免每个项目重新写正则和人工规则。这一点对跨项目评估很重要。

### 4.3 可见义务提取

对每个页面，StateProof 提取以下义务：

- 必显文本：标题、空态文案、错误提示、权限提示、加载提示；
- 条件渲染：`v-if`、三元表达式、`&&`、early return、条件 class；
- 数据驱动区域：列表、卡片、表格、分页、计数；
- 交互控件：按钮、输入框、页签、弹窗、抽屉、菜单；
- 状态约束：禁用、只读、隐藏、数量上限、布局溢出；
- 上下文约束：路由参数、权限、设备、视口、特性开关。

每条义务都带来源文件和行号，并标注置信度。义务不是“页面上有什么”的扁平清单，而是“在某个状态下必须成立什么”的约束。

产物示例：

```json
{
  "page": "product-list",
  "obligations": [
    {
      "id": "O-EMPTY-TEXT",
      "kind": "required_text",
      "value": "暂无商品",
      "condition": "items.length === 0 && !loading && !error",
      "source": "src/views/ProductList.vue:42",
      "confidence": "static"
    }
  ]
}
```

### 4.4 字段血缘分析

字段血缘回答一个具体问题：**页面上的某个可见事实，来自哪个请求的哪个字段？**

分析采用有限深度数据流：

```text
模板表达式
  -> 组件变量 / props / computed
  -> service 函数
  -> fetch / axios / request 调用
  -> 请求路径与响应字段
```

每条边记录：

- 源表达式与目标字段；
- 传播路径；
- 置信度：`static`、`candidate`、`unresolved`；
- 证据：AST 节点、文件行号、类型信息、动态 trace（如有）；
- 断点原因：store/context/hook/动态 import/SDK/运行时拼接。

动态 trace 可以用来修补静态分析的缺口，但修补必须被记录为“辅助证据”，不能把原本 `unresolved` 的边直接改写成 `static`。这一点是 StateProof 与“用 Agent 猜字段关系”的关键区别。

### 4.5 状态划分与等价类

状态不能机械穷举。StateProof 先提取状态轴，再按可见差异合并等价类。

状态轴包括：

- 数据形状：空、非空、单条、多条、超长、缺字段；
- 请求状态：加载中、成功、失败、超时、重试；
- 权限状态：匿名、普通用户、管理员、无权限；
- 路由状态：默认、带参数、非法参数、不存在；
- 交互状态：页签、弹窗、抽屉、分页、筛选、排序；
- 设备状态：桌面、移动端、窄屏、横屏；
- 特性状态：开关开启/关闭、灰度、降级。

对每个候选状态计算可见义务签名：

```text
signature(s) = normalize(O(s)) + context_axes(s)
```

如果两个状态的义务签名相同，则合并为一个等价类；如果义务签名不同，则保留为不同状态。随后采用“关键状态优先 + 成对组合”的策略：

1. 先覆盖所有关键状态：空、失败、无权限、加载、边界；
2. 再对页签、弹窗、设备等维度做成对组合；
3. 对每个状态绑定响应见证或标记 `no-witness`；
4. 输出状态数量、压缩率、覆盖理由和未覆盖原因。

这不是为了证明状态空间被穷尽，而是为了在有限预算下获得可解释的代表性覆盖。

### 4.6 响应见证与契约化 mock

响应见证的优先级如下：

1. 真实接口响应快照；
2. TypeScript 类型、OpenAPI、后端 DTO；
3. JSON Schema + 项目不变量；
4. Agent 候选（只能作为 `candidate`）。

每个见证记录：

- 请求方法、路径、查询参数；
- 响应字段和摘要哈希；
- 字段覆盖情况；
- 跨字段不变量；
- 来源类型：`real-snapshot`、`openapi`、`typescript`、`schema`、`agent-candidate`；
- 抓取时间、URL、脱敏状态；
- 适用的页面、状态和视口。

mock 生成后必须通过四类校验：

1. **结构校验**：字段、类型、必填项符合 Schema；
2. **完整性校验**：页面实际消费的字段都被提供；
3. **一致性校验**：跨字段不变量成立；
4. **目标校验**：该响应确实能触发目标状态，而不是另一个状态。

真实响应快照是强见证，但它只证明“后端曾经这样返回过”，不证明“后端契约允许这样返回”。因此，没有后端契约时，最高只能到 `frontend-verified`。

### 4.7 运行时观测

StateProof 使用 Playwright 驱动真实前端，并记录：

- 实际命中的 mock 请求；
- 请求方法和路径；
- 响应哈希；
- 页面目标文本/选择器的回读结果；
- 快照和 PNG 哈希；
- 控制台错误、未捕获异常和关键网络失败；
- 设备视口和页面滚动状态。

运行时观测要回答三个问题：

1. 页面是否真的请求了目标接口？
2. 页面是否真的消费了见证中的字段？
3. 页面的可见结果是否满足义务？

只满足其中一个或两个，不足以标记 `frontend-verified`。

### 4.8 证据判定

判定规则采用状态机，而不是“Agent 说了算”：

```text
candidate
  -> rejected           运行时与候选冲突
  -> no-witness         没有响应见证
  -> unresolved         血缘或契约无法继续
  -> frontend-verified  请求命中 + 响应校验 + DOM 回读
  -> backend-confirmed  frontend-verified + 后端契约一致
```

关键约束：

- Agent 不能直接把状态写入 `frontend-verified`；
- 没有请求命中，不能进入 `frontend-verified`；
- 没有 DOM 回读，不能进入 `frontend-verified`；
- 没有后端契约，不能进入 `backend-confirmed`；
- 任何 mock 生成失败都必须保留为 `no-witness` 或 `unresolved`，不能静默丢弃。

### 4.9 UX 规则审查

验证后的状态不是终点。StateProof 从状态图和动作序列生成 transition packet，把相邻状态作为审查单元。每个 packet 至少包含：

- `fromState`、`action`、`toState`；
- 从态和到态截图；
- 状态断言和关键 DOM 回读；
- 相关源码位置；
- 需要回答的 20 条 UX 规则；
- 动作类型：提交、执行、删除、上传导入、批量、查询筛选、导航；
- 组件布局、交互逻辑和样式依赖的专项检查项。

审查结果必须逐条回答规则，并区分 `pass`、`finding`、`not-applicable`、`insufficient-evidence`、`needs-runtime-check`。finding 进入 issue 候选前必须满足：

1. 绑定合法 `ruleId`；
2. 有具体观察，不能只写“布局合理”或“视觉正常”；
3. 有截图、DOM 或源码证据；
4. `proven` 级别必须引用实际检查过的截图；
5. 组件场景的布局规则必须写清控件组、朝向、每行控件数、字号、换行、溢出和遮挡；
6. 交互动作必须按动作类型回答重复提交、失败保留、取消、进度、幂等、影响范围和恢复路径；
7. 样式依赖问题必须落到组件库 CSS、全局样式入口或共享组件，不能只记“外观差异”。

UX 规则审查是“规则证据层”，不是最终裁决层。它可以借助 Agent 提高效率，但 Agent 不能跳过规则、伪造截图引用或把 `insufficient-evidence` 改写成 `pass`。

### 4.10 目标环境确认

离线 mock 中的 finding 只是候选。StateProof 在 issue 之前执行目标环境确认，默认使用测试环境；只有用户明确提供现网只读入口和权限时才使用现网。确认记录包括：

- 环境、URL、构建号/commit、账号角色；
- 数据条件和前置步骤；
- 期望、实际和复现步骤；
- 截图、DOM 和网络证据；
- 是否需要写操作、是否已获授权；
- 复现时间和证据指纹。

确认结果使用六种状态：`confirmed`、`static-proven`、`not-reproduced`、`insufficient-evidence`、`blocked-environment`、`blocked-write-authorization`。只有 `confirmed` 和 `static-proven` 可以进入人工确认和 issue；`not-reproduced` 保留在报告中但不转 issue；`insufficient-evidence` 继续调查；`blocked-*` 必须先解决环境或授权问题。

为了判断 mock 是否足够接近真实站，StateProof 还执行真实站校准：

- 结构保真度 ≥ 0.95；
- 数据保真度 ≥ 0.85；
- 视觉保真度 ≥ 0.80；
- 范围内 `synthetic` 夹具比例 ≤ 20%；
- 每个 `synthetic` 夹具必须有合法豁免原因和证据；
- 默认只读，写操作必须即时授权；
- 差异分类为 `source_exact`、`fixture_effect`、`live_only`、`mock_state_defect`、`live_defect` 和 `insufficient_evidence`。

这一步把“离线截图里看起来有问题”与“目标环境里真实存在问题”分开。没有现场确认时，系统必须输出 `needs-runtime-check` 或 `insufficient-evidence`，而不是自动宣称 `confirmed`。

### 4.11 Agent 的边界

Agent 可以：

- 解释业务语义和不明显的页面目标；
- 提出无法静态推导的字段关系候选；
- 建议缺失的状态轴；
- 处理 `unresolved` 的证据收集；
- 辅助生成 transition packet、审阅 finding 和推荐修复。

Agent 不可以：

- 把候选关系写成 `static`；
- 把 Agent 猜测的响应写成 `real-snapshot`；
- 直接写入 `frontend-verified` 或 `backend-confirmed`；
- 用“看起来对”替代请求命中和 DOM 回读；
- 把没有后端契约的本地 mock 说成 `backend-confirmed`；
- 跳过 UX 规则、伪造截图引用或把 `insufficient-evidence` 写成 `pass`；
- 把未在目标环境复现的 finding 写成 `confirmed`。

Agent 是加速器，不是证据源。这个边界既保证方法可复核，也避免项目退化成“提示词工程”。

### 4.12 输出与报告

StateProof 的输出不是一堆截图，而是一组可审计的产物：

- 页面模型与义务清单；
- 字段血缘图；
- 状态矩阵和等价类；
- 响应见证与 provenance；
- 运行时观测记录；
- 证据判定结果；
- 状态转换与 transition packet；
- UX 规则结果与专项审计记录；
- 目标环境确认记录和六种 liveCheck 状态；
- `unresolved` 和 `no-witness` 队列；
- 可离线打开的快照和 PNG；
- 交互 finding、证据卡和 issue 候选。

报告必须把“已验证”“未覆盖”“缺证据”“被否定”“规则待确认”“环境阻塞”分开呈现，避免把未知状态混入通过率。

## 5 评估计划

### 5.1 研究对象

计划选择 6–10 个开源 Web 应用，覆盖：

- React 与 Vue 至少各两个；
- 有后端与无后端至少各两个；
- 列表/详情、表单流程、权限页面、页签/弹窗、移动端页面至少各一个；
- 一个当前已跑通的真实全栈项目，用于展示完整证据链；
- 一个只读公开站点，用于验证现网校准和离线快照；
- 一个带后端契约的项目，用于验证 `backend-confirmed` 的边界。

当前周期表项目可以作为第一个工程试点：它已经具备真实前端、mock 拦截、离线快照、PNG、审计门禁和至少一个候选交互 finding。但试点结果只用于证明链路可行，不作为论文级覆盖结论。

### 5.2 人工真值

对每个页面建立人工状态清单：

- 两名标注者独立列出关键状态；
- 标注每个状态的义务、触发条件、数据要求；
- 对分歧进行讨论并记录裁决理由；
- 随机抽样复核一致性；
- 保留一部分状态作为 held-out 集，不用于规则调优。

人工真值不是“所有可能状态”，而是“对该页面有交互意义、可被测试的代表状态集合”。论文必须明确这一点，避免把覆盖率说成完备性。

对 finding 还要建立现场真值：由第二名评审在不知道规则结果的情况下，用同一步骤在目标环境复现，并记录 `confirmed`、`static-proven`、`not-reproduced`、`insufficient-evidence` 或 `blocked-*`。现场真值用于判断规则审查是发现了产品问题，还是只发现了夹具/环境问题。

### 5.3 对比基线

设置五类基线：

1. **Agent-only**：LLM + Playwright 自主探索，用任务驱动方式点击页面并截图，不引入静态义务和契约门禁。
2. **Static-only**：只做义务和血缘提取，不做 mock 构造和运行时验证，输出静态候选。
3. **Mock-only**：用 LLM 或人工生成响应夹具并渲染截图，不追踪字段血缘，不做跨字段不变量和 DOM 回读。
4. **Rule-only**：直接对截图/页面应用 20 条 UX 规则，不要求状态证据、转换包或现场确认，用于检验“规则本身”与“证据化流程”的差异。
5. **Manual representative**：人工挑选代表状态并手写场景，作为高质量但高成本的上界基线。

如果条件允许，再加入一个传统爬虫/录制回放基线，用于说明“可达性”和“状态证据”的差别。

### 5.4 实验与指标

**E1：义务与血缘提取（RQ1）**

- 与人工标注比较 Precision/Recall/F1；
- 统计 `static`、`candidate`、`unresolved` 的比例；
- 按框架、页面类型、数据访问方式分组；
- 分析失败原因：store/context、动态 import、SDK、计算属性、模板表达式。

**E2：状态划分与覆盖（RQ2）**

- 比较全组合、等价类合并、成对组合的状态数量；
- 计算对人工真值的状态覆盖率和关键状态召回率；
- 统计重复状态、无效状态和 `no-witness` 比例；
- 分析哪些状态被合并、哪些被错误合并。

**E3：见证与 mock 有效性（RQ3）**

- Schema 通过率；
- 跨字段不变量通过率；
- 请求命中率；
- DOM 回读成功率；
- 同一状态在不同运行中的哈希稳定性；
- 与真实响应快照的字段覆盖对比。

**E4：证据可靠性（RQ4）**

- 伪 verified 数量：标记为 `frontend-verified` 但人工复核不成立；
- 错误拒绝数量：实际成立但被判为 `rejected`；
- `unresolved` 保留率；
- Agent 绕过门禁的负向测试通过率；
- 人工复核一致性。

**E5：UX 规则审查（RQ5）**

- 规则覆盖率：每条 transition 是否逐条回答；
- finding 的 Precision/Recall 和人工复核一致性；
- 规则结果在不同评审者/运行之间的一致性；
- `not-applicable`、`insufficient-evidence`、`needs-runtime-check` 的比例；
- 组件布局、交互逻辑、样式依赖专项审计通过率；
- finding 是否绑定 ruleId、截图/源码证据、severity、confidence；
- 与 Rule-only 基线相比，状态证据是否降低了“看图误判”。

**E6：目标环境确认（RQ6）**

- `confirmed`、`static-proven`、`not-reproduced`、`insufficient-evidence` 的比例；
- `blocked-environment`、`blocked-write-authorization` 的比例和原因；
- mock 与真实站差异分类：`fixture_effect`、`mock_state_defect`、`live_defect`、`insufficient_evidence`；
- 真实站结构/数据/视觉保真度分布；
- synthetic 夹具比例和豁免合法性；
- 从 finding 到 issue 的转化率和人工确认成本。

**E7：端到端效用与成本（RQ6）**

- 每页发现的有效交互问题数量；
- 每页确认成立的真实问题数量；
- 每个 finding 的平均运行时间；
- 每个状态的 LLM 调用次数和 token 成本；
- 静态分析时间、渲染时间、总耗时；
- 与 Agent-only、mock-only、rule-only 的覆盖率/成本对比；
- 重复运行的一致性。

### 5.5 消融实验

至少做以下消融：

1. **去掉框架适配**：退化为通用正则/AST 扫描，观察义务和血缘下降多少；
2. **去掉等价类合并**：退化为全组合，观察状态数量和成本如何爆炸；
3. **去掉成对组合**：只做单轴覆盖，观察关键组合状态漏检；
4. **去掉 Schema/不变量**：只检查“能渲染”，观察伪 verified 增加多少；
5. **去掉运行时回读**：只用截图或响应哈希，观察错误通过率；
6. **去掉 Agent 门禁**：允许 Agent 写 `verified`，观察伪造和过度声明；
7. **去掉动态 trace 修补**：观察 `unresolved` 比例和血缘覆盖率变化；
8. **去掉 UX 规则层**：只输出状态截图，观察真实交互问题发现率；
9. **去掉现场确认**：把离线 finding 直接当 issue，观察误报和夹具问题比例；
10. **去掉真实站校准**：不做结构与数据保真度检查，观察 mock 状态缺陷。

消融的目的不是证明每个模块都“有用”，而是证明每个模块解决了哪一个具体失败模式。

### 5.6 案例研究

选择 2–4 个案例展示完整证据链：

- 一个空态/失败态：说明状态如何由见证构造；
- 一个权限或边界状态：说明 Agent 难以稳定到达，但静态分析可以提出；
- 一个 UX 规则 finding：展示 transition、规则结果、截图/源码证据和严重级别；
- 一个真实环境确认案例：展示离线候选如何经过 `confirmed` 或 `static-proven` 进入 issue，或者如何被标为 `not-reproduced`/`blocked-*`。

当前周期表试点中的“移动端首屏被自动打开的详情抽屉占满”可以作为候选案例之一。论文中应把它写成证据链，而不是单张截图：页面义务是什么、哪个状态触发了抽屉、运行时如何回读遮挡关系、UX-05/UX-06 规则结果是什么、是否在目标环境复现、最终判定为什么成立。

### 5.7 预期结果

我们预期：

- 框架感知的静态分析能显著降低 `unresolved`，并提高字段血缘的可解释性；
- 等价类合并和成对组合能在状态数量可控的前提下覆盖更多关键状态；
- 契约化见证能显著降低“能渲染但状态不成立”的伪通过；
- 运行时回读和 Agent 门禁能减少伪 verified；
- 规则约束的 transition 审查能提高 finding 的可解释性和评审一致性，并减少“看图感觉”式误判；
- 目标环境确认能显著降低把夹具问题、视口问题或环境问题写成产品缺陷的比例；
- 真实站校准能暴露 mock 结构和数据偏差，避免离线状态与目标环境脱节；
- 相比 Agent-only，StateProof 的初始成本更高，但单位有效状态的重复成本更低、结果更稳定；
- 在没有后端契约时，StateProof 会更多地输出 `frontend-verified` 和 `unresolved`，而不是虚假的 `backend-confirmed`。

这些是待验证假设，不是本文的既成结论。

## 6 可实现性与实施计划

### 6.1 已有基础

这条路线不是从零开始。当前 skill 仓库已经具备 S0–S8.5 的工程骨架：

- 页面与字段的起步扫描；
- mock 拦截、动作执行、离线快照和 PNG；
- 审计门禁、分支归属、字段喂养和产物一致性检查；
- 20 条中文 UX 规则、transition packet、审查提交门禁；
- 组件布局、交互逻辑和样式依赖专项审计；
- 真实站复现队列、六种 `liveCheck` 状态和 issue 资格门禁；
- 真实站校准、结构/数据/视觉保真度和 synthetic 豁免机制。

这降低了“论文原型无法落地”的风险。当前仓库的测试、负向门禁和真实项目试点已经证明了基本链路可行。另一方面，README 也明确记录了 `state/*.cjs` 尚未实现：框架感知的义务/血缘、状态划分、响应见证、运行时观测和证据判定仍然是新增工作。论文不能把“已有截图链路”说成“状态证据能力已经完成”。

### 6.2 最小可发表单元

为了让研究范围可控，先定义一个最小可发表单元（Minimum Publishable Unit, MPU）：

- 2 个框架：React 和 Vue；
- 4–6 个开源应用；
- 每个应用 2–3 个页面；
- 20–30 个代表状态；
- 10–15 个状态转换；
- 5–8 个经规则审查的 finding；
- 2–3 个经真实测试环境或现网只读确认的 finding；
- 1 个带后端契约的项目，用于验证 `backend-confirmed`；
- 1 个公开只读站点，用于验证真实站校准；
- Agent-only、static-only、mock-only、rule-only 和人工代表状态集五个基线；
- 至少 5 组消融实验。

这个规模足以回答 RQ1–RQ6，又不会把论文拖入“全框架、全状态、全业务”的不可完成任务。

### 6.3 分阶段实施

以下是单人或小团队、复用现有仓库时的粗略计划：

| 阶段 | 时间 | 产出 | 可行性依据 |
|---|---:|---|---|
| P0 规格与夹具 | 1 周 | obligations/lineage/witness/observation/verdict 的 JSON 契约；现有产物映射；负向测试 | 现有 gate 和 report 结构可直接扩展 |
| P1 静态提取 | 2–3 周 | React/Vue 的义务和一层 service 血缘；置信度与 `unresolved` | Babel/TS/Vue compiler 成熟；限定深度 |
| P2 状态与见证 | 2–3 周 | 状态轴、等价类、成对组合、Schema/不变量校验、mock 生成 | 现有 mock renderer 可复用；Ajv 成熟 |
| P3 运行时与判定 | 2 周 | 请求命中、响应哈希、DOM 回读、六类 verdict 和门禁 | Playwright route 已有基础 |
| P4 UX 与现场确认 | 2 周 | transition packet、20 条规则、liveCheck、保真度校准 | 现有 UX 规则和 S8.5 门禁可复用 |
| P5 评估与论文 | 2–3 周 | 4–6 个应用、基线、消融、案例和写作 | MPU 范围可控 |

总计约 10–14 周。若从零实现、没有现有 mock/UX/复现骨架，周期更接近 4–6 个月。这个估算的前提是：第一版只做 React/Vue、有限深度数据流、每页 2–3 个代表页面，不追求 whole-program 分析或全状态覆盖。

### 6.4 技术依赖与降级路径

可实现性依赖于把“必须自动化”和“可以降级”分开：

| 能力 | 首选实现 | 不可用时的降级 |
|---|---|---|
| 模板与条件解析 | Babel、TypeScript AST、Vue SFC compiler | 退化为 AST + 手工标注，但仍保留来源和置信度 |
| 字段血缘 | 一层 service → request 数据流 | 超过深度的边标 `unresolved`，不猜成 `static` |
| mock 响应 | 真实快照、TypeScript/OpenAPI、JSON Schema | 无契约时最高 `frontend-verified` |
| 运行时观测 | Playwright route + DOM 回读 | 无运行时证据时不能给 `frontend-verified` |
| UX 审查 | 20 条规则 + transition packet | 规则不适用时写 `not-applicable`，证据不足时写 `insufficient-evidence` |
| 现场确认 | 测试环境或现网只读 | 无环境时标 `blocked-environment`；无写权限时标 `blocked-write-authorization` |
| 真实站校准 | live 采集 + 结构/数据/视觉保真度 | 无 live 时使用合法 synthetic waiver，但比例 ≤ 20% |

这张表的含义是：论文允许“不知道”，但不允许“把不知道写成通过”。这也是可实现性的核心：每一层都有明确的降级状态，方法不会因为某个昂贵组件缺失而整体失效。

### 6.5 关键风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| 静态血缘在 store/context/hook/SDK 处断裂 | 义务或字段关系缺失 | 限定深度、记录断点、动态 trace 修补、保留 `unresolved` |
| mock 快照过期或与真实站不一致 | 误报或状态不成立 | provenance、时间戳、真实站校准、差异分类 |
| UX 规则主观 | 评审者不一致 | 双人标注、规则级证据、`insufficient-evidence`、人工裁决 |
| 真实环境不可用 | finding 无法确认 | 测试环境优先、只读现网、`blocked-*` 状态、synthetic 豁免 |
| 人工真值成本高 | 评估规模受限 | MPU 页面抽样、held-out、先做 2 个框架 |
| LLM 非确定性 | 结果难复现 | 固定任务模板、记录模型/提示/温度、重复运行、Agent 只做候选 |
| 状态组合爆炸 | 运行成本失控 | 等价类合并、关键状态优先、成对组合、状态上限和未覆盖报告 |

### 6.6 Go / No-Go 门槛

建议在正式大规模评估前设置以下门槛：

- **Go**：React/Vue 至少各一个项目能稳定提取义务和一层血缘；mock 见证能通过 Schema/不变量；Playwright 能记录请求命中和 DOM 回读；至少 1 个 finding 经真实环境确认；Agent 绕过门禁的负向测试全部拦截。
- **Narrow**：如果静态血缘在关键页面大面积 `unresolved`，把论文范围缩到“模板级义务 + 路由/接口级见证”，不声称完整字段血缘。
- **Pivot**：如果真实站访问完全不可用，把贡献转为“离线证据分级 + static-proven finding”，把 `backend-confirmed` 和现场复现降为未来工作。
- **No-Go**：如果无法稳定构造目标状态，或运行时观测不能区分目标状态和其他状态，则不应继续包装成“状态验证”，应回到测试夹具和人工审查。

这些门槛既是工程检查，也是论文诚实性的保护：先证明最小闭环，再扩展范围。

## 7 有效性威胁

### 7.1 构念效度

“可见义务”是否覆盖了用户真正感知的交互状态，依赖规则和标注质量。某些隐式 UX 约束难以从源码中提取，例如视觉层级、动效可感知性和业务语义。缓解方式是：人工真值双人标注、保留 `unresolved`、把视觉保真作为辅助指标而不是状态成立标准。

### 7.2 内部效度

静态分析可能被 store、context、hook、动态 import、SDK 和运行时拼接打断；动态 trace 可能过拟合测试路径；mock 快照可能过期。缓解方式是：有限深度分析、置信度分级、provenance、时间戳、重复运行和负向测试。

### 7.3 外部效度

第一版主要覆盖 React/Vue；Angular、SSR/SSG、微前端、设计系统和跨域鉴权可能不同。评估应明确框架版本和项目类型，不把单框架结论外推到所有 Web 应用。

### 7.4 结论效度

状态覆盖率不是状态空间完备性；成对组合不是全组合；人工真值也不是绝对真值。论文应报告未覆盖状态、`no-witness` 和 `unresolved`，并把“没有发现”与“没有覆盖”分开。

### 7.5 UX 规则与现场确认

20 条 UX 规则是启发式规则，不是业务正确性的充分条件；不同评审者对同一条规则可能有不同判断。真实环境确认也可能受账号、数据、构建和功能开关影响。缓解方式是：双人独立标注、规则级证据、`insufficient-evidence`/`blocked-*` 状态、真实站校准，以及把“规则 finding”和“现场 confirmed”分开报告。

### 7.6 视觉保真

动画、Canvas、3D、时间和随机数据会造成截图差异。StateProof 不以像素级一致作为状态判定标准，而以义务、字段消费和 DOM 回读为主；视觉差异只用于发现布局和可读性问题。

## 8 结论

本文把交互回归中的状态构造问题从“让 Agent 多点几个页面”推进到“为每个状态建立可复核的证据链”。StateProof 的核心不是更大的提示词，而是五个互补的机制：框架感知的静态分析负责提出结构和义务，契约化 mock 负责提供受控数据见证，运行时观测负责证明页面真的消费并回读了这些数据，UX 规则负责判断状态变化是否合格，目标环境确认负责区分产品缺陷和夹具/环境差异。Agent 只处理 `unresolved`，不能越过任何一层证据门禁。

如果这条路线成立，它将带来四个变化：

1. 交互走查的产物从“截图集合”变成“状态证据矩阵”；
2. mock 从“能渲染的 JSON”变成“有来源、有约束、有 provenance 的响应见证”；
3. UX 审查从“看图感觉”变成“transition + 规则 + 证据 + 拒绝条件”；
4. 评估从“跑了多少页面”变成“证明了多少状态、确认了多少 finding、拒绝了多少伪通过、保留了多少未知”。

我们最终要回答的，不是“Agent 能不能点到这个页面”，而是“我们能否说清楚这个状态为什么成立、这个变化为什么有问题、这个问题为什么在目标环境真实存在，并且让别人复核”。

## 附录：关键参考文献（草稿）

- Mesbah, Bozdag, van Deursen. Crawling AJAX by Inferring User Interface State Changes. ICWE 2008.
- Mesbah, van Deursen, Lenselink. Crawling Ajax-Based Web Applications through Dynamic Analysis of User Interface State Changes. ACM TWEB, 2012. DOI: 10.1145/2109205.2109208.
- Pellegrino, Tschürtz, Bodden, Rossow. jÄk: Using Dynamic Analysis to Crawl and Test Modern Web Applications. RAID 2015.
- Eriksson, Pellegrino, Sabelfeld. Black Widow: Blackbox Data-driven Web Scanning. IEEE S&P 2021.
- Stafeev, Recktenwald, De Stefano, Khodayari, Pellegrino. YURA Scanner: Leveraging LLMs for Task-driven Web App Scanning. NDSS 2025. DOI: 10.14722/ndss.2025.240388.
- Diwangkara, Cao. TRANSPARENT: Taint-style Vulnerability Detection in Generic Single Page Applications through Automated Framework Abstraction. NDSS 2026. DOI: 10.14722/ndss.2026.241721.
- Deng et al. Mind2Web: Towards a Generalist Agent for the Web. NeurIPS 2023.
- Zhou et al. WebArena: A Realistic Web Environment for Building Autonomous Agents. ICLR 2024.
- Nielsen, Molich. Heuristic Evaluation of User Interfaces. CHI 1990. DOI: 10.1145/97243.97281.
- Marchetto, Tonella, Ricca. State-Based Testing of Ajax Web Applications. ICST 2008. DOI: 10.1109/ICST.2008.22.
- Mesbah, van Deursen, Roest. Invariant-Based Automatic Testing of AJAX User Interfaces. ICSE 2009. DOI: 10.1109/ICSE.2009.5070522.
- 工具与标准：Playwright、MSW、Pact、Prism、Ajv、Schemathesis、RESTler、PICT、axe-core、WCAG 2.2。

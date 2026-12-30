# 从功能图到单页面多步交互测试

本文介绍可选的功能图模式。`main.py run` 默认使用[基于点击状态图的多步对照](PIPELINE.md#从实际点击记录生成多步对照)。在主流程中使用功能图，请传入 `--depth-mode functions`。

`python3 main.py functions` 对配置中选定的 Vue 页面做功能级测试。先在功能图上选择可能违反业务预期的路径，再按路径查询按钮、条件和状态子图。一个表单可以同时属于新增和编辑。运行时执行真实 UI 操作，业务响应由每个场景独立的 Mock 提供。

每个测试场景限定在一个页面内。可以一次选择多条路由并行执行，各页独立建图和验证。新增、编辑、弹窗切换、列表筛选、失败重试和请求乱序等操作可以在同一页内自由组合。

- 规则只沿页内依赖生成路径。模型或 `--plans` 提交的假设如果混用路由，会在规划时报告假设 ID 并停止。
- `--from-graph` 读取旧快照时，在新目录中移除跨页依赖和旧版用于跳转的列表节点，原快照保持不变。规则编号可能变化，比较历史结果应按功能序列、预期结果和规则类型匹配。
- 执行器检查页面路径和哈希路由，允许筛选或分页带来的查询参数变化。若应用跳到其他页面，当前路径停止，结果标为证据不足。

## 逐步检查 UX

`functions` 和 `run` 的深度探索默认检查每条已完成且对照有效的单页路径。规则、模型、混合策略和 `--plans` 共用这套检查，不需要额外填写契约或调用模型。

| 检查对象 | 复核线索 |
| --- | --- |
| 操作反馈 | 同一步中不同提示元素显示相同短文案、请求失败却提示成功、失败后未观察到提示或页内报错 |
| 操作恢复 | 请求结束后仍在加载、失败后操作按钮持续禁用或无法重试 |
| 表单与数据 | 提交失败后输入清空或弹窗关闭、取消后立即重开出现旧输入、重复发送相同写请求、保存并重读列表后仍显示旧值 |

检查复用步骤截图和请求记录，不新增点击或页面。判断缺少反馈前，要求失败请求已结束且至少观察 1.5 秒。已有查询重试窗口的场景复用该窗口。只有最后一步出现可疑加载、失败后按钮禁用或缺少反馈时，才额外观察 2 秒（虚拟时钟启用时按页面时间计算）。中间步骤保持原时序。未完成的请求、缺少必要证据的检查和证据不足的场景不作相应判定。

在输出目录的 `functional/FUNCTIONS.md` 查看截图。`functional/ux-checks.json` 中，`evaluated` 和 `hits` 分别统计各项实际检查和触发的步骤数，`observations` 定位场景、步骤和信号，`promoted` 列出仅因通用检查而转为待复核的场景。步骤中的 `uxChecks` 用 `true` 表示触发，缺少键表示未判定。已有异常的路径保留原分组，补充信号不单独计为缺陷。

开启 `--replay` 时，在 `functional/reproduction.json` 的 `uxSignals` 中单独记录同一步骤每个信号是否重现。每轮 `true` 表示重现，`false` 表示未触发，`null` 表示未判定。只有每一轮都重现才计为稳定。

结果需要复核。自定义提示和非标准表单可能无法识别，取消后保留草稿也可能是产品设计。列表检查要求 Mock 依据提交字段更新记录，并能在可见单元格中区分新旧值。

## 在本工作区试跑

在 `mock-skill/` 下执行。使用 Python 3.10+、Node 22 和[已有 Node 依赖](PIPELINE.md#一准备)。只给项目目录就能建图，无需运行站点、登录、已有状态图或业务契约。

```bash
export NODE_PATH="$PWD/../demo-app/preview/tmp/node_modules"
python3 main.py functions --root ../testset/vue3-element-admin \
  --route /system/notice --route /system/role \
  --stage graph --out ../testset/_out/map-demo
```

打开 `functional/GRAPH.md` 查看功能、依赖、入口条件、处理函数和源码行。删除 `--stage graph` 会继续生成假设和可执行候选。

`--root` 遍历 `src/views` 与 `src/pages` 下的 Vue 文件，跳过 components、widgets、partials 等目录。目录中的 index.vue 使用父目录作为标识。例如 `src/views/system/notice/index.vue` 对应 `/system/notice`。这些静态标识可能与路由别名、动态路由不同。非约定目录、同名页面可用 `--config` 指定 root 和 pages，建图及规划可省略 base。

执行浏览器测试时需要运行中的应用、实际路由与登录信息。以下命令从头分析源码，再用 Chromium 执行可展开的场景。

```bash
export PW_CHANNEL=chromium
python3 main.py functions --config examples/vue3-element-admin.json \
  --route /system/notice --route /system/role \
  --stage run --jobs 3 --out ../testset/_out/source-run-demo
```

- 默认 `--stage plan` 生成图、假设和可执行候选。加 `--stage graph` 只建图。
- 每页默认 `--limit 0`，不设场景数量上限。若需限制为 30 条，可显式指定 `--limit 30`。例如复用相同源码和标记版本的广度产物，可执行 `python3 main.py functions --config examples/vue3-element-admin.json --from-run ../testset/_out/srv-vt-v3ea --out out/full --risk-first --limit 0 --stage run --jobs 4`。缺少执行条件的假设仍会写入 skipped.json。
- 默认从源码只读提取，不需要之前的覆盖率实验，也不会修改 Vue 文件。首次扫描会加载项目类型信息。可重复指定 `--route`，默认选配置内全部页面。
- 对照不同策略时，可指定 `--from-graph 已有的输出目录` 复用功能图和按钮绑定。必须保持项目路径和路由选择一致，使用新的输出目录。工具只检查路径和路由，源码或按钮标记变动后需重新建图。与 `--from-run` 互斥。
- 复用旧运行时，需保证页面、源码版本、按钮标记和以前的运行匹配。旧图缺少的写变量或 API 信息可能影响推断。静态建图时，未打标的按钮会优先用文字选择器。同名按钮和无文字图标需要核对。
- 要执行示例，请在本地启用 Vue 样例自带的 Mock，在 `../testset/vue3-element-admin` 下运行 `VITE_MOCK_ENABLED=true API_PROXY_TARGET=http://127.0.0.1:9 node node_modules/vite/bin/vite.js --host localhost --port 5315 --strictPort`。再在原命令末尾加 `--stage run --jobs 2`。端口应与配置的 base 和 login.url 一致。
- 使用隔离环境。登录和首次正常页面录制沿用原流程，会访问配置的站点。测试动作开始前建立独立上下文，优先使用步骤响应、对象夹具、录制返回及项目桩，未匹配的业务请求中止并记为证据不足。测试结论只针对当前 Mock 的前端反应。
- 建议给每次实验独立的 `--out`。不同运行复用目录时，新的结果会覆盖同名文件，旧图片可能保留。按最新 results.json 索引查看。

## 风险排序与预算

在同一源码和标记版本下，可以直接使用广度产物规划。将下面的 `--stage plan` 改为 `--stage run` 可在本地 Mock 站点执行。新输出目录与广度目录分开。

```bash
python3 main.py functions --config examples/vue3-element-admin.json \
  --from-run ../testset/_out/srv-opt-v3ea --route /system/notice --route /system/role \
  --risk-first --limit 8 --depth-seconds 120 --jobs 4 --stage plan --out out/risk-demo
```

- 规则策略默认启用 `--risk-first`，可用 `--no-risk-first` 恢复计划顺序。模型和混合策略保持按计划顺序。`--risk-first` 先在本地编译，再按页挑选可执行场景。无需模型。用 `--from-run` 时能读到历史点击确认的入口。没有广度结果也可从源码规划。
- 每轮按新增、删除、R01 旧响应覆盖、R02 加载失败后误写、R03 重复提交、R05 目标对象、R09 查询乱序、R08 读写一致性、R07 失败重试、R04 表单残留、R06 状态转换的顺序各取一组，然后再取同类变体。同类中优先选已确认入口多的、步骤少的组。该顺序是初始启发式。
- 每个对照组至少需要一个正常场景和一个异常变体，每条各占一个名额。R02 的 500 和持续等待共用一个正常对照。R09 的乱序和失败重试共用顺序查询对照。预算紧时优先保留对照和第一个变体。对照组一旦启动，时间软预算允许该组收尾。
- `--depth-seconds` 是所有路由共用的渲染软预算，需与 `--risk-first` 同用。在浏览器工作槽空闲时检查预算，已启动的组会收尾。单独运行风险优先模式会开启快速渲染和不同页面的独立并发执行，功能动作保留原有的页面内等待时间。
- 单独运行 `functions --risk-first` 会保留每步截图、请求和断言。通过全部检查且无操作或脚本错误的候选省略终态 HTML 冻结。结构或文字已不同时不再计算相对基线的像素差异，仍按原规则合并终态。加 `--full-artifacts` 恢复这些归档步骤。主流程的广度渲染保持原样。
- `functional/render/performance.json` 记录复用末步截图次数（reusedStepShots）、与回放完全一致的正常录制（matchedRecordings）、省略冻结次数（omittedSnapshots）和因按钮禁用或遮罩持续阻挡而停止的二次提交（guardedSubmits）。这些受阻操作没有发出第二次点击。
- 查看 `functional/budget.json` 的 groups 和 blocked 可核对筛选依据及缺失条件。candidates.json 记录入选计划。skipped.json 区分数量限额 budget、时间限额 time budget、对照不完整和编译失败。results.json 仅统计实际尝试的用例。没有可执行场景时会输出空结果，请同时检查场景数和跳过原因。

### 公共操作只执行一次

在 `functions --risk-first --stage run` 和主流程的快速深度测试中，若同页多条 R06、R08 路径的初始数据、操作、响应和前面每一步的断言相同，且末步仅检查控件是否可见，浏览器执行一次操作并在同一页面上检查所有目标。例如发布一次就能检查列表刷新、撤回按钮可见、编辑和删除按钮隐藏。每条假设仍有自己的功能、断言、请求记录和步骤图访问记录。多个结果可能引用同一张截图，统计重复实验时请把它们视为同一次执行。

新增和删除失败后的重试使用与单次失败检查相同的源码证据。新增重试直接再次点击提交，核对两次请求的标记字段，避免重新填表掩盖草稿丢失。删除重试要求再次看到确认框，成功响应才移除模拟记录。请求未完成、校验受阻或未验证目标时记为证据不足。

快速模式下，当计划场景数超过并发名额时，如果短场景正好结束于重试路径的失败步骤，且两条路径的初始数据、请求响应、操作和断言完全相同，则在重试前单独保存该时刻的状态、截图和请求记录。失败步骤的断言或证据不完整时独立重跑短场景。`prefixGroups` 中此类复用的 `kind` 为 `write-retry`。两条路径共享一次失败操作，统计时不能当成两次独立复现。

以下情况保留独立执行。

- 两个分支都需要不同的后续点击或请求，或初始记录、输入、接口响应、时序、前置检查不同。正常与异常对照始终分别执行。
- 合并检查遇到操作失败、异常、未匹配请求、缺失步骤、表单校验拦截或断言失败。整组会在新环境中逐条重跑，此时可能多花一次尝试的时间。
- 指定 `--no-prefix-reuse`、`--depth-seconds`、`--full-artifacts`、`--plans` 或 `--model`，以及单独的复现轮次。手写计划和还需要后续交互的分支不会从页面快照恢复。

`functional/render/performance.json` 中的 `prefixGroups` 列出共享的路由、场景编号和少打开页面的次数 `savedOpens`，`fallback` 表示拆开重试。无匹配时省略该字段。`opens` 包含基线等浏览器任务，逻辑场景数见 `functional/results.json`。若要评估页面本身的随机性，请关闭复用并重复测试。

### 单页自动写入与追测

- 从源码中寻找带字段映射与保存入口的新增表单，以及有确认框的单记录 DELETE。新增分别测成功和失败，删除分别测确认、取消和失败。写操作在独立上下文内由 Mock 拦截。保留原表单校验。提交字段、目标记录、请求完成或界面证据缺失时标为证据不足。删除通过行操作按钮的可见性判断，禁用后仍然显示的按钮不算消失。
- 自动规则模式下，`--risk-first` 先按数量选组，再在每个页面内按风险类别、未覆盖功能、已观察的异常和估算耗时调度。每组连续派发，执行结束后按原计划顺序归并。预算只在新组开始前检查。`budget.json` 的 `schedule` 记录派发顺序、得分、耗时（含排队）、激活和拒绝情况。
- 发现查询 A 迟到并覆盖 B 后，以空列表 B 再测一次顺序和乱序。编辑操作等待期间出现重复请求且同页有唯一匹配的新增表单时，比较保存后等待与再次点击。每组只追测一层。风险优先规则执行默认检查保存遮罩提前解除，可用 `--no-probe-guard-release` 关闭该项追测。数量上限包含追测，剩余名额不足两条时不会追加。用 `--limit 0` 可放开数量限制。`--plans`、`--model` 或复现轮次不追加追测。
- `adaptive.json` 是备用模板，`feedback.json` 记录激活的假设及父场景。是否实际执行以 `results.json` 为准。`differential.json` 按步骤比较对照与变体的请求次数、响应、提示、加载和表单状态，附失败断言与截图。只比较同一路由同一功能序列、正常对照通过且变体可判定的场景。差异本身不计为问题。
- `results.json` 保留严格按路径和断言分组的 `reviewGroups`，另用 `relatedGroups` 合并同一查询在空和非空结果上重现的旧值覆盖。新增、编辑属于不同操作，仍分别统计。这两种计数都需要人工复核。
- 精简归档下，按路由复用字节完全相同的步骤截图，查看每步的 `image` 字段。已成功的备用定位器只在原标记缺失且备用唯一可见时优先尝试。`render/performance.json` 记录 `identicalStepShots`、`savedStepBytes`、`reusedSelectors`，省略的计数为零。不同执行路径使用独立的浏览器环境。


## 对象、读写和查询时序

这些规则从源码、列表结构和录制数据推断测试条件，无需手写业务契约。每个场景独立回放。

| 清单项 | 操作与判定 | 适用范围 |
|---|---|---|
| R05 目标对象 | 选第二条记录，核对弹窗字段和保存请求路径中的对象 ID | 两条可区分的记录，更新路径只有一个 ID 参数 |
| R08 修改后重读 | 修改字段并保存，核对请求体和弹窗关闭。Mock 从请求体更新记录，重新打开时应看到提交值 | 字段与记录能明确对应。只验证前端读取结果，无法证明服务端持久化 |
| R09 查询乱序 | 依次查询 A 和 B。对照按序返回，实验组先返回 B，确认 B 已显示后再放行 A。最后输入框和结果都应保留 B | 能绑定到列表字段的搜索框。核对两次 GET 的查询参数或 POST 列表查询的请求体。前置操作或对照失败时记为证据不足 |
| R09 查询失败与重试 | 查询 A 成功后让查询 B 返回 500，观察自动重试、错误反馈、加载状态，再尝试重新查询 B | 核实首次请求参数和正常对照。旧结果仍在且未观察到新提示、持续加载、重复请求参数改变、无法重试或重试结果异常均列为待复核 |

用 `--from-run` 重新建图可从正常页的表单、录制结果和源码里的表单配置补充查询入口。旧的 `--from-graph` 快照不会自动补齐。列表没有行 ID 也可以做查询测试。能确定 Element 表格列位置时，只在对应列核对结果，避免其他列的同名文本干扰。允许暂缓 POST 响应的范围限于工具生成的列表查询场景。

`results.json` 的 `searchTiming` 单独统计正常对照（ordered）、实际乱序（reordered）、查询恢复（recovery）和失败重试（failureRetry），排除证据不足的场景。按钮禁用、加载遮罩或暂未观察到第二次请求时，工具先放行 A，再等待排队的 B 或重新查询。此时 `trace.searchGuard` 记录原因，通过只说明查询能恢复。

失败重试使用独立的浏览器上下文。在查询 B 失败的检查点前额外观察 5.5 至 12 秒页面时间，要求最后 2 秒没有新的同接口错误响应。快速模式使用虚拟时钟。`trace.failureWindow` 记录请求次数、每次请求的参数匹配结果、等待时间和加载状态。首次请求不匹配、未等到安静期或对照失败时，记为证据不足。若重试按钮持续不可用，记录阻挡原因，跳过本次点击并列为待复核。

提示包括新出现的错误文本、可见提醒和常见组件的短暂消息。自定义提示、背景轮询、加载动画及较长的重试间隔可能影响判断。持续加载只描述观察期结束时的画面。核对请求和逐步截图后再判定是否存在独立缺陷。

## 编辑表单上的规则

新增和编辑共用提交函数时，工具可以识别根据表单 ID 选择的 PUT 或 PATCH 分支，要求提交同一份表单且资源路径匹配。

下面三类规则都从编辑功能出发，前提不满足时在 skipped.json 和 contract-gaps.json 里写明缺哪一项。录制的列表数据可能缺少编辑所需的详情字段。

| 清单项 | 场景 | 判定 |
|---|---|---|
| R07 失败恢复 | 保存返回 500，再点一次保存并返回成功 | 失败后表单仍在、没有成功提示。成功只在源码给出依据时判定，依据是唯一的成功提示，或提交函数把弹窗的显示变量设为 false |
| R03 重复提交 | 保存请求不返回。对照组只等待，实验组再点一次保存 | 第二步不应发出第二个写请求。按钮被禁用或消失算通过 |
| R02 加载异常后误写 | 详情读取返回 200、500 或持续等待，然后尝试保存 | 正常时应只修改一次。失败或等待时不应新增或修改，有唯一新增成功提示时还会检查提示。新增和编辑共用同一写接口时跳过 |

R02 和 R03 首次提交时会在唯一可见的编辑弹窗里补填必填项。R02 修改定位到的首个可编辑文本框，R03 保留原值。支持 Element 和 Ant Design 表单项内的普通文本、文本域和可编辑正文，以及通过 aria-controls 关联选项的 Element 下拉框。首个可用选项仅用于触发表单提交。格式校验、联动字段和自定义组件仍可能阻止提交。

详情异常时未打开弹窗或保存按钮禁用可作为阻止写入的证据。定位有歧义、动作失败，或点击后无写请求且出现表单校验错误时，记为证据不足。在 results.json 的步骤 edit 字段查看补填的控件类别、提交动作和校验阻断记录。reviewGroups 按项目、功能路径、对照路径和失败断言分组，保留各次请求和截图。组数不能直接当作独立缺陷数。

- 文本输入框按 placeholder 或所在表单项的固定 label 定位，取在该弹窗内只对应一个输入框的那个，范围限定在 `role="dialog"` 的元素内。定位不了的输入框记在 bindings.json 的 unaddressedInputs。
- 用 `--from-run` 时还会读广度运行保存的页面状态。入口按钮点开后的那个状态里有 `role="dialog"` 的元素时，从中读出输入框、取消和提交按钮，补上源码里看不到的表单（子组件、函数调用打开的弹窗、配置生成的表单），bindings.json 标 `observed`。两个入口点开后是同一组输入框时，补一条来源为 observed 的 shares 关系。
- 页面没有把列表存进自己的变量时，从广度运行录制的返回里找：唯一一个含记录数组、且第一条记录的值出现在正常页面上的返回，functions.json 的 collections 标 `via: observed`。
- 编辑没有自己的写接口、与新增共用一个提交按钮时，使用该按钮发出的唯一写请求，bindings.json 标 `sharedSave`。
- 对照未通过时，对照及其对应的异常变体均记为证据不足。
- 模拟的成功返回沿用录制到的列表返回的外层字段（`code`、`msg` 等）。项目用别的字段判断成功时，成功类断言需要人工核对。

## 如何划分功能

1. 用权限标识、入口文字、事件处理逻辑和 API 识别功能。相同权限的操作入口可以合并。无权限标识时，依据入口语义和请求方法推断。权限别名、多个资源共用入口、动态配置和非 REST 接口可能引入偏差。
2. 从入口关联弹窗、内部按钮、条件和消息。保留各入口的权限、条件、源码行、方法和已运行路径。图中的 reads 主要是入口条件读取的字段，writes 取自静态分析。fields 列出关联组件中的 v-model，可能包括同文件的其他功能。
3. 将处理函数对变量的直接赋值与其他入口的简单等式、不等式和禁用条件关联。例如审核函数写入 `row.stage = READY`，发货按钮的禁用条件是 `row.stage !== READY`，两者之间产生 enables 边。推断发布和撤回等后端行为时，保留对应状态常量、处理函数和推断依据。图中的 `assignment` 表示源码赋值，`inferred-lifecycle` 表示基于接口和状态常量的假设。复杂表达式保留原文。
4. 在图上规划共享表单、可用性变化、失败重试、循环和列表详情一致性等场景。禁用边只检查后续入口。可用性检查和实际执行功能分别计数。

## 规划策略

规则会利用源码推断的输入字段和同一对象上的反向操作，自动补充两种多步场景。

- `edit-recovery` 打开一条有原值的记录，改成 A 后模拟保存失败，核对草稿，改成 B 重试，再打开同一条记录。只用实际成功提交的字段更新 Mock。未确认预填值、第一次请求中的 A 或更正后的 B 时，不对覆盖行为下结论。在 `results.json` 对照 `editRecovery.writes` 和 `readBack`。B 提交后额外写请求缺少目标字段时，记录 `missing`，模拟服务端返回 400，不修改原记录。这里的 400 是测试条件，不能据此推断真实服务端的处理。
- 两个页内操作互相启用且会改变同一字段时，先执行其中一个，再让反向请求保持未完成。对照路径只等待，实验路径再次点击。两条路径均检查有没有额外请求和提前出现的成功提示。开启 `--risk-first` 时保留成对预算。判断依据是浏览器发送的请求，无法确认后端是否重复执行。

用 `--from-graph` 复用已有执行目录时，`llm` 和 `hybrid` 会从该目录的 `functional/results.json` 中提取有判定的同页功能序列和各功能未获得判定的 UX 检查。规划输入存为 `functional/exploration.json`。摘要只含功能、结果类型和检查名称，不附带历史输入值、请求体或提示原文。混合策略还列出本轮规则计划，帮助模型避免重复。没有历史结果时仍可建图规划。

- `--strategy rules` 默认使用规则。默认不限数量，使用 `--limit N` 限制每页执行数。缺少响应、动作或 UI 断言的假设记录在 skipped.json。仅提供普通项目配置可能只得到假设。
- `--strategy llm` 将功能图交给模型，随后把尚未展开的假设及相关局部状态图交给模型补充动作和断言。`--strategy hybrid` 先采用模型提出的假设，再加入规则假设。两者可指定 `--llm-cmd`，约定与原流程相同，命令接收标准输入并按提示写 JSON。该命令必须是可信的本地命令。
- 没有指定命令时，流程输出提示文件路径并以 3 退出。完成提示中指定的 answer.json 后重跑同一命令。输入相同会复用回复。只有第二阶段会提供选中的底层状态信息。交接产物在输出目录的 handoff 下，可能包含项目数据。
- `--plans file.json` 直接使用自定义假设列表。下面的功能 ID 来自 functions.json。支持 success、failure、pending、cancel、open、visible、hidden 和 refresh，实际可执行性由模型与绑定决定。

```json
[
  {
    "id": "publish-cycle",
    "hypothesis": "撤回失败后可以重试，并恢复发布入口",
    "steps": [
      {"function": "/system/notice#publish", "outcome": "success"},
      {"function": "/system/notice#revoke", "outcome": "failure"},
      {"function": "/system/notice#revoke", "outcome": "success"},
      {"function": "/system/notice#publish", "outcome": "visible"}
    ]
  }
]
```

### 指定异常发生的环节

当已有契约能展开普通路径，但假设依赖另一种失败时机时，可以在假设顶层设置 `"ground": true`。`llm` 和 `hybrid` 会把该假设交给第二阶段逐步展开。仅用 `rules` 时这类假设进入跳过清单。比如编辑页在打开时加载失败，后续提交不应创建对象。单写 `update:failure` 通常只会模拟保存失败。

第二阶段应先确认加载请求确实返回 500，再在同一弹窗填表提交。对禁止发生的新增请求也提供模拟响应，并检查 `{"request":"POST /api/v1/notices","count":0}` 和 `{"message":"新增成功","present":false}`。消息检查包含本步内已消失的提示。未匹配的请求会被拦截并标为证据不足，不能据此认定操作安全。

### 比较响应先后顺序

对共享输入框并能定位唯一编辑表单读取的页面，规则会生成正常返回和迟到返回两条路径。如果弹窗先打开，先取消编辑再进入新增。如果弹窗要等读取成功才打开，可以在编辑请求等待时直接进入新增。两条路径都在输入后和下一步观察时验证原值。自动规则在这里检查输入，提交目的和请求次数需要有相应的提交动作和断言。

模型也可以在某一步给 GET 响应设置 `{"endpoint":"GET /orders/{}/form","hold":"edit","payload":"row"}`，先断言 `{"request":"GET /orders/{}/form","status":"held"}`。之后的步骤通过 `{"release":"edit"}` 放行。名称必须配对，不能同时使用延迟、响应序列或写操作。请求记录中的 step 和 deliveredAtStep 从 0 开始，分别指发起和放行的步骤。若读取未发生、放行失败或结束时仍有挂起的 hold，该场景证据不足。

针对重复提交，可以在两个步骤各自配置同一写请求的 `pending:true`。第一步点击后检查请求次数为 1，第二步重复点击后检查本步次数为 0。再用一次只等待的对照检查自动重试。Mock 能观察前端发出了几次请求，后端幂等性需另行验证。

## 仅补全规则缺口并复现异常

在相同版本的广度结果上，可一次运行全部可展开的规则场景和一次额外复现。

```bash
python3 main.py functions --config examples/vue3-element-admin.json \
  --from-run ../testset/_out/srv-vt-v3ea --out out/grounded \
  --risk-first --limit 0 --ground-missing --ground-batch-size 8 --stage run --replay 1 --jobs 4
```

- `--ground-missing` 保留规则假设，仅将编译失败的部分按路由组合分批交接。默认每批最多 8 条。`functional/ground-batches.json` 列出交接文件，`grounding.json` 记录编译来源和初始失败原因。可以传入可信的 `--llm-cmd` 自动处理，也可以按提示填写 handoff 目录中的回复并续跑。无法确定的假设应省略，整批都缺证据时回答 `{}`。
- 回复未通过编译校验时，交接一次修正请求，包含原回复和具体错误。运行时遇到选择器失效或未匹配的请求仍会保留证据不足的判定。模型调用发生在浏览器软预算之前。
- `--replay N` 仅用于执行阶段，默认 0。额外复跑首次异常和相关正常对照，独立写入 `functional/replay/轮次/`。复现用时和数量均单列，不受首次探索的时间预算限制。每轮使用新上下文，沿用原动作和模拟方式。应用和录制值仍可能变化。
- `reproduction.json` 按场景给出 matched（同一断言再次失败）、different（出现其他异常）、pass 或 inconclusive。组内至少一条路径在全部额外轮次命中相同断言才计入 stableGroups。线索数不能直接当作独立缺陷数。

独立运行 `functions --risk-first --stage run` 时，默认优先准备尚未就绪的页面，设置时间预算时保留原调度。仅用 Cookie 和本地存储初始化登录的同源配置可以直接恢复。交互登录在离开登录路由且网络和页面已稳定时允许提前结束等待。录制时获取的公开外链图片按路由和完整 URL 在内存中复用，记录在 `render/performance.json` 的 `replayedImages`。录制中实际失败的外部 GET 在同一路由按完整 URL 回放为失败，未匹配的功能请求仍会阻断判定。`--full-artifacts` 可关闭这些简化。额外复现可以复用本次运行中同一源码版本的登录状态和符合稳定性条件的基线，操作与断言仍在新浏览器上下文中执行。
- 合并同一项目不同实验的输出可运行 `python3 scripts/function_replay.py out/run1 out/run2 --out out/issues.json`。指纹包含项目、路由、功能和结果序列、对照路径、失败步骤与断言，忽略场景 ID、说明文字和实测瞬时值。缺少 issueId 的旧结果若含 reviewGroups，增加 `--legacy-project 配置中的项目名`。依赖功能 ID 和断言表达式一致，外部工具的自由文本报告仍需人工对齐。

## 让模型补全执行步骤

第一阶段只给模型功能图和场景预算。第二阶段只处理尚未编译或显式标为 `ground` 的假设，按页面分别交接，并提供以下证据。

- 本页相关功能及主要、次要接口，局部按钮、状态边和未能直接编译的原因。
- 表单模板、校验规则、事件处理函数、同文件的辅助函数，以及能定位的接口定义、类型和列表加载逻辑。每段带文件和起始行。每次最多 42000 个源码字符，`source.truncated` 记录裁剪情况。提取依赖 Vue 和常用模块写法，动态组件或复杂别名可能缺失。
- 可用的执行数据和建议起始状态。对于只能在特定对象上进行的操作，可以在第一步用 `rowWhere` 从已录制的列表选择对象。

按模型生成场景并执行的示例在下面。留空 `--llm-cmd` 将使用文件交接，每个阶段按提示生成相应的 answer.json 之后重跑。使用可信的模型命令可以自动消费这些提示。模型会接触所选页面和 API 的源码片段，请留意项目的数据使用范围。

```bash
python3 main.py functions --config examples/vue3-element-admin.json \
  --route /system/notice --route /system/role --strategy llm --limit 6 \
  --stage run --jobs 4 --out ../testset/_out/llm-demo
```

如果要单独评估第二阶段，可以固定原先的图和假设，只让模型展开原本无法编译的部分。下面的 50 是每页预算，覆盖原实验公告页 31 条、角色页 15 条。图快照仍需匹配当前源码。首次使用时可先通过 `--stage plan --strategy rules` 产生对应的快照和假设。

```bash
python3 main.py functions --config examples/vue3-element-admin.json \
  --route /system/notice --route /system/role \
  --from-graph ../testset/_out/depth-source-fresh \
  --plans ../testset/_out/depth-source-fresh/functional/hypotheses.json \
  --strategy llm --limit 50 --jobs 5 --stage run --out ../testset/_out/fixed-demo
```

### 根据浏览器实际发送的值回放

请求检查可以加 `bodyFields` 或 `queryFields`。它们按指定字段和类型匹配实际请求，查询参数值按字符串比较。count 只计符合筛选条件的请求。若还需要排除其他写入，应额外检查总次数或禁止的请求。回放器不会把完整请求体和查询参数写入请求轨迹。

```json
{
  "actions": ["entry", {"fill": ["input[name=name]", "样本731"]}, "submit"],
  "respond": [{"endpoint": "POST /items", "required": true, "payload": "empty",
               "copyFields": ["name"], "insertId": "900731"}],
  "checks": [{"request": "POST /items", "bodyFields": {"name": "样本731"}},
             {"request": "GET /items"}, {"selector": "tr:has-text('样本731')", "visible": true}]
}
```

- 对单对象列表，成功写入时 `copyFields` 从请求体选取属性更新记录，配合 `insertId` 时将隔离列表切换到新对象。读取详情可用 `payload:"row"`。仅模拟当前一条记录，无法验证分页、排序和真实服务端搜索。查询需独立断言实际过滤参数。
- 对权限集合等 JSON 数据，在成功写请求的响应中配置 `saveAs:"selection"`，后续读取使用 `payload:"saved", readFrom:"selection"`。保存的数据只存在于当前场景。没有可读记录时标为证据不足。
- 模型只负责提出待验证的动作和检查。Mock 所假设的业务变更、模型设计的预期及源码中的推断条件均需结合请求和界面证据复核。

## 执行数据如何生成

建图和规划完成后，程序将可推断的动作、响应形状、初始状态及 UI 检查写入 `inferred-fixtures.json`。目前支持的场景包括共享表单取消后重新打开、发布与撤回的状态转换。对于共享表单，程序写入临时值，取消后检查另一个入口打开时该值是否残留。对于状态转换，程序可使用源码里的成功提示和目标按钮可见性做检查。

运行时，列表路径来自静态数据流，响应外层字段从首屏录制中识别。按入口条件选择一条记录并隔离回放。例如编辑入口要求 `row.code !== ROLE_ROOT` 时，程序解析导入常量并跳过不满足条件的记录。表单加载可用该记录回填，选项及绑定该行的关联 ID 列表可模拟为空列表。若列表无法唯一定位、没有记录或对象 ID，场景标记为证据不足。模拟后端效果只用于验证前端在该假设下的反应。无法推断的动作和断言保留在 `skipped.json`。

### 复现旧实验

保留 `--model` 供旧实验回放使用。只有在功能图和假设生成后才会读取这个文件，来源图中的接口、依赖与效果均由代码分析产生。

[公告样例](examples/notice.functions.json) 按路由配置。可用功能图中的 op 名作为 operations 的键。配置是测试方的假设，需独立核对产品约定。

- list 指列表请求，items 指列表在响应中的字段路径，total 可选。执行时从录制数据复制一条记录，id 字段标识当前对象。initial 设置第一个功能的初始条件。每个候选独立复制，不会相互污染。
- responses 为成功、失败和挂起准备返回。operations 中的 effects 为成功后要写回的字段，remove 表示删除该记录。示例新增操作以带新 ID 的记录替换单行夹具。详情的 recordKey 把当前对象填进响应，recordField 将指定字段与实际 DOM 文字比较，可用 labels 转换枚举标签。此处模拟单对象生命周期，未实现完整数据库、任意请求体校验或跨会话并发。
- input、beforeCancel、submitInput 补充操作，successChecks、failureChecks 等为 UI 断言。afterRefresh 同时要求实际发生列表请求。steps 可按 outcome 直接指定 actions、respond、checks。动作支持当前功能的 entry、submit、cancel、按钮 ID、click、fill、hover 和 wait。检查支持请求次数与状态、短暂消息、选择器可见性、输入框值及记录字段。
- respond 按步骤生效，支持 status、body、pending、abort、delay 和按调用次数返回的 sequence。required 表示必须命中。路径按方法和完整末尾路径段匹配，允许开发代理前缀。单对象模式下占位符绑定当前对象 ID。异步回调按实际发出请求的步骤归属，慢页面可追加 wait。
- 一条操作失败、关键 Mock 未命中、未匹配请求或检查点缺失会得到 inconclusive。断言不满足标为 candidate，需要结合证据复核。pass 只代表指定断言成立。命令成功返回代表运行和报告生成完成，自动化门禁可读取 results.json 的 counts 和 skipped。

## 产物

输出目录下的 `functional/` 包含：

| 文件 | 内容 |
|---|---|
| GRAPH.md、functions.json | 功能、依赖边、推断依据和未归类的按钮 |
| bindings.json | 入口、共享状态、详细选择器和局部路径 |
| inferred-fixtures.json | 从源码推断的执行数据，可能不完整 |
| hypotheses.json | 尚未展开成具体动作的功能序列 |
| grounding.json | 各假设由本地编译器或模型展开，以及初次编译未成功的原因 |
| candidates.json、skipped.json | 执行计划和无法展开的原因 |
| step-graph.json | 完整场景中按路由和 DOM 结构、文字指纹合并的步骤画面，保留相邻步骤转换、同画面自环、断言结果和对应截图。step 从 1 开始 |
| render/ | Playwright 逐步截图、最终状态、请求和消息记录 |
| FUNCTIONS.md、results.json | 每条假设的判断、功能与结果组合、已测试关系 |

功能覆盖只计完整执行且有成功步骤断言的功能，单纯观察入口或自动刷新不计。关系覆盖统计有匹配相邻步骤且前置断言成立的关系，可能包含反例。分母是此次提取的功能和候选关系，无法衡量源码中缺失的需求。

## 渲染计时

给 `functions --stage run` 或 `run --depth-mode functions` 加上 `--profile-render`。深度测试的计时保存在 `functional/render/timing.json`，广度测试的计时在各个 `5-render/<批次>/timing.json`。使用新输出目录可以避开已完成步骤的缓存。

- 时间单位是宿主机实际经过的毫秒。浏览器虚拟时间快进不会放大计时。`wallMs` 是本次渲染器运行至生成计时报告的用时，含启动和登录等准备工作 `startupMs`。完整流程的步骤耗时另见 `state.json`。
- `opens` 逐次记录路由、截图编号、任务类型、排队时间、执行耗时、超时标记、操作数和请求统计。一次打开可执行多个场景。`slotMs` 是这些任务占用并发名额的累计时间，等于互斥阶段 `phases` 之和。按阶段耗时除以 `slotMs` 计算工作量占比。
- `initialReady` 含初始稳定性检查，`networkBarrier` 单列显式网络等待，`click` 含定位和等待元素可操作。`stepImage` 和 `finalImage` 分别记录步骤和终态截图。`api` 包含模拟请求和人为延迟，未完成的请求没有结束用时。多个请求、排队和各路由的合并耗时 `merges` 都可能与其他工作重叠，不要再累加到总耗时里。

首屏就绪保留 700 毫秒虚拟静默窗口。网络等待在宿主机轮询。快速深度场景确认首屏已挂载且没有未完成请求后，默认最多推进 200 毫秒。项目配置 `"bootClockStep": 300` 可试验更大步长。该值只作用于无挂起请求的初始就绪阶段，测试时应对比中间状态和结果。

## 离线核对覆盖变化

在同一源码版本、标记、候选集和路由下比较两次主流程输出。可多次传入 `--functions`，加载相同路由上的多步骤实验结果。

```bash
python3 scripts/compare_states.py --before ../testset/_out/depth-legacy --after ../testset/_out/depth-fast \
  --route /system/notice --route /system/role --functions ../testset/_out/depth-llm \
  --out ../testset/_out/state-comparison.json
```

- states 按路由和渲染批次分别统计，去掉 baseline。distinctDOM 按路由和结构、文字指纹跨批次去重，排除基线指纹。missingDOM 和 addedDOM 对照所有指纹集合，包括基线。动态提示和渲染时机都可能改变指纹。units 按路由和内容标记去重。
- 同时检查 missingCases、addedCases、missingUnits 和分批统计，避免总数掩盖遗漏。缺少整批报告时会在对应批次看到 null。用同一套输入选择路由，旧版和加速版都要检查动作错误。
- finalStates 沿用渲染器的终态合并规则。stepDOM 统计完整场景所有检查点的页面指纹，intermediateOnlyDOM 统计从未出现在末步的指纹。旧记录缺少指纹时返回 null。mixedVerdicts 列出终态相同而断言结论不同的场景。输入框内容和网络行为应查 results.json，各层状态数不可相加。

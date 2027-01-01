# 代码架构精读

这份文档只讲仓库里实际运行的那条主线：

```text
main.py → tools/*.js → 冻结状态 → 程序检查/规则走查 → SUMMARY.md
```

仓库里还有一套较早的 S0–S9 流程，入口是 `SKILL.md` 和 `scripts/*.py`。它和 `main.py` 不是同一个状态机。新版主线只复用了旧体系里的审查包、结果校验、20 条 UX 规则和冻结页面的实现。论文、汇报和代码阅读都应当以 `PIPELINE.md`、`main.py` 和 `tools/` 为准，不能把旧 S0–S9 当成当前运行路径。

## 一、先看全貌

整个系统可以分成四层。

| 层 | 主要文件 | 解决的问题 |
|---|---|---|
| 编排层 | `main.py` | 按固定顺序运行工具、保存进度、处理失败和 LLM 文件交接 |
| 静态分析层 | `content-inventory.js`、`points.js`、`component-graph.js`、`flow-links.js`、`script-ast.js`、`language-service.js` | 从 Vue/TS/JS 源码里找出内容块、数据依赖、接口字段和点击可能产生的结果 |
| 运行与状态层 | `explore.js`、`freeze.js`、`page-checks.js`、`block-graph.js` | 把候选放到真实前端里回放，比较并合并页面状态，冻结 HTML 和截图 |
| 判定与报告层 | `relations.js`、`targets.js`、`states-to-review.js`、`review_method.py`、`review_queue.py` | 做程序检查、补查隐藏内容、生成审查包、校验 LLM 结果、汇总覆盖率 |

它不是“LLM 打开浏览器随便点”。主线把工作拆成两种：固定程序负责可重复的扫描、回放、比较、冻结和检查；LLM 只负责两类窄问题，一是补出固定规则和代码分析没有造出来的页面状态，二是在已经知道成因的冻结状态上按统一规则判断体验问题。

实际数据流如下：

```text
运行中的 Vue 前端 + 源码 + 项目配置
              │
      0 record / explore.js
              ▼
每个页面正常接口响应（回放底稿）
              │
      1 inventory / content-inventory.js + points.js
              ▼
内容块清单 + data-u/data-uxb 源码标记 + 模板变化点
              │
      2 links / component-graph.js + flow-links.js + click-probe.js
              ▼
组件图 + 接口字段到模板的数据流 + 一次点击探针结果
              │
      3 checklist / data-shapes.js
              ▼
字段级异常变化清单
              │
      5a render-checklist / explore.js + block-graph.js
              ▼
接口异常、字段异常、逐层点击得到的冻结状态与报告
              │
      4 propose / targets.js + 外部 LLM
              ▼
仍隐藏内容块的上下文、prompt.md、candidates.json
              │
      5b render-proposals / explore.js
              ▼
补充冻结状态和目标是否真正到达的验证
              │
      6 checks / page-checks.js + relations.js
              ▼
单页问题清单 + 状态关系问题清单
              │
      7 review / states-to-review.js + review_method.py + review_queue.py + 外部 LLM
              ▼
带成因的 transition packets + 校验过的 ai-findings.json
              │
           summary
              ▼
SUMMARY.md / summary.json
```

步骤编号和实际运行顺序故意不同：图中的 5 是“在真实页面执行”，要跑两次，所以代码里分为 `render-checklist`（5a）和 `render-proposals`（5b）。4 的输入是 5a 跑完后仍然没出现的内容块，因此运行时必须是 `checklist → render-checklist → propose → render-proposals`。

## 二、`main.py`：主线和状态机

`main.py` 是纯 Python 标准库，本身不读 Vue AST，也不直接启动浏览器。它负责配置校验、子进程调用、产物路径、断点续跑和 LLM 交接。

### 1. 配置与预检

项目配置至少有 `root`、`base`、`pages`：

- `root` 是被测前端根目录，必须存在 `src/`；
- `base` 是浏览器访问页面的地址前缀；
- `pages` 是 `路由 → 页面源码文件` 的映射，每个文件必须存在。

`main.py` 会另写一份 `config.explore.json`，把 `pages` 从字典改成数组，因为 `explore.js` 只需要顺序遍历路由。`root`、`name` 等字段也会从这里剥离，避免浏览器工具误用编排配置。

启动前会做三项预检：

1. `node` 是否在 PATH 中；
2. `playwright-core`、`@vue/compiler-sfc`、`@babel/parser`、`@babel/traverse` 能否被 Node 解析；
3. 前端 URL 是否可访问。

Node 依赖不要求安装在仓库里。`--node-modules` 或配置里的 `nodeModules` 会被转换成 `NODE_PATH`，传给后续所有 Node 子进程。

### 2. 子进程、日志和断点续跑

`Pipeline.node()` 统一执行 `node tools/<tool>.js ...`，把完整 stdout/stderr 追加到 `logs/<step>.log`，终端只打印最后几行摘要。工具非零退出时抛 `Stop`，错误消息会告诉用户查看哪个日志。

`state.json` 记录已经完成的步骤、结果摘要、耗时和完成时间。重跑某一步时，代码会删除该步骤和它之后所有步骤的完成记录，因为前面的输入一变，后面的旧结果就不能继续相信。某步因为 LLM 尚未产出结果而停止时，这次不记为完成，下次继续时还会回到同一个步骤。

`--from` 会从指定步骤开始并清除后续完成状态；`--force` 即使步骤已经完成也重跑；`--to` 只跑到指定步骤。

### 3. 每一步实际做什么

`record`：不带源码标记调用 `explore.js`。每个页面正常打开并录制 `xhr/fetch` 响应，作为后续回放底稿。它同时检查页面是否被重定向到别处、是否稳定、是否一个 API 都没录到。重定向通常意味着登录没有保持住；零响应通常意味着接口识别规则或登录配置有问题。

`inventory`：先检查源码是否已经带有 `data-u`/`data-uxb`。如果新输出目录里没有对应 inventory，却看到源码已标记，会要求先 `restore`。否则运行 `content-inventory.js --apply`，再运行 `points.js`。完成后默认等 8 秒，让开发服务器重载改过的 `.vue` 文件。

`links`：依次运行三个工具：

- `component-graph.js`：页面由哪些源码文件组成，每个组件有哪些模板变化点，变化点能按字段名对应到哪些录制响应；
- `flow-links.js`：从 API 调用开始追踪返回数据怎样进入脚本变量、组件属性、模板条件和循环，并尽量用录制响应核实字段路径；
- `click-probe.js`：把录制响应中仍需核验的列表首行文字字段和大整数改成唯一记号，在真实页面上点击带文字标签的按钮，看哪些记号在点击后出现。默认信任 `flow-links.js` 已经沿代码核实过的字段，只探针其余字段，并且最多点 15 个按钮、待核验字段全部出现后提前停止；`main.py --verify-links` 会把所有字段都改成记号、尽量点完，用来检验静态分析本身。它是动态核验，不依赖代码推断。

`checklist`：`data-shapes.js` 对录制响应生成字段级变化：`null`、超长无空格字符串、超大数字、60 行列表。每项只改一个字段。被所有页面共享的接口只在第一个页面变化；被点击探针标过、但在页面初始状态和任何一次单击后都没出现过的文字字段，不再生成“超长”项，因为它大概率不参与当前页面展示。`null` 仍保留，因为字段可能参与条件判断。

`render-checklist`：这是第一个大规模渲染阶段。

1. `explore.js --no-candidates` 运行接口级固定清单：每个录制接口的 `pending`、HTTP 500、HTTP 403 和空列表。每个数组路径生成一个空列表状态；清空数组时会同步把同级 `total/count/size/records` 等计数字段改成 0，避免造出“数组为空但总数为 100”这种不真实状态。
2. `explore.js` 运行字段级清单。
3. `block-graph.js` 生成第 1 层点击候选，`explore.js` 执行后回读报告；下一层只点击上一层刚刚带出来的内容块内部的按钮。默认最多 4 层、每层每页最多 25 条路径。

如果所有正常页面都看不到任何标记内容块，步骤立即失败。这通常是开发服务器仍在使用没有 `data-u` 的旧源码，防止后续得到虚假的覆盖率。

`propose`：`targets.js` 计算每个页面“尚未显示的内容块”，为每个目标附上模板代码、相关脚本、变量来源、已经确认或失败的点击路径。然后写 `4-propose/prompt.md`。没有提供 `--llm-cmd` 时，`main.py` 以退出码 3 停下，要求外部能读写文件的 Agent 读取 prompt，产出 `candidates.json` 和 `skipped.json`，之后重新执行同一命令。`--skip-llm` 会写空候选并继续程序部分。

`render-proposals`：把 LLM 给出的候选交给同一个 `explore.js` 执行，并统计每个候选是否真的让 `target` 指定的内容块可见。无法执行的候选进入报告的 `invalid`，例如接口没录到、字段父对象不存在。新增了录制响应里没有的字段时，记录 `addedFields`，提醒这不是后端已证实可达的字段。

`checks`：对各渲染目录运行 `relations.js`，并汇总每个状态在活页面上已经测得的单页问题。`page-checks.js` 在渲染时已经跑过，这里不是重新打开 HTML，而是收集结果、去重并分开统计 `request-error-uncaught`。

`review`：从各渲染组和页面之间轮流选择状态，默认 12 个，`--review-limit 0` 表示全部。相同成因只优先取一次，例如每个页面都会请求的“当前用户”接口失败，不应该把同一个原因反复送给 LLM。随后 `states-to-review.js` 把冻结状态整理成旧审查脚本认识的目录结构，`review_method.py` 生成 transition packets。LLM 逐包读图、按 20 条规则判断，并通过 `review_queue.py submit` 提交；`main.py` 等待 ledger 中没有 `pending` 后结束该步。

`summary`：分别计算接口级、字段级、点击级、LLM 候选后的累计内容块覆盖率，汇总每组不同状态数、三类发现数和始终没有显示的内容块。仅出现在注册表、没有被页面代码实际作为组件标签创建的组件内容块，会单独放入 “Counted apart”，不混进页面总数。

### 4. LLM 交接的边界

`main.py` 不内置模型 SDK。`--llm-cmd` 只是把 prompt 文件作为 stdin 交给一条 shell 命令，并检查它有没有写出合格文件。默认不传这个参数时，用户或 Agent 自己完成文件交接。

两次 LLM 任务故意设计得很窄：

- `propose` 只能读取 `targets.json`、`seeds.json` 和格式说明，不能扫描整个项目；它只回答“怎样让这个隐藏内容块出现”；
- `review` 只读取冻结截图、冻结 HTML、packet、成因和 20 条规则，不能启动应用或修改产品代码；它只回答“这个已知成因下，用户看到的状态有哪些体验问题”。

固定程序始终掌握候选执行、目标是否到达、页面是否相同以及审查结果格式是否合法。LLM 的建议不能仅凭文字宣布成功。

### 5. 源码恢复

`main.py restore` 用字节级正则删除 ` data-u="..."` 和 ` data-uxb="..."`。它不读取再重写整个文件，因此不会改变原编码、换行风格和其他字节。所有标记都插在原开始标签同一行内，所以源码行号在注入前后保持一致。

## 三、源码侧：系统如何知道“应该检查什么”

### 1. `content-inventory.js`：内容义务清单和 DOM 标记

这个工具遍历 `root/src` 下的 `.vue` 文件，用 `@vue/compiler-sfc` 解析模板 AST。它寻找四类“存在才显示”的内容：

- `branch`：`v-if`、`v-else-if`、`v-else`、`v-show`；
- `overlay`：Dialog、Drawer、Modal、Popconfirm、Popover、Tooltip 等浮层；
- `tab`：TabPane；
- `message`：脚本中写死的 `ElMessage`、`ElNotification`、`ElMessageBox`、`$confirm` 等提示。

每个内容块分配稳定编号 `u1`、`u2`，记录文件、起止行、标签、条件、静态文字、父内容块、是否位于 `v-for` 或 scoped slot 中，以及观测方式。

为了在真实 DOM 里认出内容块，它会在起始标签注入 `data-u="u17"`。有些标签没有自己的稳定 DOM，例如 `template`、`slot`、`teleport`，标记就下推到子元素；组件库弹窗可能被移动到别处或有多个根节点，标记也会写到直接子元素。一个元素同时属于多个条件时，一个 `data-u` 可以包含多个编号，以空格分隔。

带 `@click` 的元素另外写 `data-uxb="bN"`。按钮文字可能为空、重复，或在 Element 组件中被渲染成“编 辑”，标记提供了不依赖文字的唯一目标。之后 `block-graph.js` 优先点 `[data-uxb~="bN"]`，文字选择器只作为备用。

浮层和脚本提示有时拿不到可靠 DOM 标记：Popconfirm 会把节点移走，toast 生命周期也很短。因此 `staticText()` 和 `titlePattern()` 会提取固定文字片段；`scanMessages()` 会在 `.vue` 的 script、script setup 以及 `src` 下 JS/TS 文件中扫描写死的消息调用。带 `${...}` 的模板被拆成若干静态片段，渲染后用文字正则匹配。只识别文字写死的消息，动态拼接出来的完整句子无法静态盘点。

输出包括：

- `units`：全部内容块；
- `buttons`：带点击标记的元素；
- `selections`：含 `type="selection"` 的表格列，用于知道页面是否存在可勾选表格；
- `tabs`：页签名字和 label。

它做的是启发式盘点，不是完整程序证明。“源码里找到的内容块”与“浏览器里确实可观测的 DOM”之间，通过 `data-u` 和文字匹配连接起来。

### 2. `points.js`：模板变化点

`content-inventory.js` 只找“整块内容出现或消失”的义务，`points.js` 的范围更宽。它把模板中依赖数据的写法分为：

- `presence`：`v-if`、`v-show`、动态组件 `:is`；
- `repeat`：`v-for`；
- `text`：插值、`v-text`、`v-html`；
- `state`：`disabled`、`loading`、`selected` 等状态属性；
- `look`：`:class`、`:style`；
- `input`：`v-model`；
- `data`：其他绑定属性；
- `event`：`v-on`，也记录点击函数和参数。

每个变化点记录它依赖的 `drivers`。例如 `v-for="row in rows"` 内的 `row.status` 会追回到 `rows`，这样模板里的行变量最终能连到接口字段。`v-else` 会继承前面分支条件的否定表达式；循环变量和 slot 变量会追到最近的列表绑定。

事件项还提取固定标签（按钮文字、title、aria-label 等）、处理函数名和每个参数的来源，后续点击图用这些信息把 `handleEdit(row)` 中的 `row` 对应回列表行。

### 3. `component-graph.js`：页面组件边界

它从页面文件出发，通过 `closure()` 找页面真正 import 并在代码中使用的文件。`closure` 的深度上限是 4，路由表文件不继续向下展开，避免从导航辅助函数追到整个应用的所有页面。

对每个 Vue 文件的变化点，`component-graph.js` 用 `kind + 字段路径` 分组。例如十个表格列都按 `row.status` 决定，会归入同一个 decision。每个组件记录它使用哪些子组件、有哪些 decision、哪些内容块来自该文件。接口归属则根据某个组件源码是否明确写出该 URL 尾段来估计；没有任何页面组件写出的接口通常属于应用外壳，例如菜单、当前用户和权限路由。

这里的 `decidedBy` 只看字段名，属于弱证据；真正可靠的是下一层 `flow-links.js` 沿数据流追出的 `flow`。两者不一致不会删掉任何一种，只用于排序、比较和记录可信度。

### 4. `flow-links.js`：接口字段怎样流到模板

完整链路分三段：

```text
接口响应 → 组件脚本变量 → 组件/模板使用的名字 → 模板条件、循环或文字
```

脚本段由 `@babel/parser` 和 `@babel/traverse` 分析，模板段复用 `points.js`。它支持的主要写法包括：

- 识别请求函数：函数体中调用带 URL 的请求 helper，例如 `request({ url })`、`http.get('/x')`；
- 识别返回落点：`const { data } = await api()`、`list.value = ...`、`this.list = ...`、`api().then(...)`、`.map/.filter`、`push/unshift`；
- 处理包装函数和参数化请求：`useTable({ request: UserAPI.getPage })` 中，端点由调用 `useTable` 的位置决定，不是只看文件内部；
- 处理 composable：`const { list } = usePage()` 会把 `usePage` 文件中同名返回变量已建立的链接继承过来；
- 处理计算属性：`computed` 读取已链接变量后，计算属性也标为派生链接；
- 处理父子组件：父模板 `<Child :rows="tableData">` 会把 `tableData` 的链接传到子组件 prop；
- 处理事件参数：`@click="edit(row)"` 后面 `edit` 把参数写入组件状态时，会生成带行字段的路径；
- 处理表格列配置：列定义中的 `prop: 'name'` 或 `row.status` 只有在录制数据真的包含对应字段时才成为链接。

每条链接用录制响应核对。代码中的路径可能是 `data.list`，实际响应可能是 `{ data: { records: [...] } }`；只有能在录制响应叶节点中找到的路径才标 `verified`。后台分页器或请求 wrapper 多包一层时，也允许 `data.` 前缀差异。

最终每个 decision 得到 `linkedBy`：

- `flow`：有从 API 调用沿变量追到模板的已核实路径；
- `name only`：只有字段名碰巧相同；
- `name only (likely coincidence: request parameter)`：这个变量是发给接口的请求参数，不是响应字段；
- `none`：尚未建立链接，表示“不知道”，不是“确定无关”。

### 5. `language-service.js` 和 `script-ast.js`

`language-service.js` 包住了 TypeScript language service 和 Vue 官方语言工具。它回答两个静态分析最容易出错的问题：一个名字到底声明在哪里，以及一个 import 到底指向哪个文件。

模块解析使用 TypeScript 的 `resolveModuleName`，因此支持 `tsconfig/jsconfig` 的路径别名、`extends`、index 文件和扩展名。它额外补了两条 Vue 2 常见规则：`.vue` 自己算模块，以及 `./Edit` 可以落到 `./Edit.vue` 或 `./Edit/index.vue`。没有 tsconfig 时，默认把 `@/`、`~/` 映射到 `src/`。

`createService().at(file, offset)` 返回四类结果：

- `function`：跳到项目里的函数、变量或属性声明；
- `library`：属于组件库或 `node_modules`；
- `several`：一个接口类型有多个实现，无法唯一确定；
- `none`：类型信息不足或值是 `any`。

`script-ast.js` 在单个函数内部用 Babel 的作用域分析确定局部调用、赋值、参数写入和条件区间；跨文件、import、re-export、对象成员、组合函数返回值、子组件暴露方法等再交给语言服务。语言服务没有类型时只保留两条保守回退：Options API 的 `this.load()` 指向同组件方法，模板 ref 调用的方法指向该 ref 所在的子组件。

`effects()` 沿处理函数一直跟踪它调用的项目函数，记录：

- 写入了哪些组件变量和成员路径；
- 哪些写入发生在什么条件下；
- 调用了哪些函数；
- 发出了哪些固定名称事件；
- 写入了哪些由参数传入的对象；
- 哪些调用无法看透，原因是什么。

条件分析会识别 `if`、三元、`&&/||`、提前 `return`、`await` 之后、`try/catch`、`.then/.catch`、确认框、表单校验和接口成功失败分支。它不是运行代码，而是回答“要走到显示内容块的那一行，前面有哪些必需条件”。

### 6. `click-probe.js`：用页面反证静态连接

这个工具先把未标记页面作为参照，再把录制响应做成一个“正常但可辨认”的版本：列表只看第一行，首行里的文字字段改成 `QZX...K` 这类唯一记号，大于 1000 的整数也改成唯一数字；顶层状态码和消息、静态资源、日期、URL、路径，以及静态分析已经信任的字段不标记。不同页面共享的接口和判断为应用外壳的接口也不标记，防止登录、菜单和导航被破坏。

为避免页面被记号弄坏，它先比较未标记页和标记页的可见内容块：如果标记后丢失超过 10%，就退回到不标记 `id/code/type/path` 等标识类字段；仍丢失超过 10% 就把页面标为 `healthy=false`，不从不健康页面得出“字段没显示”的结论。

随后对页面里有文字标签的点击点运行：初始页记录哪些标记字段已经显示；每次点击后记录新浮层、新内容块和新出现的字段。默认最多检查 15 个点击点，并在没有待核验字段时提前停止；`--verify-links` 对应的 `--verify-all` 模式则不信任静态链接，尽量全部检查。

这个工具和 `flow-links.js` 正好互补：静态分析说“代码上字段应该流到这里”，点击探针说“真实页面初始或单击后到底有没有出现这个记号”。对应不上的静态链接只表示可能漏追或误追，不直接删掉数据。

## 四、运行侧：状态怎样被造出来

### 1. `explore.js` 的记录和回放

每次启动浏览器都创建 1440×900 视口的新 context。配置有登录步骤时先执行登录，再把 cookies 和 localStorage 存成 `storageState`；之后每个候选仍创建独立 context 并恢复这个登录态。某个候选把 token 清掉或让接口 403，不会污染其他候选。

页面打开前会注入两类脚本：

- 隐藏 Vite/Webpack 开发错误覆盖层，避免它挡住点击或出现在截图里；
- 用 `MutationObserver` 记录所有曾出现的 Element/Ant toast 文本。toast 通常约 3 秒就消失，等网络和 settle 完成后再读 DOM 会漏掉它，因此必须从出现那一刻就记录。

录制模式监听页面响应，只把 `xhr/fetch` 且排除 JS、CSS、Vue、图片、Vite HMR 等资源的请求当作 API。接口键统一为 `METHOD + pathname`，忽略查询参数和域名差异。每个接口取第一次响应作为底稿，后续回放时不再访问真实后端。

`seeds.json` 写入文件时会把数组裁成最多两行，供候选生成和 LLM 阅读；在同一轮 `explore.js` 进程内真正用于回放的仍是完整录制响应。

回放模式用 `page.route` 拦截所有 API，默认返回底稿。若候选需要改变一个响应，支持：

- `pending`：不 fulfill，让请求一直挂着；
- `status`：返回 403、500 等状态和指定 body；
- `abort`：让网络请求失败；
- `body`：替换整个响应体；
- `set`：在底稿上按点路径改若干字段；
- `rowField`：改某个列表第一行的指定字段；
- `respond`：对录制时不存在的、点击后才发送的请求按规则直接作答，避免写到真实后端。

`respond` 先尝试 `exact` 匹配，再允许路径前缀匹配；`{}` 占位符表示任意一个路径段。候选对响应字段的修改只允许发生在父对象存在的位置。若新增了录制里没有的字段，`explore.js` 会保留并在结果中写 `addedFields`，因为代码读取这个字段不代表后端一定返回它。

### 2. 等待稳定、动作和断言

`explore.js` 不用 `networkidle` 作为唯一等待条件，因为开发服务器的 WebSocket、SSE、Vite ping 经常让网络永远不空闲。它自己统计普通请求的 pending 集合，等所有请求结束且最后活动后 700ms 静默，再至少等待 1.2 秒，并加上配置的 `settle`（默认 1.2 秒）。被候选故意设成 `pending` 的接口不计入 pending，否则页面会等到外层 30 秒循环结束。

候选动作支持 `click`、`fill`、`hover`、`upload`。点击会优先用 `data-uxb` 标记；没有标记时可以给备用选择器 `or`。文字点击失败时，会尝试把两个中文字符之间插入空格，例如“编辑”变成“编 辑”，以适配 Element 的按钮排版。

`expect` 是可选的到达断言，支持 `textContains`、`textMissing`、`selectorExists`、`selectorText`。所有给出的条件都成立才算通过。它不能替代 `targetReached`：LLM 候选的真正目标是 `data-u` 内容块是否可见，`expect` 是额外证据。

每次打开还有 150 秒硬超时。无限重定向或死循环导致 `evaluate`/截图永不返回时，状态记作 `UNRESPONSIVE`，不会被当作普通空页，也不会卡死整批任务。

### 3. 状态指纹和等价判定

状态不是只按截图去重。`fingerprintInPage()` 同时收集：

- 可见 DOM 结构树：忽略隐藏子树、透明元素、脚本、样式和 SVG 细节；过滤 hover/focus 临时类；相邻重复兄弟节点折叠；
- 页面全部可见文字；
- 可见 `[data-u]` 内容块编号；
- 可见浮层文字；
- 当前 DOM 中的 toast 和曾经出现过的 toast；
- 活页面上的单页检查结果。

正常状态会打开两次。两次的结构和全文应当一致；像素差异用来找时钟、轮播等动态区域。若两次像素差异超过 2%，最多重试三轮，避免机器忙时把没渲染完的页当成基线。最终动态区域矩形扩 4 像素后，后续像素比较忽略该区域。

两个状态等价按以下顺序判断：

1. 结构树必须相同；
2. 可见全文必须相同；
3. 前两项都相同时再比整页像素，差异像素占比不超过 0.0002 才视为相同。

结构或文字不同会立刻判定为不同状态，不必再跑最慢的像素比较。等价候选不重复保存 PNG/HTML，只把候选 ID 追加到已有状态的 `from` 数组；不同状态保存为 `cNN.png` 和 `cNN.html`。候选默认并行渲染 4 个，但归并严格按候选原顺序执行，所以结果与串行执行一致。

`compare()` 和报告还会记录差异原因：`structure`、`text`、`pixels`，以及相对基线的 DOM 行增删、像素比例、新增和丢失内容块。这让后续审查知道这个状态为什么算“变了”。

一个重要保护是：如果 inventory 中有可标记内容块，但所有正常页面都没有看到一个 `data-u`，`explore.js` 以退出码 4 结束。因为这种情况下“没看到算隐藏”全是假结论，通常原因是源码被 restore 了，或开发服务器没有重载。

### 4. 冻结页面

`freeze.js` 把当前活页面变成可离线打开的 HTML：

- 抓取外链和 `<style>` 中的 CSS，内联 `url(...)` 字体、背景图，去掉外部 `@import`；
- 把图片转成 data URL，并补上浏览器解析出的宽高；
- 把 input、textarea、select 的当前值写回 HTML 属性，保证下拉和输入状态保留；
- 去掉所有 `<script>`，移除脚本、preload、stylesheet link 等运行时依赖；
- 保留 doctype，避免无 doctype 触发怪异模式导致排版变化。

截图在冻结前从活页面截取，因此图标等冻结差异不影响截图。`snapshotIssues()` 检查冻结结果里是否还有 script、外部 URL、失效 SVG `use` 或缺少尺寸的图片。可选 `--verify-freeze` 会重新打开冻结 HTML 并与活页面截图算相似度，但主线默认不开启。

## 五、固定检查表怎样扩成页面状态

### 1. 接口级和字段级

接口级状态由 `explore.js` 自动生成，不依赖 LLM：每个录制接口都有 `pending`、HTTP 500、HTTP 403、每个数组路径的空列表。字段级状态由 `data-shapes.js` 从底稿生成，值是 `null`、超长字符串、超大数字、60 行数组。

字段级清单只生成一个候选只改一个值，这样状态成因是可追踪的。如果多个字段一起改，用户看到一个异常页面时无法判断哪个输入导致了它。

### 2. 点击图要解决的问题

把所有“有 `@click` 的按钮”盲点一遍会有两个问题：按钮所在弹窗可能还没打开；同一个按钮在不同数据、勾选和确认条件下效果不同。`block-graph.js` 用静态预测安排点击，再用页面结果证实。

静态节点有两类：

- 页面内容块 `uN`；
- 有标签或 `data-uxb` 标记的按钮 `bN`。

静态边也有两类：

- `contains`：按钮写在哪个内容块内部，由模板行范围确定，属于确定关系；
- `trigger`：按钮处理函数可能让某个内容块显示，属于预测关系。

预测通过 `script-ast.js` 完成。一个按钮的点击表达式先得到 `effects`：处理函数写哪些变量、调哪些函数、发哪些事件、等待哪个接口。若写入变量和内容块条件读到的是同一个声明，就得到候选边；如果找不到共同声明且项目类型信息不足，才退回到“同文件内按变量名匹配”。跨组件时，`:visible="x"`、`v-model:x`、属性下传和固定事件监听最多向上或向下追 3 层；`defineModel()` 会转换成 `update:<prop>` 事件处理。

每条边还带从处理函数读出的条件，例如：

- `confirm`：需要点确认框的确定或取消；
- `request`：某个请求必须成功或失败；
- `select`：必须勾选表格行，按钮 `:disabled` 依赖 selection 时自动加入；
- `form`：需要表单校验通过或失败；
- `open`：代码条件、业务字段或其他无法自动安排的前置条件。

条件组合后边分为三类：`certain` 无条件，`planned` 条件都已安排，`open` 至少有一项还不能自动满足。和按钮实际参数直接矛盾的边会被丢弃，例如按钮明确传了行 id，但处理函数里有 `if (!id)` 才显示提示，这条“点这个按钮显示提示”的边不可能成立。

### 3. 动态确认和逐层点击

第 1 层只点击页面打开时就在屏幕上的按钮。之后每一层只点击上一层实际带出来的内容块内部的按钮，因此不会在弹窗还没打开时点击弹窗里的按钮。每个按钮的不同安排会生成不同点击路径，例如“勾选一行后点”“先点确定”“让某接口失败后点”。

每层执行完，`block-graph.js` 读回 `explore.js` 的报告：

- 点击后新出现了预测中的内容块：边确认；
- 新出现了代码没预测到的内容块：补一条 `confirmedNotPredicted` 边；
- 点击成功但预测内容块没出现：保留 `unconfirmed`，并把已满足和仍缺失的条件交给 LLM；
- 按钮无法点击：不据此否定代码预测，可能只是前置条件没满足；后续会尝试勾选第一行或先打开外层内容块。
- 页面对该点击无响应：记 `unresponsive`，不继续从这个状态扩展。

固定程序还会补两类“代码没说得那么清楚”的情况：按钮处理函数发起的 GET 请求未能带出目标时，第二层可改成由工具返回空负载；按钮所在内容块必须先由字段变化才能出现时，可以直接从字段级清单中带出这个内容块，再点击内部按钮。

并不是所有按钮都会被盲点。处理函数已经完整读到尽头，而且它通向的内容块都已显示过，就不点击。处理函数没找到或有无法看透的调用时才保留点击试探。`--click-all` 可以覆盖这个优化。

“注册表里的组件”单独处理。例如页面代码只在一个表单类型映射表里写了 `UserEditor`，代码并不能证明页面一定会创建它。除非该组件的某个内容块实际出现过，否则它不进入页面总数，按钮也不点，只在摘要里单独计数。这样不会因为 import 了但没用到的一个组件，把覆盖率分母无故扩大。

## 六、程序检查和 LLM 走查

### 1. 单页检查：6 条

`page-checks.js` 在活页面上量，不分析冻结 HTML。每次状态与正常页面比较，只报告正常页面没有出现的新问题：

- `raw-value`：用户可见区域直接出现 `undefined`、`null`、`NaN`、`Invalid Date` 或 `[object Object]`；
- `clipped`：文字被盒子裁掉且 CSS 没有省略号；
- `spills`：文字宽过自己的盒子，溢出后可能盖住相邻内容；
- `page-scroll`：页面整体宽度超过窗口，出现横向滚动；
- `blank`：正常页面可见文字超过 200 字，而当前状态掉了 90% 以上。正常的小页面不会因“本来字就少”触发；
- `script-error`：出现正常页面没有的未捕获脚本异常。

请求库把注入的 500 或网络失败重新抛成 `Request failed with status code 500`、`Network Error` 这类消息时，代码把它单独记为 `request-error-uncaught`。它是“页面没接住请求失败”的线索，但不是独立脚本错误，所以保留在 `page-problems.json`，不混入单页问题数。

### 2. 状态关系检查：5 条

`relations.js` 不再看截图，而是利用“每个状态的成因已知”。对同一个接口，`pending`、空列表、500、403 是确定不同的用户处境，页面不应该看不出区别。它检查：

- `no-reaction`：请求失败后页面和正常页面完全一样；
- `failure-looks-like-loading`：失败状态和请求一直挂起状态一样；
- `failure-looks-like-empty`：失败状态和空列表一样；
- `loading-looks-like-empty`：加载中和空列表一样；
- `forbidden-looks-like-error`：403 和 500 一样。

这里的“一样”沿用 `explore.js` 的结构、文字和像素等价判定。若该接口任何异常都不能改变页面，`no-reaction` 降为低风险，因为可能它只是首屏不显示的辅助接口；若接口明显驱动页面内容，则失败无反应更值得怀疑。

### 3. 为什么审查包里必须带“成因”

一条 UX 规则不能脱离状态形成方式判断。例如页面出现长文本，可能是测试输入本身很长；接口 500 后页面弹出 3 秒错误提示，后来截图里提示消失，不能据此说“没有错误提示”；点击保存成功后列表不刷新，在回放底稿里是必然的，因为写操作没有真正改变后续响应，不应该报产品问题。

`states-to-review.js` 因此把每个冻结状态从 `report.json` 中还原为一段明确的 cause：

- 改了哪个接口的哪个字段、改成什么；
- 点了什么、填了什么、勾了什么；
- 哪些请求返回了成功或失败；
- 和正常页面相比，程序观测到结构、文字、内容块和 toast 有什么变化；
- 程序检查已经报过什么；
- 状态是否由 LLM 候选提出，以及目标是否到达。

`states-to-review.js` 复制 PNG/HTML 到 `7-review/preview/pages/`，写 `interaction-bundle.json`，调用旧版 `scripts/review_method.py`。旧脚本负责创建统一的 20 条规则、baseline 和 transition packet 结构。每个被选中的页面会有一个“正常态到正常态”的 baseline packet，再为每个选中的构造状态生成一个“正常态到该状态”的 packet；baseline packet 的 from/to 是同一张图，去重后 `imagesToInspect` 只有一张。之后 `states-to-review.js` 再把 `cause`、`frozenPages` 和针对成因的审查说明加回 packet。

### 4. `review_queue.py` 的作用

LLM 对每个 packet 写出结果后，不能直接写入最终 findings。它必须经过 `review_queue.py submit`。校验失败直接 `REJECT`，包括：

- `transitionId` 不匹配；
- `imagesInspected` 与 packet 要求的图片集合不完全一致；
- 缺少或多出规则；
- 一条规则没有观察文字；
- 判 `not-applicable` 没有原因；
- 场景是弹窗、表单等组件布局，却对 UX-04/05/06 给出空泛的 pass；
- `verdict=finding` 却没有 findings；
- finding 的规则、严重级别、置信度不合法；
- `confidence=proven` 却没有引用实际检查过的截图。

通过校验后，结果写入 `transition-results/`，finding 汇总进 `ai-findings.json`，ledger 中该转换从 `pending` 变成终态。`main.py` 只有在所有 packet 都不再 pending 时才认为 review 完成。

### 5. 汇总口径

`summary` 不把“状态多”“覆盖率”“发现数”混成一个分数：

- 内容块覆盖率按阶段累计：接口级 → 字段级 → 点击图 → LLM 候选；
- 状态数按每次渲染运行分别统计，正常 baseline 不计；
- 单页发现、关系发现和 LLM 走查发现分别列出；
- 始终没有显示的内容块单独列出；
- 仅在注册表中出现、页面代码不能证明会创建的组件块，单独写 “Counted apart”。

这条流水线的产出是“哪些状态已经被证明可达、在什么输入下看到什么、哪些内容仍然看不见”，不是自动给出一个总质量问题数。

## 七、用一个具体例子把全链路串起来

假设订单页有：

```vue
<el-table v-if="orders.length" :data="orders">...</el-table>
<el-empty v-else />
<el-button @click="openCreate">新增</el-button>
<el-dialog v-model="createVisible" title="新增订单">...</el-dialog>
```

脚本中保存成功后调用 `ElMessage.success('保存成功')`。

1. `content-inventory.js` 为列表分支生成 `u10`，为空态生成 `u11`，为弹窗生成 `u12`，为成功消息生成 `u13`，为“新增”按钮写 `data-uxb="b3"`。
2. `record` 正常打开订单页，录到 `GET /api/orders` 的响应，后续都回放它。
3. `points.js` 知道 `v-if="orders.length"` 依赖 `orders`，`@click="openCreate"` 的处理函数是 `openCreate`。
4. `flow-links.js` 追踪 `GET /api/orders` 返回的列表写入 `orders`，把 `orders` 连到模板条件和表格；`click-probe.js` 点击按钮，动态记录哪些字段和内容块被带出来。
5. `data-shapes.js` 对订单响应生成 `list=null`、`list[].remark` 超长、`list=60行` 等候选。
6. 接口级清单把 `GET /api/orders` 返回空列表，同时把 `total` 设为 0；`explore.js` 回放后看到 `u11`，与正常状态不同，保存为 `c04.png/html`，报告写明 `u10` 丢失、`u11` 新增。
7. `block-graph.js` 从 `openCreate -> createVisible = true -> 弹窗条件读取 createVisible` 预测“新增”按钮通向 `u12`。第 1 层点击按钮，页面出现弹窗，`u12` 进入可见内容块，边被确认。
8. 弹窗里“保存”按钮属于第 2 层，因为第 1 层之前它不在页面里。它在源码中属于 `u12`，所以只有第 1 层带出 `u12` 后才会点击。处理函数如果先校验表单、再等 `POST /api/orders` 成功、最后显示 `u13`，点击图会读出这些条件；表单校验可能标 `open`，写请求则由 `respond` 返回一个与已录响应同信封的成功响应。
9. 若固定流程仍没有看到 `u13`，`targets.js` 把 `u13` 作为 target，附上“保存成功”调用附近代码、所在弹窗链路、已有确认点击路径“先点新增，再点保存”和提示。LLM 只补缺的条件，例如填写必填项，然后写出一份候选。
10. `explore.js` 真正执行候选。只有 `u13` 出现在页面文字或 DOM 中，`targetReached` 才为真；否则候选只是被尝试过，不算覆盖。
11. `relations.js` 比较 `GET /api/orders` 的 pending、空列表、500、403 是否被页面区分。如果 500 和空列表都是同一张“暂无数据”表格，它报告 `failure-looks-like-empty`。
12. `states-to-review.js` 把“订单接口返回 500”的冻结页和它对应的 cause 放进 packet。LLM 需要判断页面是否让用户知道发生的是加载失败而不是没有订单；仅仅看到截图里没有 toast，不能忽略 cause 中记录的短暂 toast，要结合 `observedDifference.messagesOnScreen` 和页面最终状态。

## 八、这套架构最重要的边界

1. **静态分析是数据流近似，不是形式化证明。** TypeScript 和 Vue 语言服务能解决大多数跨文件、别名、组合函数和组件属性问题，但共享组件回调、配置对象生成按钮、动态事件名、无类型 Vue 2 代码仍会落到 `opaque` 或 `open`。
2. **内容块清单依赖 Vue SFC 和组件命名规则。** JSX 模板、未识别的组件库、被父组件覆盖的默认 slot、没有独立 DOM 的表格列可能漏记或难以观测。
3. **状态是受控条件下的可复现状态，不等于生产后端可达状态。** 底稿来自真实响应，通常每次只改一处，已经减少了不现实状态；但字段 `null`、超大数字和 LLM 新增字段仍可能只是防御性测试，不代表线上会出现。`addedFields` 必须人工复核。
4. **静态关系要靠运行确认。** `flow-links.js` 输出 `verified` 只是在录制响应中找到了字段路径；它证明“数据路径存在”，不证明这个字段会改变页面。页面上的真实可见变化仍由 `explore.js` 和 `click-probe.js` 决定。
5. **像素比较只做补充。** 结构或文字一变就已经是两个状态；像素阈值只处理结构文字相同时的视觉差异。动态区域先由两次正常渲染发现，仍无法覆盖所有偶发动画。
6. **LLM 只做窄任务。** 它不能直接宣布状态到达，不能跳过审查格式校验，也不能在 review 阶段运行应用。它擅长补条件组合和跨图理解，固定程序负责可重复性和证据。
7. **论文应严格使用代码能支撑的措辞。** 可以说“源码派生内容义务”“受控回放下的状态构造”“冻结截图与 DOM 证据”“静态关系预测加运行时确认”；不应说成“穷举所有 UI 状态”“完整证明所有交互路径”或“所有状态均在生产可达”。

## 九、建议的源码阅读顺序

第一遍先读主线：

1. `PIPELINE.md` 的总览和步骤表；
2. `main.py` 的 `Pipeline.__init__`、`node()`、`run()` 和每个 `step_*`；
3. `tools/explore.js` 的录制、回放、指纹、`compare()`、状态归并和冻结；
4. `tools/content-inventory.js` 和 `tools/points.js`，明确“源码里检查什么”；
5. `tools/data-shapes.js`、`tools/targets.js`，明确固定候选和 LLM 目标的边界。

第二遍再读推断最复杂的部分：

6. `tools/language-service.js`、`tools/script-ast.js`；
7. `tools/block-graph.js` 的静态边、条件安排和逐层点击；
8. `tools/flow-links.js`、`tools/click-probe.js`；
9. `tools/page-checks.js`、`tools/relations.js`；
10. `tools/states-to-review.js`、`scripts/review_method.py`、`scripts/review_queue.py`。

最后再对比 `SKILL.md` 和旧 `scripts/`，只用来理解哪些审查基础设施被复用，不要把它们误认为 `main.py` 的实际状态机。

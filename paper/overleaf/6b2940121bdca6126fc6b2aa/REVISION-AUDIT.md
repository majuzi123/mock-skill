# 论文修订审计记录

本文件记录 Overleaf 项目 `6b2940121bdca6126fc6b2aa` 本地修订稿的证据来源、四轮迭代、两轮对抗式自审与最终检查结果。修订基线为仓库提交 `391c101`，工具正式名称统一为 **webDetector**。本目录不包含学校模板、字体、校徽和参考文献样式文件，修订过程中未改动这些资源。

## 1. 证据口径

论文只采用当前仓库能够回查的实现、测试和实验记录。证据路径均相对于仓库根目录 `/Users/egbert/PycharmProjects/h5-interaction-review-skill`。七项目首版结果按 `PIPELINE.md` 第八节的历史口径报告：27 页、870 个状态、245 条检查发现、人工复核后的 173 条成立、12 条描述不准确、60 条误报，合计 174 分钟。该数据来自提示监听改进之前，不能解释为当前默认实现性能。

27 页同页配对运行是 2026 年 12 月 26 日至 27 日记录的工程版本观测，用于说明耗时、广度状态、功能触达、依赖边和动作报错的变化。它不是人工走查、通用爬虫或大模型代理的正式基线，也不是严格单模块消融。111 个冻结审查包的普通/紧凑批次对照仅评价既有冻结材料上的输入组织方式，不能作为当前实现的端到端召回率。两个真实页面的只读规划只用于说明功能图、契约缺口与可执行门禁，不作为覆盖实验。

所有写请求仅在隔离回放或 Mock 环境执行；未匹配请求不默认转发。`candidate` 始终表示待人工确认线索，不表示生产可达性、线上状态证明或已确认缺陷。

## 2. Claim-to-code 证据表

| 论文主张 | 当代码证据 | 测试或文档证据 | 使用边界 |
|---|---|---|---|
| Vue SFC 模板与脚本静态盘点、内容块编号、不可见运行标记 | `tools/content-inventory.js`、`tools/points.js` | `tests/test_scanner_determinism.py`、`docs/implementation-architecture.md` | 属于源码派生清单与启发式识别，不声称穷尽所有界面分支 |
| Babel/TypeScript AST 与 Vue 语言服务解析声明、调用、导入和模板依赖 | `tools/script-ast.js`、`tools/language-service.js`、`tools/flow-links.js`、`tools/component-graph.js` | `tests/test_script_analysis.py`、`tests/test_flow_extensions.py` | 数据流是有限深度近似；动态拼接、无类型和不可解析回调保留为未知 |
| 点击探针动态核验接口字段与交互后显示关系 | `tools/click-probe.js`、`tools/browser.js` | `tests/test_probe_session.py`、`PIPELINE.md` | 只证明录制或 Mock 渲染中观察到的字段显示，不证明生产可达 |
| 接口级挂起、500、403、空列表与字段级边界数据构造 | `tools/explore.js`、`tools/data-shapes.js` | `tests/test_explore_states.py`、`tests/test_scanner_determinism.py` | 写入请求在回放或 Mock 阶段拦截；字段变形不是后端契约推断 |
| 由结构、文字、像素指纹归并状态并冻结 HTML/PNG | `tools/explore.js`、`tools/freeze.js`、`scripts/compare_states.py` | `tests/test_explore_states.py`、`tests/test_compare_states.py` | 指纹阈值是工程近似，冻结图不是生产状态证明 |
| 点击依赖图与逐层执行 | `tools/block-graph.js`、`tools/script-ast.js`、`tools/explore.js` | `tests/test_graph_overlap.py`、`tests/test_explore_states.py` | 静态预测需运行确认，不能宣称完整召回 |
| 功能分类、功能依赖与副作用推断 | `tools/function-graph.js`、`tools/function-effects.js` | `tests/test_functions.py`、`tests/test_flow_extensions.py` | 只保留有赋值、接口或状态推断依据的副作用；生命周期边属于假设 |
| 共享表单、启用禁用、失败重试、读写一致性与局部循环路径 | `scripts/function_pipeline.py`、`scripts/semantic_paths.py` | `tests/test_functions.py`、`tests/test_function_exploration.py`、`tests/test_flow_extensions.py` | 路径是待验证假设，单页边界由规划器强制检查 |
| 正常与异常可执行场景编译及可执行性门禁 | `scripts/function_pipeline.py`、`scripts/semantic_paths.py` | `tests/test_function_exploration.py`、`tests/test_function_grounding.py` | 缺少动作、请求、响应或界面断言时进入跳过记录，不能视为已测 |
| 表单编辑、取消残留、提交失败保留草稿与重试 | `tools/edit-form.js`、`tools/function-runtime.js`、`scripts/semantic_paths.py` | `tests/test_explore_states.py`、`tests/test_function_exploration.py` | 只在可见对话框中操作并尊重校验；Mock 写入成功不代表真实数据库写入 |
| 搜索顺序、迟到响应、失败重试与旧结果覆盖 | `scripts/semantic_paths.py`、`tools/function-runtime.js` | `tests/test_function_exploration.py`、`tests/test_explore_states.py` | 只观察前端在受控响应顺序下的行为，不证明后端并发语义 |
| 运行时回放、请求拦截、写请求阻断与未匹配请求判定 | `tools/explore.js`、`tools/function-runtime.js`、`tools/click-probe.js` | `tests/test_explore_states.py`、`tests/test_function_grounding.py`、`PIPELINE.md` | 写请求仅在隔离 Mock 或回放上下文执行；未匹配请求使场景证据不足 |
| 请求、输入值、消息、可见性和记录字段断言 | `tools/function-runtime.js`、`tools/explore.js`、`scripts/function_pipeline.py` | `tests/test_explore_states.py`、`tests/test_function_grounding.py`、`tests/test_flow_extensions.py` | `pass` 仅表示指定断言成立；缺少证据不当作通过 |
| 自动 UX 检查：加载、失败反馈、重复提交、草稿保留、列表刷新、按钮禁用等 | `scripts/ux_checks.py`、`tools/function-runtime.js`、`tools/page-checks.js` | `tests/test_ux_checks.py`、`tests/test_page_ux.py`、`tests/test_explore_states.py` | 只对已完成且对照有效的观测判定，统一输出为待人工复核线索 |
| 风险优先调度、数量、步数与耗时排序及预算收尾 | `tools/risk-order.js`、`scripts/depth_budget.py`、`tools/function-scheduler.js` | `tests/test_risk_order.py`、`tests/test_depth_budget.py`、`tests/test_function_exploration.py` | 分数仅用于调度，不用于给发现定级；早停可能漏掉中间取值 |
| 离线搜索与追加对照：迟到查询、重复提交和未来读取到达后的成对场景 | `scripts/function_exploration.py`、`tools/function-scheduler.js` | `tests/test_function_exploration.py`、`tests/test_explore_states.py` | 对照受名额、时间预算和证据有效性约束；激活不等于稳定问题 |
| 虚拟时钟、自适应等待和请求超时行为观察 | `tools/render-control.js`、`tools/explore.js`、`tools/request-activity.js` | `tests/test_explore_states.py`、`tests/test_request_activity.py`、`tests/test_render_control.py` | 时间在页面时钟推进，宿主机耗时另计；CSS 动画按有限动画收尾处理 |
| 静态资源快照、基线校验、登录态、步骤前缀与审查批次复用 | `tools/asset-snapshot.js`、`tools/baseline-recheck.js`、`tools/session-cache.js`、`tools/function-prefix.js`、`scripts/review_reuse.py` | `tests/test_asset_snapshot.py`、`tests/test_baseline_recheck.py`、`tests/test_retry_prefix.py`、`tests/test_review_reuse.py` | 仅在同一轮私有缓存及同源码、配置和登录范围下复用；未来不匹配结果不得命中 |
| 走查状态风险分级、跨页与成因去重、动作失败槽位保留 | `scripts/review_selection.py`、`main.py` | `tests/test_review_selection.py` | 选择是预算分配启发式，不代表风险实测结论 |
| 紧凑走查批次只合并不变提示，不合并成因、动作或观察 | `scripts/review_queue.py`、`main.py` | `tests/test_compact_review.py` | 每包独立提交和校验；只读截图模式会损失 HTML 与无障碍证据 |
| 模型走查结果严格校验与按内容签名复用 | `scripts/review_queue.py`、`scripts/review_reuse.py` | `tests/test_review_queue.py`、`tests/test_review_reuse.py` | 模型结果只是结构化线索；图片引用、规则覆盖、观察理由或证据引用不足即拒绝 |
| 七项目 27 页首版端到端结果及人工复核分类 | `PIPELINE.md` 第八节逐项核查记录 | `PIPELINE.md` 第八节、论文第 6 章 | 历史首版数据，由作者人工核实；无正式外部对照组和多人一致性 |
| 27 页配对工程观测与 111 个冻结审查包格式对照 | `PIPELINE.md` 第七节 | 根目录 `README.md`、论文第 6 章 | 分别属于版本级工程观测和冻结材料格式对照，不能当作正式基线或严格消融 |
| 两个真实页面的只读规划、编译计划与跳过原因 | `examples/` 与对应页面运行记录 | 论文第 4、6 章 | 只说明模型、计划与跳过记录之间的对应关系，不作为覆盖率或缺陷数量证据 |

## 3. 删除项与结论边界

- 删除旧设计文档中存在但 `391c101` 主线未实现的状态证明模型、后端契约确认、目标环境多状态复现、结构/数据/视觉保真度阈值和合成夹具比例门槛。这些内容不能作为 webDetector 的当前能力写入论文。
- 删除正文、摘要和第 6 章中的未追溯测试统计，以及单页项目级内容块计数和由其派生的状态、显示、未显示数量。单页材料改为只读规划与契约缺口分析，不再保留无法由仓库产物完整复核的量化断言。
- 删除“生产可达性证明”“全部 UI 状态穷举”“静态推断完整”“线上缺陷确认”等过强表述。文中所有自动输出均限定为源码、执行轨迹、Mock、界面观测和人工复核共同支持的范围。
- 保留七项目首版试跑中的模型走查候选数，因为它是 `PIPELINE.md` 第八节可逐项回查的历史数据；该数字不是单页项目级内容块数量，也不作为独立缺陷数。
- 新增和保留的参考文献均以仓库内文献表、设计记录或官方项目文档为依据，不凭记忆补写年份、页码或 DOI。

## 4. 四轮修订记录

### 第 1 轮：证据盘点与旧论述清理

状态：已完成。通读 `main.tex`、中英文摘要、七章正文、附录、参考文献、README、`PIPELINE.md`、`docs/implementation-architecture.md`、`docs/paper-storyline.md`、`docs/state-evidence-pipeline.md`、`tools/`、`scripts/` 与相关测试，建立第 2 节证据表。删除了未落地设计和不可追溯数值，统一工具名为 webDetector，并将摘要、第 6 章和第 7 章的历史数据边界改为与仓库记录一致。

### 第 2 轮：方法链与第 5 章重构

状态：已完成。以“源码建模—功能依赖—语义路径—场景编译—受控执行—风险调度—复用—走查复核”为主链重组第 3 至第 5 章。第 4 章补充 Vue 静态功能图、副作用、点击探针、规则计划与数据流；第 5 章扩充为当前篇幅，新增执行轨迹与可审查性不变量、R01--R09 场景展开、请求 Mock 字段、虚拟时钟与等待参数、风险评分、预算成对保留、状态选择、紧凑批次以及资源、基线、登录态和前缀复用条件，并给出场景执行算法和模块数据流。

### 第 3 轮：实证口径、摘要与有效性威胁

状态：已完成。第 6 章按历史首版结果、27 页工程配对、111 个冻结包对照和两个只读规划分层报告；新增当前隔离依赖环境测试结果及其失败边界；将误报、短时提示、模型审查代价、复现困难和安全问题归入成因分析。第 7 章把缺少外部基线、严格消融、多人标注、跨框架实验和生产确认明确列为局限及后续计划。中英文摘要同步研究方法、核心结果和限制，不再使用无法追溯的数字或超出证据的结论。

### 第 4 轮：语言、引用、格式与静态验证

状态：已完成。清理章节与摘要中的机械排比、模板化总起和重复自证，保留具体方法、实现、案例、数据和限度。将参考文献扩充为 40 条并逐项核对仓库来源，检查全部引用键均已定义且全部条目均被引用；检查章节编号、公式环境、图表标签、表格列数、花括号、环境配对和行尾空白。README 和本审计文件同步更新，未改动 `format/`、`preface/`、字体、校徽、`.bst` 或其他论文目录。

## 5. 两轮对抗式自审

### 5.1 盲审专家视角

审查重点为选题价值、工作量、创新点、理论深度、实验完备性、论证闭环和学术表达。选题来自 Vue 管理后台中异常状态、多步依赖和审查证据分离的实际问题，研究对象和边界明确。工作量体现在静态建模、路径与场景编译、受控浏览器执行、风险调度、复用、程序检查、模型走查、实证分析和实现约束，而非仅做界面截图。贡献定位为把已有静态分析、Mock、回放和走查能力组织为可执行证据链；论文没有把功能组合包装成孤立算法突破。

审查中发现的主要风险是实验完备性不足：现有结果包含七项目首版人工复核、同页工程观测和冻结批次对照，但缺少正式外部基线、严格模块消融、多人独立标注一致性和当前版本的完整重跑。修订后的第 6、7 章已明确承认这些限制，不再用工程版本对照替代消融，也不将冻结批次结果外推为端到端召回率。理论部分增加了对象、约束、算法与复杂度边界，但仍需后续实验检验若干设计假设。审查结论是：稿件形成了相对闭合的“问题—模型—方法—实现—证据—威胁—展望”链条，可作为继续送审和补充实验的工作稿；在正式提交前仍应由导师确认创新表述、样本代表性和实验补充范围。

### 5.2 形式规范与编译视角

审查重点为章节编号、公式、图表、术语、中英文摘要一致性、参考文献和 LaTeX 可编译性。全文统一使用 webDetector，摘要、正文、附录和 README 对首版结果、工程观测、冻结包对照及只读规划的口径一致；去除机械序号结构后，段落以研究问题、方法步骤和证据边界推进。参考文献按手工 `thebibliography` 模式维护，引用键与条目一一对应，所有条目均在正文中有引用。图表标签通过引用连接，表格列数逐表检查；公式中的符号、输入输出和算法步骤使用同一套术语。

最终静态检查结果如下：

- `node --check tools/*.js`：54 个 JavaScript 文件通过语法检查。
- Python 语法检查：45 个脚本通过语法检查。
- `\cite` 与 `\bibitem`：40 条 bib 条目与引用键一一对应，无缺失键、无未引用条目。
- `\ref` 与 `\label`：无缺失引用、无重复标签。
- LaTeX 环境：`\begin` 与 `\end` 配对，环境栈无错配；花括号总体平衡；无行尾空白。
- 表格列数：逐表核对后均匹配；包含 `\multicolumn` 的合计行按实际跨列数计算。
- 术语与数字复核：摘要、正文和审计记录中无旧工具名，无未追溯的测试通过/跳过统计，无单页项目级内容块计数及其派生数字。

当前机器未安装 `xelatex`、`lualatex`、`pdflatex`、`latexmk` 或 `tectonic`，本目录也缺少学校模板的 `format/`、`preface/`、字体、校徽和模板相关资源，因此无法在本目录完成整篇 PDF 编译，也没有实测页数。放入学校完整模板后的最小验证流程是连续执行两遍：

```bash
xelatex -interaction=nonstopmode -halt-on-error main.tex
xelatex -interaction=nonstopmode -halt-on-error main.tex
```

## 6. 验证命令与结果

完整测试在隔离依赖环境中运行，实际结果为 313 项通过、16 项失败。16 项失败由 14 项脚本分析语言服务与跨文件传播边界用例、1 项重复错误突发截图用例和 1 项单页进程预算测试的进程监管权限用例构成；论文据此如实限定当前实现的验证状态，不写成全部通过。

```bash
env PYTHONDONTWRITEBYTECODE=1 \
  NODE_PATH=/tmp/webdetector-verify-deps/node_modules \
  PW_CHANNEL=chrome \
  python3 -m pytest -p no:cacheprovider -q --disable-warnings --durations=10
```

最终静态检查覆盖引用键、标签、环境配对、花括号、表格列数、旧工具名、未追溯数值、机械序数和行尾空白。检查结果与第 5.2 节一致。由于缺少学校模板和本地 TeX 工具链，编译与页数只能在学校模板环境中复核；当前稿件不声称已经达到或实测 80 页。

## 7. 交付残余问题

- 缺少人工走查、通用爬虫或大模型代理在同一配置下的正式外部基线。
- 缺少字段变异、功能图、风险调度、虚拟时钟、提示捕获和复用机制的严格模块消融。
- 173/12/60 的人工分类由作者完成，缺少双人独立标注、争议仲裁和一致性系数。
- 七项目首版结果来自提示监听改进之前，当前版本尚未按同一协议完成全量重跑。
- 七项目的源码版本、锁文件、浏览器版本、账号上下文和完整运行环境未随论文目录打包。
- 当前仅面向 Vue 管理后台，尚未验证 React、Angular、移动端和跨框架通用性。
- 所有写请求仅在回放或 Mock 环境执行，未进行生产环境确认。
- `\stuID`、年份、学院与学科要求、成果页和致谢仍需作者或导师确认。
- 参考文献来源已回查，但正式提交前仍需按学校最终 GB/T 7714 样式和模板要求逐条复核。
- 正式模板中的摘要环境、图表题注、目录深度、页眉页脚和参考文献样式需在合并学校模板后检查，最终页数只能在完整编译后确认。

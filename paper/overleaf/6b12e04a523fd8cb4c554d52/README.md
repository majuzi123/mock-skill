# FSE 2027 Industry Track 论文稿

本目录是投稿用 LaTeX 论文稿。工具正式名称统一为 `webDetector`。论文主张严格以仓库 `391c101` 的实现、测试和 `PIPELINE.md` 中可核验的实验记录为准；逐条证据见 `claim-to-code-evidence.md`。

## 投稿定位

- 会议：FSE 2027 Industry Papers
- 类别：Long paper，正文与图表 10 页以内，参考文献最多 2 页
- 模板：ACM Primary Article Template，`sample-sigconf.tex`
- 当前文档类：`\documentclass[sigconf,screen,review,anonymous]{acmart}`
- 正文语言：英文
- 当前标题：*From Vue Source to Controlled Replay: A Practitioner-Oriented Pipeline for Interaction Review*
- 投稿格式：FSE 2027 Industry Papers 官方说明允许双盲但非强制；当前稿保留 `review,anonymous` 行号和匿名信息，录用前需由作者确认最终署名与匿名版本。

## 论文主线

论文描述 `webDetector` 已经实现的 Vue 源码派生功能义务、受控回放状态构造、静态关系预测与运行时逐步验证；未实现的早期设计机制不进入正文：

```text
录制 API 底稿
  -> Vue SFC 内容块盘点与可还原标记
  -> 字段到模板链接、点击探针、内容块依赖图、页内功能图
  -> 接口与字段级固定清单及多步语义路径编译
  -> 真实页面逐项渲染、等价合并、冻结 HTML/PNG
  -> LLM 补全未显示内容块并由浏览器执行
  -> 6 条单页规则 + 5 条核心状态关系规则 + 多步通用 UX 检查
  -> LLM 按 20 条 UX 规则走查选定状态
  -> 人工读源码并在运行页面复现全部候选 finding
```

## 核心数字

论文区分三个可核验快照：

### 2026-12-10 首版七项目运行

- 7 个 Vue 管理后台，覆盖 Vue 2/3、JavaScript/TypeScript、Element UI/Element Plus/Ant Design Vue；
- 27 个页面；
- 870 个不同状态；
- 单页检查 77 条、关系检查 89 条、LLM 走查 79 条，共 245 条候选发现；
- 总耗时 174 分钟；
- 245 条候选经人工逐条核实：173 条成立、12 条描述不准、60 条误报；单页 77/58、关系 89/41、LLM 走查 79/74。该快照使用旧七步流程，不能写成当前全部优化的端到端结果。

### 2026-12-26/27 程序版配对对照（关闭模型）

- 7 个项目、27 条路由，`--jobs 8 --depth-all`；
- 配对总耗时 6,997.7 -> 5,250.0 -> 4,794.0 秒，累计下降 31.49%，26/27 页更快；
- 广度状态 1,158 -> 1,167 -> 1,208；触达功能 86 -> 87 -> 90 / 96；
- 严格历史问题组 37/66 -> 38/66 -> 39/66，高风险组 15/23 -> 17/23 -> 17/23。

### 独立模型走查快照

- 111 个冻结包（27 个正常页 + 84 个异常状态）；普通/紧凑批次分别为 38/27 批、680.84/551.11 秒、895,772/697,496 tokens；
- 命中 57/66 -> 61/66，高风险 21/23 -> 23/23。

首版运行暴露的主要失效原因：

- 47 条没有捕获到短暂错误提示；
- 10 条把登录页、404 或空表误归为“页面几乎空白”；
- 7 条把业务拒绝或表单校验失败当作脚本错误；
- 5 条变化真实但无用户影响；
- 2 条是评估环境造成的 502；
- 1 条是 LLM 对截图的错误描述。

## 文件

```text
main.tex                    完整论文正文
references.bib              正文引用的参考文献
claim-to-code-evidence.md   逐条 claim-to-code 证据与实验口径
```

`figures/mobile-drawer.png` 是旧版 React 案例遗留文件，当前论文未引用。

## 编译

当前环境 PATH、`/Library/TeX/texbin`、`/opt/homebrew/bin` 和 `/usr/local/bin` 中均未找到 `tectonic`、`latexmk`、`pdflatex`、`xelatex` 或 `lualatex`；本轮完成了 LaTeX 静态检查，但未先生成新的 PDF。目录中现有的 `main.pdf` 是改稿前版本，`main-zh.tex`/`main-zh.pdf` 是中文旧稿残留；二者均不应作为当前英文投稿版本。在具备 TeX 工具的 Overleaf 或本地环境中运行：

```bash
cd paper/overleaf/6b12e04a523fd8cb4c554d52
tectonic main.tex
```

或使用完整 TeX Live：

```bash
latexmk -pdf main.tex
```

## 当前实现的表述边界

- 只支持 Vue 单文件组件；
- 被测前端必须预先运行；
- 浮层和提示识别依赖若干组件库命名约定；
- 表格列、默认插槽替换等部分内容块无法可靠标记；
- 单变量变换不保证符合真实后端约束；
- LLM 方案可能新增录制中不存在的字段，并以 `addedFields` 标记；
- 冻结 HTML 与活页面可能因图标等资源存在小差异；
- 点击图对共享回调、配置生成按钮和无类型 Vue 2 代码存在盲区；
- 七步流程没有自动现场确认，论文中的全部候选 finding 均经过人工源码检查和运行页面复现。
- 写请求只在回放/Mock 阶段被拦截；录制和登录仍会访问运行中的测试服务；
- 状态构造、静态关系和候选结果都不证明生产可达性，也不构成穷举交互空间；
- `candidate` 只是待人工复核线索，不是最终缺陷。

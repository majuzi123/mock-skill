# FSE 2027 Industry Track 论文稿

本目录是投稿用 LaTeX 论文稿，内容以仓库最新的 `PIPELINE.md` 为准。

## 投稿定位

- 会议：FSE 2027 Industry Papers
- 类别：Long paper，正文 10 页以内，参考文献 2 页以内
- 模板：ACM Primary Article Template，`sample-sigconf.tex`
- 当前文档类：`\documentclass[sigconf,screen,review,anonymous]{acmart}`
- 正文语言：英文
- 当前标题：*From Code to Reviewable States: A Replay-Based Pipeline for Vue Interaction Review*

## 论文主线

论文描述仓库已经实现的 Vue 状态构造与混合审查流程，而不是早期的响应契约或“状态证据验证”设想：

```text
录制 API 底稿
  -> Vue SFC 内容块盘点与可还原标记
  -> 字段到模板链接、点击探针、内容块依赖图
  -> 接口与字段级固定清单
  -> 真实页面逐项渲染、等价合并、冻结 HTML/PNG
  -> LLM 补全未显示内容块并由浏览器执行
  -> 6 条单页规则 + 5 条状态关系规则
  -> LLM 按 20 条 UX 规则走查选定状态
  -> 人工读源码并在运行页面复现全部候选 finding
```

## 核心数字

来自 `PIPELINE.md` 中 2026-12-10 的七项目完整运行：

- 7 个 Vue 管理后台，覆盖 Vue 2/3、JavaScript/TypeScript、Element UI/Element Plus/Ant Design Vue；
- 27 个页面；
- 870 个不同状态；
- 单页检查 77 条、关系检查 89 条、LLM 走查 79 条，共 245 条候选发现；
- 人工核实：173 条成立、12 条描述不准、60 条误报；
- 总耗时 174 分钟；
- 测试套件共 91 个测试函数；当前基础环境为 53 项通过、38 项因可选 Vue/Babel Node 解析依赖缺失而跳过。

论文还报告了当前实现的主要失效原因：

- 47 条没有捕获到短暂错误提示；
- 10 条把登录页、404 或空表误归为“页面几乎空白”；
- 7 条把业务拒绝或表单校验失败当作脚本错误；
- 5 条变化真实但无用户影响；
- 2 条是评估环境造成的 502；
- 1 条是 LLM 对截图的错误描述。

## 文件

```text
main.tex          完整论文正文
references.bib    正文引用的参考文献
```

`figures/mobile-drawer.png` 是旧版 React 案例遗留文件，当前论文未引用。

## 编译

本机存在 `tectonic`：

```bash
cd paper/fse27-industry
tectonic main.tex
```

也可使用完整 TeX Live：

```bash
latexmk -pdf main.tex
```

## 当前实现的边界

- 只支持 Vue 单文件组件；
- 被测前端必须预先运行；
- 浮层和提示识别依赖若干组件库命名约定；
- 表格列、默认插槽替换等部分内容块无法可靠标记；
- 单变量变换不保证符合真实后端约束；
- LLM 方案可能新增录制中不存在的字段，并以 `addedFields` 标记；
- 冻结 HTML 与活页面可能因图标等资源存在小差异；
- 点击图对共享回调、配置生成按钮和无类型 Vue 2 代码存在盲区；
- 七步流程没有自动现场确认，论文中的全部候选 finding 均经过人工源码检查和运行页面复现。

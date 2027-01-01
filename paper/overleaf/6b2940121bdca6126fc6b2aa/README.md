# 华东师范大学硕士学位论文本地修订稿

题目：源码引导的 Web 前端状态构造与证据化可用性审查方法研究

本目录是 Overleaf 项目 `6b2940121bdca6126fc6b2aa` 的本地修订稿，对应仓库提交 `391c101`。论文中工具名称统一为 **webDetector**。本目录只保存论文源文件和修订审计记录，不包含被测项目、运行环境、学校模板资源或字体校徽文件。

## 目录结构

```
main.tex                     主文件（manual 参考文献模式）
abstract/                    中文与英文摘要
chapters/chapter-1.tex       绪论
chapters/chapter-2.tex       相关工作
chapters/chapter-3.tex       问题定义与总体框架
chapters/chapter-4.tex       源码引导的内容与功能建模
chapters/chapter-5.tex       多步语义场景、受控执行、调度与复用
chapters/chapter-6.tex       webDetector 实现、实证与有效性威胁
chapters/chapter-7.tex       总结、局限与后续实验计划
chapters/appendix.tex        配置、场景格式、命令、产物与走查规则
references/paper-manual.bib  手工参考文献条目
achievements/                成果占位（需作者按实际情况填写）
acknowledgement/             致谢（正式版与盲审短版）
REVISION-AUDIT.md            证据表、四轮修订与两轮自审记录
```

## 证据口径与版本关系

论文区分三类证据，不把它们混成同一项端到端评价：

- FSE Industry Paper 对应的首版七项目试跑发生在提示监听改进前，记录了 27 页、870 个状态、245 条检查发现及人工复核后的 173 条成立、12 条描述不准确、60 条误报，累计 174 分钟。该结果只作为历史首版口径。
- 2026 年 12 月 26 日至 27 日的 27 页同页配对运行属于工程版本观测，记录了耗时、广度状态、功能触达、依赖边和动作报错等变化；它不是人工走查、爬虫或大模型代理的正式基线，也不是严格模块消融。
- 111 个冻结审查包的普通/紧凑批次对照只评价既有冻结材料上的输入组织方式，不能作为当前代码的端到端召回率。仓库保留的两个真实页面只读规划用于说明功能图、契约缺口与可执行门禁，不冒充覆盖实验。

论文事实来源为仓库的 `README.md`、`PIPELINE.md`、`docs/implementation-architecture.md`、`docs/paper-storyline.md`、`docs/state-evidence-pipeline.md`、`tools/`、`scripts/` 和 `tests/`。无法由当前仓库完整追溯的测试数、单页项目级块数及历史推导数字不进入正文；具体删除项和验证命令见 `REVISION-AUDIT.md`。

## 放回学校模板的方法

本目录不含 `format/`、`preface/`、字体、校徽和 `.bst` 文件，修订时未修改这些学校模板资源。合并时应备份学校模板目录，只复制论文源文件：

1. 复制 `abstract/abstract.tex` 和 `abstract/abstract-en.tex`，如模板有专用摘要环境，只替换正文内容。
2. 复制 `chapters/chapter-1.tex` 至 `chapters/chapter-7.tex` 与 `chapters/appendix.tex`，保留模板已有的 `chapters/fig-*` 等资源目录。
3. 复制 `references/paper-manual.bib`、`acknowledgement/*.tex` 和 `achievements/achievements.tex`。
4. 参考本目录 `main.tex` 填写 `\stuID`、年份、标题和成果信息；若模板已有 `main.tex`，只需保留其格式配置并接入论文正文。

当前 `main.tex` 使用 `\refstyle=manual` 和手工 `thebibliography`，不需要 BiBTeX 流程。放入学校模板后按模板要求使用 XeLaTeX 连续编译两遍：

```bash
xelatex -interaction=nonstopmode -halt-on-error main.tex
xelatex -interaction=nonstopmode -halt-on-error main.tex
```

论文目录未包含学校模板所需文件，本机也没有 `xelatex`、`lualatex`、`pdflatex`、`latexmk` 或 `tectonic`，因此无法在本目录完成整篇 PDF 编译。论文正文与附录只使用 LaTeX 基础环境及模板已有宏包；实际页数必须在学校模板中编译后确认，不能根据字数替代版式实测。

## 作者需要补充或确认

- `main.tex` 中的 `\stuID`、年份、学院或学科要求、英文标题最终口径。
- `achievements/achievements.tex` 中的论文、项目、软著和获奖信息；没有的内容应删除空节。
- `acknowledgement/` 中的致谢内容与盲审版本。
- 参考文献条目与学校最终 GB/T 7714 格式的逐条对照；新增条目均来自仓库内文献表或官方项目文档，不含凭记忆补写的页码。
- 学校模板对摘要环境、图表题注、页眉页脚、目录深度和参考文献样式的特殊要求。

## 当前限制

现有工作没有正式外部基线、严格模块消融、多人独立标注一致性、跨框架实验或生产环境确认。所有写请求只在回放或 Mock 环境中执行，未匹配请求不默认转发；`candidate` 始终是待人工确认线索，不构成生产可达性或线上状态证明。首版结果来自提示监听改进前，七项目的源码版本、依赖锁文件、浏览器版本和完整运行环境未在当前论文目录中打包。详细局限与后续实验计划见第 6、7 章及 `REVISION-AUDIT.md`。

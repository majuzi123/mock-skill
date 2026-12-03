# S8 审查：截图、交互与源码

## 必需输入

`preview/pages/`、`02-inventory/navgraph.json`、`02-inventory/clickmap.json`、
`preview/run/assertions/`、`preview/run/sitemap-nodes.json`、场景知识库、只读线上入口。
缺这些就不能进入“看图找问题”模式。

## 审查包构建顺序

1. 读 navgraph、clickmap、sitemap、用户目标。
2. 从 navgraph 和 sitemap 推导页面集合。
3. 按页面 ID 和 `pageAliases` 关联 PNG。
4. 按场景 ID 关联断言。
5. 构建 nodes、edges、actions。
6. 产出结构化候选：缺截图、失败无恢复、外跳丢失上下文、强动作无反馈。
7. 产出 UX 规则表。
8. 把用户目标映射到页面。
9. 产出三类转换（视觉状态、源码导航、未匹配）。
10. 产出 transition packet。
11. 产出 evidence cards、journeys、coverage。
12. 产出 `interaction-path-review.html`。
13. 产出 `review-report.html`。

## 页面集合

优先用 navgraph 的显式页面；否则合并 sitemap 节点 ID、navgraph `from`、navgraph `to`。
用稳定顺序去重；不能因为一个文件缺页面列表就丢掉所有截图。

## 截图索引

`<页键>--<场景ID>.png`。生成可能的页键，加上 `pageAliases`，按 `<页键>--` 匹配。
有多个前缀组时取最大的一组。未匹配 PNG 进入 `unmatched-visual-state`，绝不静默丢弃。

## 断言索引

```json
{"page": "src/views/home",
 "scenes": [{"scene": "空列表", "evidence": "...", "ok": true}]}
```

按场景匹配。缺断言时，截图只能作为候选证据。

## 节点、边、动作

节点：id、title、screenshots[{file,label}]、assertions、jumpNote、returnNote、outgoing。
边：id、from、to、query、evidence、samePage。
动作：id、page、kind、label、event、source、effects、targets。

每个节点都必须回答：有哪些状态截图、有哪些入边/出边、有哪些控件、每个动作的源码位置、
哪些断言证明该状态。

## 场景知识库

```json
{"schemaVersion": 1, "scenario": {"name": "订单管理"},
 "goals": [{"goalId": "G1", "name": "查看失败明细", "description": "...",
            "actor": "运营人员", "preconditions": ["已登录"],
            "actorSteps": ["打开订单列表"], "expectedOutputs": ["看到失败原因"],
            "keywords": ["失败", "明细"], "pageHints": ["src/views/order/list"],
            "source": "docs/order-goal.md:12"}]}
```

`schemaVersion` 必须为 1；goals 非空；每个 goal 有 id 和 name；`pageHints` 优先；
关键词匹配只是候选；没有 UI 证据时写 `no-ui-evidence`。

## 用户目标映射

有显式 page hint -> `mapped`，证据 `explicit-hint`。否则用关键词匹配页面标题、页面 ID、
场景名；标题权重高于场景；取阈值内前 8 个；没有 -> `no-ui-evidence`。
置信度只能是 `knowledge-provided` 或 `candidate`。

## 三类转换

1. 基准视觉状态：每页一条，优先级 正常态 > 默认态 > 初始 > 列表 > 空列表 > 第一张。
   单独审查，标记为 `visual-state`。
2. 视觉状态变化：基准态 vs 另一个状态；`assertion-backed` 或 `candidate`。
3. 源码导航：每条 navgraph 边一条，`source-proven`；注意目标页第一张截图不能证明
   动作后的精确状态。
4. 未匹配截图仍要审查；页面归属缺失是证据缺口。

## 20 条 UX 规则

完整中文规则表见 `references/ux-rules.md`，脚本数据源是 `scripts/review_method.py`
的 `RULES`。两处必须同步。

规则 ID：
`UX-01` 任务与场景、`UX-02` 可发现性、`UX-03` 视觉层级、`UX-04` 视觉语言、
`UX-05` 布局与空间、`UX-06` 尺寸与溢出、`UX-07` 导航与定位、`UX-08` 文案与术语、
`UX-09` 数据相关性、`UX-10` 数据可读性、`UX-11` 输入与选择、`UX-12` 操作反馈、
`UX-13` 恢复与容错、`UX-14` 状态与上下文、`UX-15` 一致性、`UX-16` 可访问性、
`UX-17` 风险与确认、`UX-18` 效率、`UX-19` 可信与可追溯、`UX-20` 边界状态。

内部工具的可访问性默认是 advisory，不因为纯键盘或名称问题自动阻断。

## 转换包

```json
{"schemaVersion": 1, "transitionId": "TR-0037", "reviewPriority": "interaction-first",
 "goalContext": [], "transition": {}, "assertions": [],
 "imagesToInspect": ["pages/home--正常态.png", "pages/home--排序展开.png"],
 "reviewRules": [], "interactionLogic": {"actionTypes": ["navigation"], "checks": []},
 "instructions": ["..."], "requiredOutput": {}}
```

`imagesToInspect` 包含从态和到态图片。可以为空，但每条规则仍要回答。

## 结果格式

```json
{"transitionId": "TR-0037", "verdict": "finding",
 "imagesInspected": ["pages/home--正常态.png", "pages/home--排序展开.png"],
 "ruleResults": [{"ruleId": "UX-05", "status": "finding",
                  "observation": "工具栏从横排变成竖排...",
                  "evidence": ["pages/home--排序展开.png", "src/views/home.vue:30"]}],
 "findings": [{"severity": "major", "confidence": "proven", "ruleId": "UX-05",
               "title": "排序展开后工具栏竖排", "impact": "...",
               "recommendation": "...", "evidence": [...]}]}
```

`verdict`：`pass | finding | insufficient-evidence | needs-runtime-check`。
规则状态：`pass | finding | not-applicable | insufficient-evidence | needs-runtime-check`。

## 提交拒绝

拒绝：`transitionId` 不匹配；非法 verdict；`imagesInspected` != `imagesToInspect`；
缺规则或多出未知规则；规则缺 observation；`not-applicable` 没理由；组件场景的布局规则
判 pass 但没写控件组/朝向/字号/换行/边界；`finding` 但 findings 为空；非法
ruleId/severity/confidence；finding 缺证据；`proven` 但没有引用已检查截图。

## 组件布局审计

场景名含弹窗/抽屉/编辑器/工具栏/浮层/菜单/表单/分页时，UX-04/05/06 的 `pass` 必须写清
控件组、朝向、每行控件数、字号是否协调、是否异常换行、是否溢出/遮挡/贴边。
只写“布局合理”“视觉正常”判失败。

## 交互逻辑审计

按动作类型回答：提交（重复提交、结果刷新、失败保留、取消）；执行（对象/环境/版本、
幂等、进度、恢复、追溯）；删除（影响范围、二次确认、取消、失败恢复）；上传导入
（格式、大小、失败、重试、部分成功）；批量（选择范围、全选、部分失败、取消）；
查询筛选（条件保留、分页、空结果、错误恢复）；导航（入口、返回、上下文保留）。
识别不到动作类型 -> `insufficient-evidence`，绝不默认通过。

## 样式依赖审计

扫描组件库使用方和样式入口：是否导入组件库 CSS？是否只导入 JS？全局样式入口是否在
构建中生效？共享组件缺样式是否导致多个页面同时异常？缺样式是源码证据，不能只记
“外观差异”。

## 完成门禁

所有 packet 都走查过；每条规则有结果；每张引用图都实际打开过；组件布局审计通过；
交互逻辑审计通过；样式问题进入 `productDefects`/issue；每条 finding 都有环境复现记录。
转换覆盖率和步骤覆盖率分开报告。

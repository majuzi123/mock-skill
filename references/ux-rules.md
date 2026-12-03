# UX 规则与审查门禁

本文件是 S8 交互走查的唯一中文规则表。脚本数据源在
`scripts/review_method.py` 的 `RULES`；两处必须同步。

## 20 条 UX 规则

| 规则 | 名称 | 检查问题 |
|---|---|---|
| UX-01 | 任务与场景 | 用户是否知道自己在哪、为什么来、下一步做什么 |
| UX-02 | 可发现性 | 主操作、次操作、入口是否可见、可理解 |
| UX-03 | 视觉层级 | 标题、主操作、关键信息、辅助信息层级是否正确 |
| UX-04 | 视觉语言 | 颜色、字号、字重、图标、控件形态和状态样式是否统一 |
| UX-05 | 布局与空间 | 分组、对齐、留白、密度、弹窗尺寸是否合理 |
| UX-06 | 尺寸与溢出 | 截断、重叠、贴边、滚动陷阱、窄屏不可用是否出现 |
| UX-07 | 导航与定位 | 面包屑、返回、页签、跨页跳转是否可预测 |
| UX-08 | 文案与术语 | 标题、按钮、提示、错误文案是否明确、统一 |
| UX-09 | 数据相关性 | 数据是否足够支撑当前决策 |
| UX-10 | 数据可读性 | 表头、数字、单位、空值、零、状态、时间、长文本是否可读 |
| UX-11 | 输入与选择 | 标签、默认值、必填、约束、校验时机、回显是否正确 |
| UX-12 | 操作反馈 | loading、disabled、成功、失败、防重复提交是否完整 |
| UX-13 | 恢复与容错 | 失败、取消、返回是否可用，是否保留用户工作 |
| UX-14 | 状态与上下文 | 筛选、分页、选中项、版本、环境、展开状态是否保留 |
| UX-15 | 一致性 | 同一对象、状态、操作、返回方式是否一致 |
| UX-16 | 可访问性 | 颜色是否唯一线索、对比度、焦点、键盘、命名、点击区域 |
| UX-17 | 风险与确认 | 删除、停止、重跑、批量、外跳是否有确认和范围说明 |
| UX-18 | 效率 | 常用任务是否步骤过多、重复录入、缺少默认值 |
| UX-19 | 可信与可追溯 | 更新时间、数据来源、操作人、任务身份、异步进度 |
| UX-20 | 边界状态 | 默认、空、加载、禁用、部分成功、失败、无权限、超时 |

内部工具的可访问性默认是 advisory（建议项），不因为纯键盘或名称问题自动阻断。
规则不能替代业务上下文；严重级别和 issue 采纳仍由人负责。

## 转换包（transition packet）

```json
{
  "schemaVersion": 1,
  "transitionId": "TR-0037",
  "reviewPriority": "interaction-first",
  "goalContext": [],
  "transition": {},
  "assertions": [],
  "imagesToInspect": ["pages/home--正常态.png", "pages/home--排序展开.png"],
  "reviewRules": ["UX-01", "UX-02"],
  "interactionLogic": {"actionTypes": ["navigation"], "checks": []},
  "instructions": [
    "必须实际读取 imagesToInspect 中的 PNG 像素；只读文件名不算完成。",
    "分别检查转换前、转换后以及两者之间的任务连续性。",
    "按规则逐条回答；不适用也要写 not-applicable 和理由。"
  ],
  "requiredOutput": {}
}
```

`imagesToInspect` 必须包含从态和到态。没有图片的转换可以为空，但规则仍要逐条回答。

## 审查结果格式

```json
{
  "transitionId": "TR-0037",
  "verdict": "finding",
  "imagesInspected": ["pages/home--正常态.png", "pages/home--排序展开.png"],
  "ruleResults": [
    {
      "ruleId": "UX-05",
      "status": "finding",
      "observation": "工具栏从横排变成竖排，按钮组高度增加，内容区被挤压",
      "evidence": ["pages/home--排序展开.png", "src/views/home.vue:30"]
    }
  ],
  "findings": [
    {
      "severity": "major",
      "confidence": "proven",
      "ruleId": "UX-05",
      "title": "排序展开后工具栏竖排",
      "impact": "挤压内容区，用户难以扫读",
      "recommendation": "恢复横排布局并限制按钮组高度",
      "evidence": ["pages/home--排序展开.png", "src/views/home.vue:30"]
    }
  ]
}
```

允许的 `verdict`：

- `pass`
- `finding`
- `insufficient-evidence`
- `needs-runtime-check`

允许的规则状态：

- `pass`
- `finding`
- `not-applicable`
- `insufficient-evidence`
- `needs-runtime-check`

## 提交时必须拒绝的情况

`review_queue.py submit` 必须拒绝：

- `transitionId` 不匹配。
- `verdict` 非法。
- `imagesInspected` 与 `imagesToInspect` 不完全相等。
- 缺规则，或多出未知规则。
- 规则缺 `observation`。
- `not-applicable` 没有理由。
- 组件场景的布局规则判 `pass`，但观察里没有控件组、朝向、字号、换行或边界。
- `verdict=finding` 但 `findings` 为空。
- finding 的 `ruleId` 非法。
- `severity` 非法。
- `confidence` 非法。
- finding 缺 `evidence`。
- `confidence=proven` 但没有引用已检查截图。

提交失败要补齐后重试，不能跳过。

## 组件布局审计

场景名含弹窗、抽屉、编辑器、工具栏、浮层、菜单、表单、分页时，UX-04/05/06 的
`pass` 必须写清：

- 控件组是什么。
- 横排还是纵排。
- 同一行控件数。
- 字号是否协调。
- 是否异常换行。
- 是否溢出、遮挡、贴边。

只写“布局合理”“视觉正常”判门禁失败。

## 交互逻辑审计

带动作的转换必须按动作类型回答：

- 提交类：重复提交、结果刷新、失败保留、取消。
- 执行类：对象/环境/版本、幂等、进度、恢复、追溯。
- 删除类：影响范围、二次确认、取消、失败恢复。
- 上传导入：格式、大小、失败、重试、部分成功。
- 批量：选择范围、全选、部分失败、取消。
- 查询筛选：条件保留、分页、空结果、错误恢复。
- 导航：入口、返回、上下文保留。

动作类型从转换文字和 packet 的 `interactionLogic.checks` 识别。识别不到时写
`insufficient-evidence`，不能默认通过。

## 样式依赖审计

扫描组件库使用方和样式入口。页面失去排版时检查：

- 是否导入组件库 CSS。
- 是否只导入了组件 JS。
- 全局样式入口是否在构建中生效。
- 是否是共享组件缺样式导致多个页面同时异常。

缺样式是源码证据，不能只记“外观差异”。

## 完成门禁

完成必须同时满足：

- 所有 transition packet 都走查过。
- 每条规则有结果。
- 每张引用图都实际打开过。
- 组件布局审计通过。
- 交互逻辑审计通过。
- 样式依赖问题已进入 `productDefects` 或 issue。
- 所有 finding 都有环境复现记录。

转换覆盖率和步骤覆盖率分开报告，不能用转换完成推导步骤完成。

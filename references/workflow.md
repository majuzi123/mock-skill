# 工作流

## 五层结构

| 层 | 职责 | 典型产物 |
|---|---|---|
| 规范层 | 阶段、角色、字段、门禁、禁止事项 | `SKILL.md`、本文件 |
| 编排层 | 推进状态机、分派角色、处理阻塞 | `00-scope.json`、`PLAN.md`、阶段账本 |
| 扫描层 | 提取页面、条件、点击、跳转、字段 | `02-inventory/*.json` |
| 运行层 | 启动真实前端、安装 mock、执行动作、断言、序列化、截图 | `snapshots/`、`pages/`、`assertions/` |
| 审计层 | 确定性的集合差和门禁 | `AUDIT.json`、`fidelity-report.json`、`review-coverage.json` |

编排层只推进状态，不代替角色产出内容。扫描层只报代码里存在的事实。运行层不给自己验收。
审计层只跑脚本，不靠“看起来差不多”放行。

## 阶段账本

`preview/run/stage-ledger.json`：

```json
{
  "schemaVersion": 1,
  "currentStage": "S2",
  "stages": [
    {"stage": "S0", "status": "passed", "artifacts": ["preview/run/00-scope.json"]},
    {"stage": "S1", "status": "passed", "artifacts": ["preview/run/01-env.json"]},
    {"stage": "S2", "status": "in_progress", "artifacts": []}
  ]
}
```

规则：
- `update_stage.py` 拒绝跳阶段，也拒绝在依赖未通过时前进。
- 门禁失败时，退回产生该失败产物的阶段。
- 阶段状态只存在 `currentStage` 和 `stages` 里。

## 失败退回

| 失败 | 退回 |
|---|---|
| 范围字段缺失或非法 | S0 |
| Playwright、构建或字体不可用 | S1 |
| 扫描器输出不确定 | S2 |
| 分支无归属、缺预估 | S3 |
| 分支求值不完整或分支未知 | S3b |
| 计划门禁失败 | S4 |
| 文案没有可核验来源 | S5 |
| 渲染、断言或快照失败 | S6 |
| 保真度低于阈值、synthetic 超过 20% | S6b |
| 审计集合差 | S7 |
| 包结构、未看图、缺规则 | S8 |
| 复现门禁失败 | S8.5 |

## 人工检查点

只有这些需要人决定：页面边界、业务预期、finding 是否采纳、MR 是否合入、是否发布。
其余环节由脚本校验，或由 Agent 带证据完成。

## 交付时必须回答

每个阶段都必须能回答：
- 输入是什么？
- 产出了什么？
- 证据是什么？
- 还缺什么，为什么缺？

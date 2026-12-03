# S8.5 finding 真实站复现

截图和源码只能提出候选，不能证明问题在当前测试或生产环境真实存在。复现发生在
issue 之前。

默认环境是测试环境。只有用户明确提供现网只读入口和权限时才用现网。

## `liveCheck`

```json
{
  "status": "confirmed", "environment": "test", "environmentName": "PartUAT",
  "url": "https://example.woa.com/path", "build": "v1.2.3 / tag / build id",
  "commit": "可选", "accountRole": "测试管理员",
  "dataConditions": ["存在至少一条失败结果"],
  "reproducedAt": "2026-12-02T17:00:00+08:00",
  "steps": ["打开页面", "切换到失败明细", "观察结果"],
  "expected": "筛选条件与结果保持一致", "actual": "切换后筛选条件被清空",
  "evidence": ["annotated.png", "dom.json"],
  "writeRequired": false, "issueUrl": "可选", "note": "..."
}
```

## 六种状态

| 状态 | 含义 |
|---|---|
| confirmed | 在目标环境按步骤复现出相同问题 |
| static-proven | 截图或源码锚点无需运行时即可独立证明 |
| not-reproduced | 按步骤操作但没有出现 |
| insufficient-evidence | 数据、权限或状态不足以判断 |
| blocked-environment | 环境、登录态或构建信息不可用 |
| blocked-write-authorization | 复现需要写操作但未获授权 |

`static-proven` 必须写 `basis` 和证据。`blocked-*` 是阻塞，不是通过。

## 队列

`build_live_review_queue.py` 读取 `ai-findings.json`、`transition-packets/`、
`transition-review-ledger.json`。跳过终态（`confirmed`、`not-reproduced`、
`insufficient-evidence`、`static-proven`、`liveReviewComplete=true`）。对其余 finding：
取对应转换和 packet，判断是否需要写操作，带上一次备注，附图片/证据/环境/URL/构建，
按状态优先级排序（`insufficient-evidence`、`not-reproduced`、其他）。

## 写操作识别

需要写权限：新建/保存/提交；删除/停用/清空；导入/上传/执行/重跑；编辑/修改/写入；
批量操作。来源：packet 的 `interactionLogic.checks[].type`，或转换的动作/状态文字。
未授权写操作 -> `writeRequired: true`、`blocked-write-authorization`，绝不偷偷执行。

## 写回 observation

一次观察可以按 finding ID、页面或标题写回一组 finding。同时更新
`transition-review-ledger.json` 和 `ai-findings.json`，可选标注截图。
截图必须真实存在于产物目录，不能只写文件名。

## 门禁

`check_reproduction_gate.py --mode findings` 检查：每条 finding 有合法状态；
`confirmed` 有环境、URL、build/commit、步骤、预期、实际、证据；`static-proven` 有
`basis`；`blocked-*` 有原因；环境或写权限阻塞时退出非 0。非 0 表示 S8.5 只能标
`blocked` 或 `needs_user`，不能标 accepted。

## issue 资格

只有 `confirmed` 和 `static-proven` 可以进入人工确认和 issue。`not-reproduced`
保留在报告里，但不转 issue。`insufficient-evidence` 继续调查。`blocked-*` 先解决环境
或授权。

## 去重

检查已有 issue、复现上下文、具体控件或共享组件、以及是否由同一个修复任务解决。
相同修复对象复用一个 issue；根因或修复边界不同则分开。绝不只按标题/页面/规则合并。

## issue 最少内容

标题；页面和设备；复现步骤；预期；实际；环境和版本；账号角色和数据条件；
至少一张带位置标注的截图；源码位置；适用的 UX 规则；影响和修复建议。
引用图片必须能远程渲染，不能只在本地存在。

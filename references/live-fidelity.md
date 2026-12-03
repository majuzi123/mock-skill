# S6b 真实站校准与保真度

mock 状态要和真实站校准，才能还原真实数据和交互差异。

## 流程

1. 环境探测：URL、环境、身份、版本、功能开关、只读。
2. 只读采集：截图、可见文案摘要、DOM 摘要、关键网络响应摘要（绝不含隐藏凭证）、
   空/错误/无权限状态、行列数、状态标签、采集时间、构建、角色、数据条件。
3. 数据脱敏。
4. 对比 mock 与真实站。
5. 双轨对比：视觉差异和语义差异分开记录。
6. 签收：代表性不清或差异无法解释时写 `needs_user`。

默认只读。新建/编辑/删除/导入/执行/重跑/停止/重命名/绑定仓库/提交用例/发送消息/
创建 issue/改权限/改配置/发布，都必须先获得即时授权。

## `live-calibration.json`

```json
{
  "baseline": "<前端 commit>",
  "capturedAt": "2026-12-02T17:00:00+08:00",
  "pages": [{
    "page": "src/pages/Target/index",
    "liveUrl": "https://example.woa.com/#/target/list?value=DailyRegression",
    "capturedAt": "2026-12-02T17:00:00+08:00",
    "fixtureSource": "live",
    "sanitized": true,
    "dataFingerprint": "sha256:...",
    "counts": {"liveRows": 5, "localRows": 5, "liveColumns": 10, "localColumns": 10},
    "fidelity": {"structure": 1.0, "data": 0.92, "visual": 0.88},
    "evidence": ["preview/run/live-evidence/target-index.png"]
  }]
}
```

## 阈值

| 指标 | 阈值 | 含义 |
|---|---|---|
| structure | ≥ 0.95 | 骨架、区块、控件组、层级 |
| data | ≥ 0.85 | 行列、字段、状态标签、空语义 |
| visual | ≥ 0.80 | 颜色、字号、间距、图标、截断、溢出 |

分数必须能由截图、DOM、计数和状态摘要解释。

## 豁免

`fixtureSource: synthetic` 必须有合法 `waiver.reason`：`no-live-access`、
`sensitive-data`、`page-unreachable`、`state-not-reproducible`，并附证据
（截图、DOM 摘要、网络摘要、说明）。“拿不到”本身不算合法理由。

## synthetic 比例

范围内 `fixtureSource: synthetic` 的页面超过 20% 直接失败。豁免不能用来整体绕过校准。

## 门禁（`check_live_fidelity.py`）

1. 每个范围内页面都有记录；
2. `fixtureSource` 是 `live` 或 `synthetic`；
3. synthetic 有合法豁免和已存在证据；
4. live 有 URL、采集时间、`sanitized: true`、数据指纹；
5. live 有证据文件；
6. counts 存在；
7. 行数不一致是警告，要求解释；
8. 三项保真度都达标；
9. synthetic 比例 ≤ 20%。

写 `fidelity-report.json` 和 `fidelity.md`；非 0 退出会阻止 S3 验收。

## 差异分类

`source_exact`、`fixture_effect`、`live_only`、`mock_state_defect`、`live_defect`、
`insufficient_evidence`。

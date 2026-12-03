# S3 页面规格与 S3b 分支求值

每页一个文件：`preview/specs/<page>.json`。规格 Agent 把盘点 ID 分成三类：
可渲染（`covers`）、不可达（`blocked` + 合法原因）、缺数据
（`blocked` + `missing-data` + 字段 ID）。

规格 Agent 不写 CSS、不编文案、不截图。

## 完整示例

```json
{
  "page": "src/views/home",
  "mapping": false,
  "estimate": {"expected": {"main": 3, "edge": 1}, "axis": "业务类型",
               "coverage": "boundary", "dense": false, "risk": ""},
  "scenarios": [
    {"id": "正常态", "name": "正常态", "tier": "main", "device": "pc",
     "entry": "tab=all", "vars": {"merchantName": "示例商户"}, "extraAttrs": {},
     "cgi": {"GetHome": {"code": 0, "data": {"couponList": [{"id": 1, "name": "示例券"}]}}},
     "store": {}, "kv": {},
     "covers": ["src/views/home.vue:12:item.show"],
     "actions": [], "feeds": ["GetHomeResp.couponList"]},
    {"id": "空列表", "name": "空列表", "tier": "main", "device": "pc",
     "cgi": {"GetHome": {"code": 0, "data": {"couponList": []}}},
     "covers": ["src/views/home.vue:20:couponList.length"],
     "actions": [], "feeds": ["GetHomeResp.couponList"]},
    {"id": "排序展开", "name": "排序展开", "tier": "main", "device": "pc",
     "covers": ["src/views/home.vue:30:sortOpen"],
     "actions": [{"click": ".sort-btn"}], "feeds": []}
  ],
  "exits": [{"id": "src/views/home.vue:40:onHelp", "label": "帮助",
             "to": "https://help.example", "from": "src/views/home.vue:44"}],
  "resolved": [], "blocked": [], "sections": []
}
```

## 场景怎么拆

按用户可见差异排序：设备、后端字段、业务对象类型、对象状态、用户维度、异步结果、版本。
只有可见差异才拆。

可以合并：完全相同的画面、共享文案的枚举值、只出现 toast 的瞬时态、光标闪烁。
绝不合并：空数据 vs 有数据、默认态 vs 失败态、有权限 vs 无权限、弹窗开 vs 关、
布局/字段不同的业务类型、同一个错误模板但不同错误码文案。

## `tier`

- `main`：完整骨架、主对象的命名状态、空/满/溢出/角标、每个浮层控件一个代表态、
  每种不同 hover/focus/pressed 样式一个代表态、校验（空提交 + 每种格式一次）、
  页面职责就是报错时的错误页。
- `edge`：整页失败、多区块失败、罕见错误码、旧版本/仅特定身份可见的区块、其他语言、
  只有 spinner 的首屏、超长文案、跨字段校验。
- `lang`、`legacy`、无文案的 `transient` 永远算 `edge`。

## 场景数据

- `entry`：query 字符串；每条入边 query 至少有一个场景匹配。
- `vars`：页面语义数据（用语义名，不用内部 ID）。
- `extraAttrs`：只向下传的后端字段。
- `cgi`：按 endpoint 覆盖项目 mock；字段必须存在于契约。
- `store`：只放本场景需要的 key。
- `kv`：登录/偏好/开关用的客户端缓存 key。
- `now`：可选 ISO 时间；否则用固定默认值。
- `shotViewport`：浮层挂在 `body` 上时设为 true。

## 动作

`actions` 为空表示场景只靠入口数据渲染。允许的键：
`click`、`text`、`fill`+`value`、`type`+`value`、`hover`、`blur`、`eval`、`wait`。

定位优先级：稳定 test id、无障碍名称、稳定 CSS、可见文案。避免 `nth-child`，
除非没有稳定锚点，并写明原因。

`eval` 是等价构造，必须记录 `realPath`、`reasonNotFollowed`、`sameStateAs`。

## 断言

每个带动作的场景都需要一条 `ok: true` 的断言，证明该状态独有的特征：按钮文案变化、
仅该状态出现的区块、只读字段、弹窗根节点、空列表、错误提示、选中页签。
绝不写“页面仍然存在”。

```json
{"page": "src/views/home",
 "scenes": [{"id": "空列表", "ok": true,
             "evidence": "列表区域显示空态插画和「暂无数据」，加载态已消失"}]}
```

## exits / resolved / blocked

- `exits`：每个 `external` 点击一条；`to` 来自常量或字段名；`from` 是文件:行号。
- `resolved`：关闭 `unrecognized` 点击；verdict 只能是 `route | external | overlay |
  native | noop | data-onClick | custom-event`；证据必须是真实文件:行号。
- `blocked`：有 `branchId` 或 `fieldId`、`reason`、`evidence`。原因：
  `native-ui`、`dead-branch`、`needs-runtime-measure`、`missing-data`、`version-only`。

求值为 `always-true`/`always-false` 的分支，仍要为缺失的对立项写阻断说明。

## 预估

`expected.main`、`expected.edge`、`axis`、`coverage`（`full | boundary | pairwise`）、
`dense`、`risk`。`coverage: boundary` 是组合覆盖，不是 tier 的 `edge`。

## 多语言、旧版本与瞬时态

其他语言用 `--en` 后缀、`lang`、`tier: edge`。两端都查时设备后缀放最后：
`正常态--en--pc`。硬编码文案或后端本地化文案不生成语言场景。
旧版本场景设 `legacy: true`、`tier: edge`。灰度开关写进 `blocked`。
瞬时态值得截图时可设 `transient: true`。

## S3b

分支求值只读 specs 和模板，绝不修改。`always-true`/`always-false` 只描述当前场景集，
不代表全局不可达。不支持的表达式写 `unverified`，不能猜。规格变化后必须重跑。

# S6 渲染、快照与 PNG

S6 做四件不能互相替代的检查：能跑、状态对、断言过、离线可开。

## 单个场景的顺序

1. 读 `00-scope.json`、`01-env.json`、`specs/<page>.json`、`sources/<page>.json`。
2. 确认设备、视口、DPR、挂载点。
3. 启动浏览器上下文。
4. 先装入口主接口 mock，再装重试/全局错误接口，最后装字典/校验接口。
5. 带 `entry`/query 打开真实页面 URL。
6. 注入 `store`、`kv`、`vars`、`extraAttrs`。
7. 固定时钟、语言、时区；减少动画。
8. 等字体、主接口、页面稳定。
9. 执行 spec 动作。
10. 断言该状态独有特征。
11. 收集新出现的校验提示和全局消息。
12. 序列化 DOM、样式、图片、字体、SVG sprite。
13. 运行 `normalize-snapshot`。
14. 在固定视口重开快照，确认挂载点非空。
15. 运行 `shot.js` 出 PNG。
16. 写 `assertions/<page>.json`。
17. 有字段映射时写 `roundtrip/<page>.json`。
18. 任何失败都删除该场景 PNG 和 HTML，绝不写 `ok: true`。

“真实页面 URL”指本地开发服务或本地生产构建，绝不是测试站或正式站。线上站只用于
只读校准和复现。

## mock 五个位置

1. 项目 mock 开关/测试数据入口（最稳定）。
2. 浏览器请求拦截（最常用）。
3. 页面状态注入（store/kv/启动参数）。
4. 由 OpenAPI 生成的契约夹具。
5. 临时源码注入（仅本地，必须可回滚）。

绝不为了单个场景改业务源码。绝不用假 DOM 替换真实组件。

## 拦截顺序

入口主接口 -> 重试/全局错误接口 -> 字典/枚举/权限/配置 -> 校验/异步检查/详情接口。
按 path、method、query、关键请求字段、调用顺序/次数匹配。

```json
{"endpoint": "GetOrderList", "method": "POST",
 "match": {"path": "/api/order/list"}, "status": 200,
 "body": {"code": 0, "data": {"total": 0, "items": []}},
 "delayMs": 0, "headers": {"content-type": "application/json"}}
```

## 动作

点击前等可见/可点击。填写后触发 `input` 和 `change`。组件拒绝 `fill` 时用逐字输入。
序列化 hover-only 层前先 hover。纯 CSS `:hover` 要把计算样式写回元素。
blur 触发校验时先 blur。透明文件输入在冻结样式前禁用 pointer events。
挂在 `body` 上的浮层用 `shotViewport`，并把控件滚动到中心以上。

等价构造要记录 `realPath`、`reasonNotFollowed`、`sameStateAs`。

## 序列化

自包含 HTML：
- 内联全部 CSS；
- 图片内联或转 data URL；
- 只内联本页请求到的字体分片，保留未使用的 `@font-face` 回退；
- 抓取前把相对 URL 解析成绝对 URL；
- 不留 `http`、协议相对、站点相对 URL；
- 删除 `script`；
- 把表单 `value`/`checked`/`selected` 写回 HTML 属性；
- 每个 `img` 都要有像素宽高；
- 保留带 `<use>` 的 SVG sprite；
- 组件库把 sprite 追加到 `body` 时，复制整个 sprite 或用到的 symbol；
- 每个 `<use>` 都必须解析到同文件里的 `id`；
- 保留页面加到 `body` 的 class；外部公共 CSS 写进 `ownership.note`。

## 规范化

出 PNG 前：按布局数据作用域还原被提升到 `body` 的框架布局节点；修复放进普通 `<div>`
的 `<li>`/`<tr>`；还原被提升的页头操作；移除 favicon；把外部 `href` 改成离线占位；
给图片补显式宽高。重跑时 `moved`、`lists`、`header`、`images` 必须为 0 且稳定。
记录缺口，绝不靠裁剪掩盖白屏。

## PNG

`render.js` 只打开已存在的快照，在声明的视口截图。它不构造页面，也不执行动作。

检查：快照存在；视口匹配设备；宽高/dpr 为正；挂载点非空；没有回退到宋体；
没有零宽图片；没有未捕获异常；前后布局稳定。

文件：
- `preview/pages/<页键>--<场景ID>.png`
- 非默认语言：`preview/pages/i18n/<页键>--<场景ID>.png`
- 快照同名，后缀 `.html`。

## 停手条件

出现以下情况时删除该场景 PNG 和 HTML，且绝不写 `ok: true`：文案没有 `from`；
独有特征缺失；实际字体是宋体；`script` 还在；仍有未内联资源；`<use>` 未解析；
图标没有尺寸；视口未声明；未捕获异常；图片/字体/样式加载失败；挂载点为空。

## 当前实现边界

`tools/render-scene.js` 已实际执行：

- 读取 `scene.cgi` + `preview/mocks/endpoints.json`，用 `page.route` 拦截；
- 注入 `vars/store/kv/extraAttrs`，带 `entry` 打开本地真实路由；
- 执行 `click/text/fill/type/hover/blur/eval/wait`；
- 执行 `textContains/textMissing/selectorExists/selectorText` 断言；
- 主流场景检查 `sources/<page>.json`：缺记录、缺 `from`、界面文字没有对应来源都会失败；
- 内联 CSS/图片，删除 `script`，补 `img` 宽高；
- 调用 `normalize-snapshot.js` 并二次规范化校验稳定性，把两轮统计写入报告；
- 序列化后自检 `script`、外链、`css-url`、`<use>` 和 `img` 宽高；
- 用 MutationObserver 收集动作后新增的校验/全局提示，写入 `prompts`；
- 有动作的场景写 `preview/run/assertions/<page>.json`；
- 失败时删除该场景刚写出的 PNG 和 HTML。

仍需 Agent/项目补：

- 字段翻译往返 `preview/run/roundtrip/<page>.json`；`spec.mapping=true` 时 `gate.js audit` 会拒绝缺失或 `ok!=true`。
- 纯 CSS `:hover` 的计算样式写回；当前只保证 hover 后进入 DOM 的浮层。
- `body` 浮层的专用 `shotViewport` 滚动策略；当前默认截取声明视口。
- 字体只做了 url() 全量内联，没有按 unicode-range 精细裁到本页实际分片；组件库 sprite 归位等复杂结构仍需项目 adapter。

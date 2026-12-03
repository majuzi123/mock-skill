# S2 源码盘点

## 扫描器共同契约

每个扫描器（Python、Node、TS API、Babel 均可）必须：
- 读取 `JSON_OUT`，把结构化 JSON 写到该路径；没有时向标准输出打印人读摘要；
- 顶层有 `scanner` 字段，保存命令原文；
- 不读也不写 `00-scope.json`；
- 不写时间戳、绝对路径、随机值；
- 重跑输出逐字一致；
- 数组按 ID 码点排序；
- 判断不了的事实保留为 `unrecognized`/未解析，不能猜。

盘点 Agent 只报代码里存在的事实，不决定出不出图。

## `routes.json`

```json
{"scanner": "node preview/tmp/routes.js",
 "routes": [{"id": "src/router/index.ts:12:src/views/home",
             "page": "src/views/home", "route": "/home",
             "evidence": "src/router/index.ts:12"}]}
```

- 页面 ID 是 specs、scope、跳转边共用的单位。
- 同一个视图的多个 URL 仍是一个页面。
- 要解析动态导入、别名、`@/views`。
- 服务端渲染、且本仓不存在的 URL 不算页面。
- 只有路由为空时才回退到 `src/pages/*.vue`。

## `branches.json`

必须覆盖 `v-if`、`v-else-if`、`v-else`、`v-show`、JSX `&&`、三元表达式、条件渲染函数、
列表项开关、组件内部条件、设备/断点条件、后端字段条件、用户维度（白名单、灰度、
权限、身份）、入口参数、异步校验、语言、错误码、旧版本形态。

```json
{"scanner": "node preview/tmp/branches.js",
 "branches": [{"id": "src/views/home.vue:12:item.show",
               "page": "src/views/home", "file": "src/views/home.vue",
               "line": 12, "expr": "item.show"}]}
```

ID 格式 `<文件>:<行号>:<表达式>`，表达式去首尾空白。`else` 单独一行，表达式为空。
ID 一旦产出就不再变化。

## `clickmap.json`

允许的 `kind`：`route | external | overlay | native | data-onClick | custom-event |
unrecognized | noop`。

```json
{"scanner": "node preview/tmp/clickmap.js",
 "items": [{"id": "src/views/home.vue:40:onHelp", "page": "src/views/home",
            "kind": "external", "handler": "onHelp", "label": "帮助",
            "file": "src/views/home.vue", "line": 40,
            "effects": ["打开帮助中心"], "targets": ["https://help.example"]}]}
```

- 判定外链前，先追地址到常量或接口字段。
- 追不到的目标写 `unrecognized`，不能猜。
- 浮层控件（下拉、日期、上传、自动补全、提示）至少各一行，除非页面没有。
- 文件选择是 `native`，不是 `overlay`。
- 只负责关闭的动作可以单独一行。

## `navgraph.json`

```json
{"scanner": "node preview/tmp/navgraph.js",
 "edges": [{"id": "src/views/home->src/views/detail?tab=all",
            "from": "src/views/home", "to": "src/views/detail",
            "query": "tab=all", "evidence": ["src/views/home.vue:88"]}]}
```

必须覆盖：变量里的目标（先收集文件级 `pages/x/y` 字面量）、非路由跳转（`location`、
`window.open`、宿主打开）、helper 调用闭包、共享模块里的逻辑（按 import 归属）、
花括号配平的函数体（跳过参数/返回类型里的花括号）。向导下一步、页签/query 变化都算边。
外站目标留在 `clickmap`，不进这里。

## `fields.json`

只记录页面代码真正读取的字段。

```json
{"scanner": "node preview/tmp/fields.js",
 "fields": [{"id": "GetHomeResp.couponList", "page": "src/views/home",
             "referenced": true, "source": "api:GetHomeResp.couponList",
             "evidence": ["src/views/home.vue:56"]}]}
```

- 优先用返回类型注解；没有时把 interface 名映射到响应 message。
- 不能对契约字段名做全文匹配（`key`、`model` 会误报）。
- 只做存在性判断（`v-if`）也算，因为它影响状态。

## `branch-eval.json`

在所有 specs 存在后运行，使用每页场景数据（`entry`、`vars`、`extraAttrs`、`cgi`、
`store`、`kv`）。

```json
{"scanner": "node preview/tmp/branch-eval.js",
 "results": [{"id": "src/views/home.vue:12:item.show", "status": "flipped"}]}
```

状态：`flipped`、`always-true`、`always-false`、`unverified`。必须精确覆盖
`branches.json` 里的分支 ID。`always-true`/`always-false` 只描述当前场景集，
不代表全局不可达。

## 起步器与项目扫描器

`preview_scanner.py` 是起步器：简单路由、`v-if`/`v-else-if`/`v-show`、`@click`/`href`。
`navgraph` 和 `fields` 返回空。`npm run`/`python3` 命令要同时写进产物 `scanner` 字段
和 `00-scope.json.rescan`。

## 门禁

- 五份 JSON 存在，且每份都有非空 `scanner`；
- `routes.page` 等于 `pages` + `excluded`；
- 同一文件内 ID 唯一；
- `navgraph.from/to` 都是已知页面；
- `branch-eval` 覆盖全部分支；
- 重跑输出与磁盘 JSON 一致。

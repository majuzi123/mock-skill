# S0 锁范围

## 先问清楚什么

1. 查哪个业务场景，范围边界是什么？
2. 前端仓路径、分支、commit。
3. 测试站 URL、登录方式、可用权限。
4. 运行模式：`poc | review | fix | full | baseline | increment`。
5. 目标设备：PC、手机，还是两端。
6. 是否允许真实站写操作；默认只读。
7. issue 和证据图提交到哪里。
8. 交付目录和开发机工作目录。

能从工作区发现的不要追问；只有会阻塞阶段的信息才问人。

## `00-scope.json`

```json
{
  "projectRoot": "/abs/frontend",
  "device": "pc",
  "viewports": {"pc": {"width": 1440, "height": 900, "dpr": 1}},
  "pages": ["src/views/home"],
  "excluded": [{"page": "src/views/help", "reason": "不属于本流程", "boundary": false}],
  "ownership": {"mount": "#app", "note": "页头页脚由服务端注入"},
  "evidenceRoots": {"backend": "/abs/backend"},
  "version": "latest",
  "pageKeys": {"src/views/home": "home", "src/views/help": "help"},
  "defaultLang": "zh_CN",
  "diagrams": {"asked": false, "edge": false, "flow": false, "sitemap": false},
  "rescan": {
    "routes": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py routes",
    "branches": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py branches",
    "clickmap": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py clickmap",
    "navgraph": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py navgraph",
    "fields": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py fields",
    "branchEval": "PROJECT_ROOT=/abs/frontend python3 preview/tmp/preview_scanner.py branch-eval"
  }
}
```

## 字段规则

- `device`：`pc | mobile | both`。由 meta viewport、真实断点、UA 分支、移动路由、
  设备专用组件决定，绝不按截图机屏幕宽度决定。判断不了就停下来问人。
- `viewports`：宽、高、dpr 都必须是正整数，只包含本次覆盖的端。
- `pages` + `excluded.page` 必须等于 `routes.json` 的完整页面集合，且不重叠。
- `excluded` 每项必须有非空 `reason`；只有用户明确声明该页属于其他流程时才写
  `boundary: true`。
- `ownership.mount` 和 `ownership.note` 必须非空。
- `pageKeys` 覆盖每个页面，不能碰撞。
- `rescan` 六条命令齐全，原文来自各产物 `scanner` 字段。

## 页键算法

不能直接取文件名。算法见 `scripts/_lib.py:compute_page_keys`：

1. 去掉所有页面共有的前导段。
2. 如果末两段同名，只保留一层。
3. 默认深度 1。
4. 如果最后一段是 `index|page|view|main`，深度从 2 开始。
5. 按当前深度分组；出现重名就把冲突组里每个页面的深度加一，直到唯一。
6. 用 `-` 连接，只保留安全字符。

## evidenceRoots

项目根以外的源码、后端或文案仓必须先登记：

```json
{"evidenceRoots": {"backend": "/abs/backend"}}
```

溯源里用 `@backend/src/api.ts:32` 指向外部仓库。`gate.js` 会检查：
- `evidenceRoots` 里有该名字；
- 路径存在且是文件；
- 行号不越界；
- 路径不含 `..`。

## 确定性要求

- 同样输入跑两次，输出逐字相同。
- 数组按 ID 码点升序排列，不用 `localeCompare`。
- 不写时间戳、绝对路径、随机数、临时目录名。
- 同一个 ID 不因重跑而变化。
- 扫描命令原文写进 `scanner` 字段。
- 重扫命令写进 `00-scope.json.rescan`，最终审计会重跑并逐项对比。

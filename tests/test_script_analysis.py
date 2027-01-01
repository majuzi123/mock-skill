"""Script analysis on the syntax tree (tools/script-ast.js, tools/block-graph.js, tools/flow-links.js).

Each test writes a tiny Vue project and asks the tools what they conclude. The cases are the ones that the earlier
text-based analysis got wrong on projects it had not been written for.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
DEFAULT_MODULES = Path(__file__).resolve().parents[2] / "demo-app/preview/tmp/node_modules"


def node_env() -> dict[str, str] | None:
    """Environment in which node finds the parser packages, or None when they are not installed."""
    if not shutil.which("node"):
        return None
    env = dict(os.environ)
    if "NODE_PATH" not in env and DEFAULT_MODULES.is_dir():
        env["NODE_PATH"] = str(DEFAULT_MODULES)
    check = "require.resolve('@babel/traverse');require.resolve('@babel/parser');require.resolve('@vue/compiler-sfc')"
    ok = subprocess.run(["node", "-e", check], env=env, cwd=str(TOOLS), capture_output=True).returncode == 0
    return env if ok else None


ENV = node_env()
pytestmark = pytest.mark.skipif(ENV is None, reason="node or the parser packages are not installed")


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def effects(root: Path, file: str, expression: str) -> dict:
    """What the handler `expression`, written in the template of `file`, can change."""
    script = """
const { createProject } = require('./script-ast');
const p = createProject(process.argv[1]);
const e = p.effects(process.argv[2], p.expressionEffects(process.argv[3]));
console.log(JSON.stringify({ assigned: [...e.assigned].sort(), passed: [...e.passed].sort(), files: [...new Set(e.ranges.map((r) => r.file))].sort(), bases: [...e.bases].sort(), loose: e.loose }));
"""
    proc = subprocess.run(["node", "-e", script, str(root), file, expression], env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_origin_includes_template_v_model_as_an_assignment(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <el-checkbox
    v-model="showReviewer"
    @change="refresh"
  >
    reviewer
  </el-checkbox>
  <el-table-column v-if="showReviewer" label="Reviewer" />
</template>
<script>
export default { data() { return { showReviewer: false } } }
</script>
"""})
    script = """
const { originOf } = require('./origin');
console.log(JSON.stringify(originOf(process.argv[1], 'src/views/a.vue', ['showReviewer'], { vueFiles: [] })));
"""
    proc = subprocess.run(["node", "-e", script, str(tmp_path)], env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    origin = json.loads(proc.stdout)
    binding = next(item for item in origin if "v-model" in item["why"])
    assert 'v-model="showReviewer"' in binding["code"]
    assert "reviewer" in binding["code"]


def predicted(root: Path, file: str, units: list[dict]) -> dict[int, list[str]]:
    """Blocks that block-graph.js predicts for each button of `file`, keyed by the line of the button."""
    script = """
const { buildPage } = require('./block-graph');
const units = JSON.parse(process.argv[3]);
const page = buildPage(process.argv[1], '/p', process.argv[2], units, { units, buttons: [], selections: [], tabs: [] });
console.log(JSON.stringify(Object.fromEntries(page.buttons.map((b) => [b.line, b.predicted]))));
"""
    proc = subprocess.run(["node", "-e", script, str(root), file, json.dumps(units)], env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return {int(k): v for k, v in json.loads(proc.stdout).items()}


def unit(uid: str, file: str, line: int, condition: str, kind: str = "branch", end: int | None = None) -> dict:
    return {"id": uid, "kind": kind, "file": file, "line": line, "endLine": end or line, "tag": "div", "condition": condition,
            "text": "", "parent": None, "observable": "marker"}


# ---- scope --------------------------------------------------------------------------------------------------


def test_local_variable_is_not_a_component_variable(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template><button @click="load">Load</button></template>
<script setup>
import { ref } from 'vue'
const list = ref([])
const load = async () => {
  let data = { ID: 0 }
  data.ID = 1
  list.value = [data]
}
</script>
"""})
    assert effects(tmp_path, "src/views/a.vue", "load")["assigned"] == ["list"]


def test_block_scope_and_shadowing_follow_the_language(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template><button @click="run">Run</button></template>
<script setup>
import { ref } from 'vue'
const visible = ref(false)
const count = ref(0)
function run(flag) {
  visible.value = true
  if (flag) {
    const count = { value: 0 }
    count.value = 5
  }
}
</script>
"""})
    # the outer write counts although a block of the same function declares another `count`; that inner one does not
    assert effects(tmp_path, "src/views/a.vue", "run")["assigned"] == ["visible"]


def test_alias_and_this_are_followed_to_the_original(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template><button @click="open">Open</button></template>
<script>
export default {
  data() { return { dialog: { visible: false }, show: false } },
  methods: {
    open() {
      const d = this.dialog
      d.visible = true
      const vm = this
      vm.show = true
    },
  },
}
</script>
"""})
    assert effects(tmp_path, "src/views/a.vue", "open")["assigned"] == ["dialog.visible", "show"]


def test_member_of_a_parameter_is_mapped_to_what_the_template_passes(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template><button @click="publish(scope.row, 'x')">Publish</button></template>
<script setup>
function publish(row, status) {
  row.status = status
  row = null
}
</script>
"""})
    got = effects(tmp_path, "src/views/a.vue", "publish(scope.row, 'x')")
    assert got["passed"] == ["scope.row.status"]
    assert got["assigned"] == []


# ---- calls resolved through bindings -------------------------------------------------------------------------


COMPOSABLE = {
    "src/hooks/index.ts": "export * from './useDialog'\n",
    "src/hooks/useDialog.ts": """import { ref } from 'vue'
export function useDialog() {
  return useDialogImpl()
}
function useDialogImpl() {
  const visible = ref(false)
  const show = () => { visible.value = true }
  function open() { return 1 }
  return { visible, open: show }
}
""",
    "src/views/a.vue": """<template><button @click="open">Open</button><button @click="formRef.open()">Other</button></template>
<script setup lang="ts">
import { useDialog } from '@/hooks'
const { visible, open } = useDialog()
const formRef = ref()
</script>
""",
}


def test_destructured_result_follows_the_return_of_the_composable(tmp_path: Path) -> None:
    write(tmp_path, COMPOSABLE)
    got = effects(tmp_path, "src/views/a.vue", "open")
    # `open` is what useDialogImpl returns under that key (the arrow `show`), not the inner function that happens to be called open
    assert got["assigned"] == ["visible"]
    assert got["files"] == ["src/hooks/useDialog.ts"]
    assert got["loose"] is False


def test_method_of_another_object_is_not_a_local_function(tmp_path: Path) -> None:
    write(tmp_path, COMPOSABLE)
    got = effects(tmp_path, "src/views/a.vue", "formRef.open()")
    assert got["assigned"] == [] and got["files"] == []


def test_options_api_methods_and_setup_names_are_found(tmp_path: Path) -> None:
    write(tmp_path, {
        "src/hooks/useForm.js": "export function useForm() {\n  function submit() { state.sent = true }\n  return { submit }\n}\n",
        "src/views/a.vue": """<template><button @click="handleError">A</button><button @click="submit">B</button></template>
<script>
import { useForm } from '../hooks/useForm'
  export default {
        methods: {
              handleError() { this.show = true },
        },
        setup() {
          const { submit } = useForm()
          return { submit }
        },
  }
</script>
"""})
    assert effects(tmp_path, "src/views/a.vue", "handleError")["assigned"] == ["show"]
    assert effects(tmp_path, "src/views/a.vue", "submit")["assigned"] == ["state.sent"]


# ---- prediction of blocks ------------------------------------------------------------------------------------


def test_prediction_respects_template_scope(tmp_path: Path) -> None:
    file = "src/views/a.vue"
    write(tmp_path, {file: """<template>
  <button @click="toggle">Toggle</button>
  <el-dialog v-model="open"><span>x</span></el-dialog>
  <div v-if="mode === 'a'">A</div>
  <div v-else>B</div>
  <ul><li v-for="data in rows" :key="data.id"><i v-if="data.ID > 0">i</i></li></ul>
  <button @click="reload">Reload</button>
</template>
<script setup>
import { ref } from 'vue'
const open = ref(false)
const mode = ref('a')
const data = ref({ ID: 0 })
const rows = ref([])
function toggle() {
  let el = document.body
  el = el.parentElement
  mode.value = 'b'
}
function reload() { data.value = { ID: 1 } }
</script>
"""})
    units = [
        unit("u1", file, 3, '<el-dialog visible="open">', kind="overlay"),
        unit("u2", file, 4, "v-if=\"mode === 'a'\""),
        unit("u3", file, 5, "v-else"),
        unit("u4", file, 6, 'v-if="data.ID > 0"'),
    ]
    got = predicted(tmp_path, file, units)
    # `el` is a local variable, not the dialog tag; v-else follows the condition of its v-if
    assert got[2] == ["u2", "u3"]
    # the `data` of the loop is a template variable: writing the component variable `data` does not concern it
    assert got[7] == []


# ---- field links ---------------------------------------------------------------------------------------------


def flow_links(root: Path) -> dict:
    graph = root / "graph.json"
    vues = sorted(str(f.relative_to(root)) for f in (root / "src").rglob("*.vue"))
    graph.write_text(json.dumps({"components": {f: {"file": f, "kind": "vue", "pages": [], "uses": [], "decisions": [], "units": []} for f in vues}}), encoding="utf-8")
    out = root / "flow.json"
    proc = subprocess.run(["node", "flow-links.js", "--root", str(root), "--graph", str(graph), "--out", str(out)],
                          env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(out.read_text(encoding="utf-8"))["links"]


def test_api_function_handed_to_a_composable(tmp_path: Path) -> None:
    write(tmp_path, {
        "src/utils/request.ts": "export default function request(config) { return fetch(config.url) }\n",
        "src/api/role.ts": """import request from '@/utils/request'
const ROLE_BASE_URL = '/api/v1/roles'
const RoleAPI = {
  getPage(params) { return request({ url: ROLE_BASE_URL, method: 'get', params }) },
  getForm(id) { return request({ url: `${ROLE_BASE_URL}/${id}/form`, method: 'get' }) },
}
export default RoleAPI
""",
        "src/composables/index.ts": "export * from './usePageTable'\n",
        "src/composables/usePageTable.ts": """import { ref } from 'vue'
export function usePageTable(options) {
  const { request } = options
  const list = ref([])
  const total = ref(0)
  async function fetchData() {
    const data = await request({ pageNum: 1 })
    list.value = data.list
    total.value = data.total
  }
  return { list, total, fetchData }
}
""",
        "src/views/role.vue": """<template><el-table :data="roleList" /></template>
<script setup lang="ts">
import RoleAPI from '@/api/role'
import { usePageTable } from '@/composables'
const { list: roleList, total } = usePageTable({ initialParams: {}, request: RoleAPI.getPage })
</script>
""",
        "src/views/other.vue": """<template><div /></template>
<script setup lang="ts">
import { usePageTable } from '@/composables'
const { list } = usePageTable({ request: (p) => Promise.resolve(p) })
</script>
"""})
    links = flow_links(tmp_path)
    page = {(l["target"], l["endpoint"], l["path"]) for l in links.get("src/views/role.vue", [])}
    assert ("roleList", "GET /api/v1/roles", "list") in page
    assert ("total", "GET /api/v1/roles", "total") in page
    # the composable itself has no endpoint of its own, and a caller that passes no API function gets no link
    assert "src/composables/usePageTable.ts" not in links
    assert "src/views/other.vue" not in links


def test_two_variables_of_the_same_name_in_one_function_stay_apart(tmp_path: Path) -> None:
    write(tmp_path, {
        "src/utils/request.ts": "export default function request(config) { return fetch(config.url) }\n",
        "src/api/notice.ts": """import request from '@/utils/request'
export function getUserOptions() { return request({ url: '/api/v1/users/options', method: 'get' }) }
export function getForm(id) { return request({ url: `/api/v1/notices/${id}/form`, method: 'get' }) }
""",
        "src/views/notice.vue": """<template><div /></template>
<script setup lang="ts">
import { getUserOptions, getForm } from '@/api/notice'
const userOptions = ref([])
const form = ref({})
async function openDialog(id) {
  void getUserOptions().then((data) => {
    userOptions.value = data
  })
  if (id) {
    const data = await getForm(id)
    form.value = data
  }
}
</script>
"""})
    got = {(l["target"], l["endpoint"]) for l in flow_links(tmp_path).get("src/views/notice.vue", [])}
    # the `data` of the callback and the `data` declared further down are different variables
    assert got == {("userOptions", "GET /api/v1/users/options"), ("form", "GET /api/v1/notices/{}/form")}


REQUEST = {"src/utils/http.ts": "export default { get(url, params) { return fetch(url) }, post(url, data) { return fetch(url) } }\n"}


def test_url_built_from_a_constant_of_another_file(tmp_path: Path) -> None:
    write(tmp_path, {
        **REQUEST,
        "src/api/port.ts": "export const PORT1 = '/geeker'\n",
        "src/api/user.ts": """import http from '@/utils/http'
import { PORT1 } from './port'
export const getUserList = (params) => http.post(PORT1 + `/user/list`, params)
export const getUser = (id) => http.get(UNKNOWN + '/user/detail', { id })
""",
        "src/views/a.vue": """<template><div /></template>
<script setup lang="ts">
import { getUserList, getUser } from '@/api/user'
const rows = ref([])
const one = ref({})
async function load() { const res = await getUserList({}); rows.value = res.data.list }
async function show(id) { const res = await getUser(id); one.value = res.data }
</script>
"""})
    got = {(l["target"], l["endpoint"], l["path"]) for l in flow_links(tmp_path).get("src/views/a.vue", [])}
    assert ("rows", "POST /geeker/user/list", "data.list") in got
    # a prefix that is not a constant stays open
    assert ("one", "GET {}/user/detail", "data") in got


def test_api_function_handed_to_a_table_component(tmp_path: Path) -> None:
    write(tmp_path, {
        **REQUEST,
        "src/api/user.ts": "import http from '@/utils/http'\nexport const getUserList = (params) => http.post('/user/list', params)\n",
        "src/hooks/useTable.ts": """import { reactive, toRefs } from 'vue'
export const useTable = (api, initParam = {}) => {
  const state = reactive({ tableData: [], total: 0 })
  const getTableList = async () => {
    const { data } = await api({ ...initParam })
    state.tableData = data.list
    state.total = data.total
  }
  return { ...toRefs(state), getTableList }
}
""",
        "src/components/ProTable/index.vue": """<template><el-table :data="tableData" /></template>
<script setup lang="ts">
import { useTable } from '@/hooks/useTable'
const props = withDefaults(defineProps<{ columns: any[]; requestApi?: (params: any) => Promise<any> }>(), { columns: () => [] })
const { tableData, getTableList } = useTable(props.requestApi, {})
</script>
""",
        "src/views/users.vue": """<template>
  <ProTable :columns="columns" :request-api="getUserList" />
  <ProTable :columns="columns" :request-api="somethingElse" />
</template>
<script setup lang="ts">
import ProTable from '@/components/ProTable/index.vue'
import { getUserList } from '@/api/user'
const columns = [{ prop: 'username', label: 'Name' }]
const somethingElse = () => Promise.resolve([])
</script>
"""})
    links = flow_links(tmp_path)
    got = {(l["target"], l["endpoint"], l["path"]) for l in links.get("src/views/users.vue", [])}
    # the rows are the part of the response that the component's hook keeps as its table data
    assert ("getUserList", "POST /user/list", "data.list") in got
    assert not any(t == "somethingElse" for t, _, _ in got)
    # neither the hook nor the component has an endpoint of its own
    assert "src/hooks/useTable.ts" not in links and "src/components/ProTable/index.vue" not in links


def test_hand_over_through_an_intermediate_function(tmp_path: Path) -> None:
    write(tmp_path, {
        **REQUEST,
        "src/api/user.ts": "import http from '@/utils/http'\nexport function fetchUsers(params) { return http.get('/api/user/list', params) }\n",
        "src/hooks/useTable.ts": """import { ref } from 'vue'
export function useTable(config) {
  return useTableImpl(config)
}
function useTableImpl(config) {
  const { core: { apiFn } } = config
  const data = ref([])
  const fetchData = async () => {
    const response = await apiFn({})
    data.value = response.records
  }
  return { data, fetchData }
}
""",
        "src/views/users.vue": """<template><ArtTable :data="data" /></template>
<script setup lang="ts">
import { useTable } from '@/hooks/useTable'
import { fetchUsers } from '@/api/user'
const { data } = useTable({ core: { apiFn: fetchUsers, apiParams: {} } })
</script>
"""})
    got = {(l["target"], l["endpoint"], l["path"]) for l in flow_links(tmp_path).get("src/views/users.vue", [])}
    assert ("data", "GET /api/user/list", "records") in got


# ---- conditions of an edge (guards) ---------------------------------------------------------------------------


def graph(root: Path, file: str, units: list[dict], api: dict | None = None, seeds: dict | None = None, baseline: list[str] | None = None) -> dict:
    """The buttons of `file` with their edges, and the click paths of level 1, as block-graph.js builds them."""
    script = """
const { buildPage, nextLevel } = require('./block-graph');
const [root, file, units, api, seeds, baseline] = [process.argv[1], process.argv[2], JSON.parse(process.argv[3]), JSON.parse(process.argv[4]), JSON.parse(process.argv[5]), JSON.parse(process.argv[6])];
const page = buildPage(root, '/p', file, units, { units, buttons: [], selections: [{ file, line: 1 }], tabs: [] }, { api }, seeds);
page.baseline = baseline;
const paths = nextLevel(page, units, 50, 4, false);
console.log(JSON.stringify({ buttons: Object.fromEntries(page.buttons.map((b) => [b.line, { edges: b.edges, dropped: b.dropped, opaque: b.opaque }])), paths: paths.map((p) => ({ line: page.buttons.find((b) => b.id === p.button).line, labels: p.labels, actions: p.actions.length, respond: p.respond, change: p.change })), skipped: Object.keys(page.skipped).map((id) => page.buttons.find((b) => b.id === id).line) }));
"""
    proc = subprocess.run(["node", "-e", script, str(root), file, json.dumps(units), json.dumps(api or {}), json.dumps(seeds or {}), json.dumps(baseline or [])],
                          env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def edge(got: dict, line: int, block: str) -> dict:
    found = [e for e in got["buttons"][str(line)]["edges"] if e["block"] == block]
    assert found, f"no edge from the button of line {line} to {block}: {got['buttons'][str(line)]}"
    return found[0]


DELETE_PAGE = {
    "src/api/user.ts": """import request from '@/utils/request'
const UserAPI = {
  remove(ids: string) { return request({ url: `/api/users/${ids}`, method: 'delete' }) },
}
export default UserAPI
""",
    "src/utils/request.ts": "export default function request(o: any) { return fetch(o.url) }\n",
    "src/views/a.vue": """<template>
  <div>
    <el-button :disabled="!hasSelection" @click="handleDelete()">Delete selected</el-button>
    <el-table :data="list" @selection-change="onSelect">
      <el-table-column type="selection" />
      <el-table-column>
        <template #default="scope">
          <el-button @click="handleDelete(scope.row.id)">Delete</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>
<script setup lang="ts">
import { ref, computed } from 'vue'
import UserAPI from '@/api/user'
const list = ref([])
const selectedIds = ref<string[]>([])
const hasSelection = computed(() => selectedIds.value.length > 0)
function onSelect(rows: any[]) { selectedIds.value = rows.map((r) => r.id) }
async function handleDelete(id?: string) {
  const ids = id ?? selectedIds.value.join(',')
  if (!ids) {
    ElMessage.warning('Tick a row first')
    return
  }
  try {
    await ElMessageBox.confirm('Delete the selected users?')
  } catch {
    ElMessage.info('Cancelled')
    return
  }
  try {
    await UserAPI.remove(ids)
    ElMessage.success('Deleted')
  } catch (e) {
    ElMessage.error('Delete failed')
  }
}
</script>
""",
}
DELETE_UNITS = [
    unit("warn", "src/views/a.vue", 24, "ElMessage.warning(...)", "message"),
    unit("ask", "src/views/a.vue", 28, "ElMessageBox.confirm(...)", "message"),
    unit("cancelled", "src/views/a.vue", 30, "ElMessage.info(...)", "message"),
    unit("deleted", "src/views/a.vue", 35, "ElMessage.success(...)", "message"),
    unit("failed", "src/views/a.vue", 37, "ElMessage.error(...)", "message"),
]
DELETE_API = {"src/api/user.ts": {"remove": "DELETE /api/users/{}"}}
SEEDS = {"GET /api/users": {"status": 200, "body": {"code": "00000", "data": {"list": []}, "msg": "ok"}}}


def test_conditions_between_click_and_message_are_read_from_the_handler(tmp_path: Path) -> None:
    write(tmp_path, DELETE_PAGE)
    got = graph(tmp_path, "src/views/a.vue", DELETE_UNITS, DELETE_API, SEEDS)
    row = 8
    # the row button passes the id: the confirmation box needs nothing, the two answers need one more click each
    assert edge(got, row, "ask")["class"] == "certain"
    assert edge(got, row, "cancelled")["variant"]["steps"] == ["confirm:cancel"]
    deleted = edge(got, row, "deleted")
    assert deleted["class"] == "planned" and deleted["variant"]["steps"] == ["confirm:ok"]
    # the delete request never reaches a server: it is answered with the envelope of the recorded responses
    assert deleted["variant"]["respond"] == [{"endpoint": "DELETE /api/users/{}", "status": 200, "body": {"code": "00000", "data": None, "msg": "ok"}, "exact": True}]
    failed = edge(got, row, "failed")
    assert failed["variant"]["steps"] == ["confirm:ok"] and failed["variant"]["respond"][0]["status"] == 500


def test_an_edge_that_contradicts_what_the_button_passes_is_dropped(tmp_path: Path) -> None:
    write(tmp_path, DELETE_PAGE)
    got = graph(tmp_path, "src/views/a.vue", DELETE_UNITS, DELETE_API, SEEDS)
    # `if (!ids)` cannot hold for the row button (it passes scope.row.id), nor for the toolbar button (disabled until a row is ticked)
    assert got["buttons"]["8"]["dropped"] == ["warn"]
    assert got["buttons"]["3"]["dropped"] == ["warn"]
    # the toolbar button passes nothing: everything it leads to needs a ticked row (read through the computed `hasSelection`)
    assert edge(got, 3, "ask")["variant"]["select"] is True
    assert edge(got, 3, "ask")["needs"] == ["a row is ticked"]


def test_one_click_path_per_arrangement_and_no_click_without_a_new_block(tmp_path: Path) -> None:
    files = dict(DELETE_PAGE)
    files["src/views/a.vue"] = files["src/views/a.vue"].replace("<el-table :data", '<el-button @click="reload">Reload</el-button>\n    <el-table :data').replace(
        "function onSelect", "function reload() { list.value = [] }\nfunction onSelect")
    write(tmp_path, files)
    # two lines were added above the handler: the template grew by one line, the script by one
    units = [unit(u["id"], u["file"], u["line"] + 2, u["condition"], u["kind"]) for u in DELETE_UNITS] + [unit("table", "src/views/a.vue", 5, 'v-if="list.length"')]
    got = graph(tmp_path, "src/views/a.vue", units, DELETE_API, SEEDS, baseline=["table"])
    row = [p for p in got["paths"] if p["line"] == 9]
    # the confirmation box, Cancel, OK with the request answered, OK with the request failing
    assert sorted(len(p["labels"]) for p in row) == [1, 2, 2, 2]
    assert sum(1 for p in row if p["respond"]) == 2
    # "Reload" only leads to a block that is already on screen, and its handler was read to the end: not clicked
    assert got["skipped"] == [4]
    assert not [p for p in got["paths"] if p["line"] == 4]


def test_promise_chain_and_validation_callback(tmp_path: Path) -> None:
    write(tmp_path, {
        "src/api/role.js": "import request from '@/utils/request'\nexport function saveRole(d) { return request({ url: '/api/roles', method: 'post', data: d }) }\nexport function removeRole(id) { return request({ url: `/api/roles/${id}`, method: 'delete' }) }\n",
        "src/utils/request.js": "export default function request(o) { return fetch(o.url) }\n",
        "src/views/a.vue": """<template>
  <div>
    <el-button @click="submit">Save</el-button>
    <el-button @click="remove(row)">Remove</el-button>
  </div>
</template>
<script>
import { saveRole, removeRole } from '@/api/role'
export default {
  methods: {
    submit() {
      this.$refs.form.validate((valid) => {
        if (valid) {
          saveRole(this.form).then(() => {
            this.$message.success('Saved')
          })
        } else {
          this.$message.error('Check the form')
        }
      })
    },
    remove(row) {
      this.$confirm('Remove the role?').then(() => {
        return removeRole(row.id)
      }).then(() => {
        this.$message.success('Removed')
      }).catch(() => {
        this.$message.info('Kept')
      })
    },
  },
}
</script>
""",
    })
    units = [unit("saved", "src/views/a.vue", 15, "this.$message.success(...)", "message"), unit("invalid", "src/views/a.vue", 18, "this.$message.error(...)", "message"),
             unit("removed", "src/views/a.vue", 26, "this.$message.success(...)", "message"), unit("kept", "src/views/a.vue", 28, "this.$message.info(...)", "message")]
    got = graph(tmp_path, "src/views/a.vue", units, {"src/api/role.js": {"saveRole": "POST /api/roles", "removeRole": "DELETE /api/roles/{}"}}, SEEDS)
    assert edge(got, 3, "saved")["needs"] == ["the form passes validation", "POST /api/roles succeeds"]
    assert edge(got, 3, "invalid")["needs"] == ["the form fails validation"]
    assert edge(got, 4, "removed")["variant"]["steps"] == ["confirm:ok"]
    assert edge(got, 4, "kept")["variant"]["steps"] == ["confirm:cancel"]


def test_value_of_the_write_against_the_direction_of_the_condition(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <div>
    <el-button @click="expand">Expand</el-button>
    <el-button @click="load">Load</el-button>
    <aside v-if="!collapsed">side</aside>
    <p v-if="collapsed">narrow</p>
    <ul v-if="!loading && rows.length === 0">empty</ul>
  </div>
</template>
<script setup>
import { ref } from 'vue'
const collapsed = ref(true)
const loading = ref(false)
const rows = ref([])
function expand() { collapsed.value = false }
async function load() { rows.value = await fetchRows() }
</script>
"""})
    units = [unit("side", "src/views/a.vue", 5, 'v-if="!collapsed"'), unit("narrow", "src/views/a.vue", 6, 'v-if="collapsed"'), unit("empty", "src/views/a.vue", 7, 'v-if="!loading && rows.length === 0"')]
    got = graph(tmp_path, "src/views/a.vue", units)
    # `collapsed = false` shows the block that waits for !collapsed, not the one that waits for collapsed
    assert [e["block"] for e in got["buttons"]["3"]["edges"]] == ["side"]
    assert edge(got, 3, "side")["class"] == "certain"
    # a condition that reads more than the written variable stays open, with its text
    empty = edge(got, 4, "empty")
    assert empty["class"] == "open" and "block condition" in empty["needs"][-1]


def test_an_event_sent_to_the_parent_keeps_the_button_on_the_click_list(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <div>
    <el-button @click="emit('close')">Close</el-button>
    <el-button @click="noop">Nothing</el-button>
  </div>
</template>
<script setup>
const emit = defineEmits(['close'])
function noop() { console.log('x') }
</script>
"""})
    got = graph(tmp_path, "src/views/a.vue", [])
    assert got["buttons"]["3"]["opaque"] is True
    assert [p["line"] for p in got["paths"]] == [3] and got["skipped"] == [4]


def test_return_inside_a_nested_if_guards_what_follows(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <div><el-button @click="remove(scope.row.id)">Remove</el-button></div>
</template>
<script setup>
async function remove(id) {
  if (currentUser.value) {
    if (id === currentUser.value.id) {
      ElMessage.error('Not yourself')
      return
    }
  }
  await ElMessageBox.confirm('Remove?')
  ElMessage.success('Removed')
}
</script>
"""})
    units = [unit("ask", "src/views/a.vue", 12, "ElMessageBox.confirm(...)", "message"), unit("done", "src/views/a.vue", 13, "ElMessage.success(...)", "message")]
    got = graph(tmp_path, "src/views/a.vue", units)
    # the confirmation box is only reached when the inner `return` was not taken: that depends on the row, so it stays open
    ask = edge(got, 2, "ask")
    assert ask["class"] == "open" and ask["needs"][0].startswith("not id === currentUser.value.id")
    assert edge(got, 2, "done")["variant"]["steps"] == ["confirm:ok"]


def test_block_condition_on_a_response_field_becomes_a_mocked_answer(tmp_path: Path) -> None:
    write(tmp_path, {
        "src/constants.ts": "export const DRAFT = 0\nexport const PUBLISHED = 1\n",
        "src/views/a.vue": """<template>
  <div>
    <el-button @click="open(scope.row.id)">View</el-button>
    <el-dialog v-model="shown">
      <el-tag v-if="detail?.status === DRAFT">draft</el-tag>
      <el-tag v-else-if="detail?.status === PUBLISHED">published</el-tag>
    </el-dialog>
  </div>
</template>
<script setup lang="ts">
import { ref } from 'vue'
import NoticeAPI from '@/api/notice'
import { DRAFT, PUBLISHED } from '@/constants'
const shown = ref(false)
const detail = ref()
async function open(id: string) {
  detail.value = await NoticeAPI.getDetail(id)
  shown.value = true
}
</script>
""",
    })
    units = [unit("dialog", "src/views/a.vue", 4, '<el-dialog visible="shown">', "overlay", end=7), unit("draft", "src/views/a.vue", 5, 'v-if="detail?.status === DRAFT"'),
             unit("published", "src/views/a.vue", 6, 'v-else-if="detail?.status === PUBLISHED"')]
    script = """
const { buildPage, nextLevel } = require('./block-graph');
const [root, units] = [process.argv[1], JSON.parse(process.argv[2])];
const flow = { api: { 'src/api/notice.ts': { getDetail: 'GET /api/notices/{}' } }, links: { 'src/views/a.vue': [{ target: 'detail', endpoint: 'GET /api/notices/{}', path: '', derived: false }] } };
const seeds = { 'GET /api/notices': { status: 200, body: { code: 0, data: { list: [] }, msg: 'ok' } } };
const page = buildPage(root, '/p', 'src/views/a.vue', units, { units, buttons: [], selections: [], tabs: [] }, flow, seeds);
const first = nextLevel(page, units, 50, 4, false);
// the plain click runs and brings nothing: the next level answers the read itself
first.forEach((p) => { p.status = 'ok'; });
const second = nextLevel(page, units, 50, 4, false);
console.log(JSON.stringify({ edges: page.buttons[0].edges, first: first.map((p) => p.respond), second: second.map((p) => p.respond) }));
"""
    (tmp_path / "src/api").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src/api/notice.ts").write_text("export default { getDetail(id: string) { return fetch('/api/notices/' + id) } }\n", encoding="utf-8")
    proc = subprocess.run(["node", "-e", script, str(tmp_path), json.dumps(units)], env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    by = {e["block"]: e for e in got["edges"]}
    # the dialog needs the read to succeed: let through first, answered with an empty payload only as a second try
    assert by["dialog"]["class"] == "planned" and by["dialog"]["variant"]["respond"] == [] and by["dialog"]["variant"]["fallback"][0]["body"] == {"code": 0, "data": {}, "msg": "ok"}
    # each branch needs its own value of the field; the constant is read from the file it is imported from
    assert by["draft"]["variant"]["respond"][0]["body"] == {"code": 0, "data": {"status": 0}, "msg": "ok"}
    assert by["published"]["variant"]["respond"][0]["body"] == {"code": 0, "data": {"status": 1}, "msg": "ok"}
    assert sorted(len(r) for r in got["first"]) == [0, 1, 1]
    assert [r[0]["body"] for r in got["second"]] == [{"code": 0, "data": {}, "msg": "ok"}]


def test_a_button_inside_a_block_shown_by_a_data_change_starts_from_that_change(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <div>
    <span v-if="row.status === 0">
      <el-button @click="publish(row.id)">Publish</el-button>
    </span>
    <el-dialog v-model="shown">done</el-dialog>
  </div>
</template>
<script setup>
import { ref } from 'vue'
const shown = ref(false)
function publish(id) { shown.value = true }
</script>
"""})
    units = [unit("actions", "src/views/a.vue", 3, 'v-if="row.status === 0"', end=5), unit("dialog", "src/views/a.vue", 6, '<el-dialog visible="shown">', "overlay")]
    script = """
const { buildPage, nextLevel } = require('./block-graph');
const [root, units] = [process.argv[1], JSON.parse(process.argv[2])];
const page = buildPage(root, '/p', 'src/views/a.vue', units, { units, buttons: [], selections: [], tabs: [] }, null, {});
const none = nextLevel(JSON.parse(JSON.stringify(page)), units, 50, 4, false);
page.dataShown = ['actions']; page.byData = { actions: { id: 'status 0', change: { endpoint: 'GET /api/rows', set: [{ path: 'data.0.status', value: 0 }] } } };
const some = nextLevel(page, units, 50, 4, false);
console.log(JSON.stringify({ none: none.length, some: some.map((p) => ({ labels: p.labels, change: p.change })) }));
"""
    proc = subprocess.run(["node", "-e", script, str(tmp_path), json.dumps(units)], env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    # the button is not on the opened page, so nothing is clicked; once a data state shows its container, the click starts from that state
    assert got["none"] == 0
    assert got["some"] == [{"labels": ["(data: status 0)", "Publish"], "change": {"endpoint": "GET /api/rows", "set": [{"path": "data.0.status", "value": 0}]}}]


CHILD_DIALOG = """<template>
  <el-dialog :visible.sync="shown">form</el-dialog>
</template>
<script>
export default {
  data() { return { shown: false, title: '' } },
  methods: {
    showEdit(row) {
      if (!row) { this.title = 'Add' } else { this.title = 'Edit' }
      this.shown = true
    },
  },
}
</script>
"""


def test_a_method_of_a_child_component_called_through_its_ref_is_followed(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/Edit.vue": CHILD_DIALOG, "src/views/a.vue": """<template>
  <div>
    <el-button @click="handleEdit">Add</el-button>
    <el-button @click="handleEdit(row)">Edit</el-button>
    <el-button @click="handleDelete(row)">Delete</el-button>
    <el-button @click="reload">Reload</el-button>
    <edit ref="edit" />
  </div>
</template>
<script>
import Edit from './Edit'
export default {
  components: { Edit },
  methods: {
    handleEdit(row) {
      if (row.id) { this.$refs['edit'].showEdit(row) } else { this.$refs.edit.showEdit() }
    },
    handleDelete(row) { this.$baseConfirm('sure?', null, () => { this.reload() }) },
    reload() { this.$nextTick(() => {}) },
  },
}
</script>
"""})
    units = [unit("dialog", "src/views/Edit.vue", 2, '<el-dialog visible="shown">', "overlay")]
    got = graph(tmp_path, "src/views/a.vue", units)
    # the dialog belongs to the child component; both branches of the handler open it, so the edge carries no condition
    assert edge(got, 3, "dialog")["class"] == "certain" and edge(got, 4, "dialog")["class"] == "certain"
    # a helper the application put on the instance may show anything: the button is clicked although no block is predicted
    assert got["buttons"]["5"]["opaque"] is True and got["buttons"]["5"]["edges"] == []
    assert got["buttons"]["6"]["opaque"] is False
    assert sorted(p["line"] for p in got["paths"]) == [3, 4, 5]


def test_a_ref_variable_of_script_setup_leads_to_the_exposed_function(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/Edit.vue": """<template>
  <el-dialog v-model="shown">form</el-dialog>
</template>
<script setup lang="ts">
import { ref } from 'vue'
const shown = ref(false)
function open(id?: number) { shown.value = true }
defineExpose({ open })
</script>
""", "src/views/a.vue": """<template>
  <div>
    <el-button @click="add">Add</el-button>
    <UserEdit ref="editRef" />
    <el-dialog v-model="shown">other</el-dialog>
  </div>
</template>
<script setup lang="ts">
import { ref } from 'vue'
import UserEdit from './Edit.vue'
const editRef = ref()
const shown = ref(false)
function add() { editRef.value?.open() }
</script>
"""})
    units = [unit("child", "src/views/Edit.vue", 2, '<el-dialog visible="shown">', "overlay"), unit("own", "src/views/a.vue", 5, '<el-dialog visible="shown">', "overlay")]
    got = graph(tmp_path, "src/views/a.vue", units)
    # `shown` of the child is not `shown` of the page
    assert [e["block"] for e in got["buttons"]["3"]["edges"]] == ["child"]


def test_a_function_out_of_a_hook_result_that_is_not_followed_keeps_the_button(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <div>
    <a-button @click="create">New</a-button>
    <a-button @click="log">Log</a-button>
  </div>
</template>
<script setup lang="ts">
import { useModal } from 'some-library'
const [register, { openModal }] = useModal()
function create() { openModal(true, { isUpdate: false }) }
function log() { console.log(1) }
</script>
"""})
    got = graph(tmp_path, "src/views/a.vue", [])
    assert got["buttons"]["3"]["opaque"] is True and got["buttons"]["4"]["opaque"] is False
    assert [p["line"] for p in got["paths"]] == [3]


def test_a_component_only_named_in_a_registry_is_told_apart_from_one_placed_in_a_template(tmp_path: Path) -> None:
    write(tmp_path, {
        "src/views/a.vue": "<template><div><MyForm /></div></template>\n<script setup>\nimport MyForm from './MyForm.vue'\n</script>\n",
        "src/views/MyForm.vue": "<template><component :is=\"map.get(kind)\" /></template>\n<script setup>\nimport { map } from './registry'\nconst kind = 'upload'\n</script>\n",
        "src/views/registry.ts": "import Upload from './Upload.vue'\nexport const map = new Map([['upload', Upload]])\n",
        "src/views/Upload.vue": "<template><div v-if=\"x\">up</div></template>\n",
    })
    script = "const { closure } = require('./targets'); const c = closure(process.argv[1], 'src/views/a.vue'); console.log(JSON.stringify({ files: [...c.keys()].sort(), apart: [...c.registryOnly] }));"
    proc = subprocess.run(["node", "-e", script, str(tmp_path)], env=ENV, cwd=str(TOOLS), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert "src/views/Upload.vue" in got["files"] and got["apart"] == ["src/views/Upload.vue"]


def test_a_function_kept_in_a_local_object_and_a_library_dialog_opened_through_its_ref(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <div>
    <el-button @click="store.onShow()">New</el-button>
    <el-button @click="store.onHide()">Hide</el-button>
    <vxe-modal ref="modalRef">form</vxe-modal>
  </div>
</template>
<script setup lang="ts">
import { reactive, ref } from 'vue'
const modalRef = ref()
const store = reactive({
  onShow: () => { modalRef.value?.open() },
  onHide: () => { modalRef.value?.close() },
})
</script>
"""})
    units = [unit("modal", "src/views/a.vue", 5, "<vxe-modal>", "overlay")]
    got = graph(tmp_path, "src/views/a.vue", units)
    assert edge(got, 3, "modal")["class"] == "certain"
    assert got["buttons"]["4"]["edges"] == []


# ---- calls placed by the language service ----------------------------------------------------------------------

SERVICE = {
    "src/hooks/useModal.ts": """import { ref } from 'vue'
export function useModal() {
  const visible = ref(false)
  const methods = { openModal: () => { visible.value = true } }
  return [visible, methods] as const
}
""",
    "src/store/app.ts": """import { reactive } from 'vue'
const state = reactive({ opened: false })
export function useAppStore() {
  function toggle() { state.opened = !state.opened }
  return { state, toggle }
}
""",
    "src/api/user.ts": """export function createUser() { return fetch('/api/users', { method: 'POST' }) }
export function updateUser() { return fetch('/api/users/1', { method: 'PUT' }) }
""",
    "src/views/a.vue": """<template>
  <button @click="openModal()">Add</button>
  <button @click="appStore.toggle()">Menu</button>
  <button @click="save(row)">Save</button>
</template>
<script setup lang="ts">
import { useModal } from '../hooks/useModal'
import { useAppStore } from '../store/app'
import { createUser, updateUser } from '../api/user'
const [visible, { openModal }] = useModal()
const appStore = useAppStore()
const row = { id: 1 }
function save(r: { id?: number }) {
  const api = r.id ? updateUser : createUser
  return api()
}
</script>
""",
}


def test_function_taken_out_of_an_array_a_hook_returns(tmp_path: Path) -> None:
    write(tmp_path, SERVICE)
    got = effects(tmp_path, "src/views/a.vue", "openModal()")
    assert got["files"] == ["src/hooks/useModal.ts"]
    assert got["assigned"] == ["visible"]


def test_method_of_an_object_a_function_returns(tmp_path: Path) -> None:
    write(tmp_path, SERVICE)
    got = effects(tmp_path, "src/views/a.vue", "appStore.toggle()")
    assert got["files"] == ["src/store/app.ts"]


def test_function_chosen_by_a_condition(tmp_path: Path) -> None:
    write(tmp_path, SERVICE)
    got = effects(tmp_path, "src/views/a.vue", "save(row)")
    assert "src/api/user.ts" in got["files"]


# ---- a write shows a block when it is the same variable, not when it has the same name ----------------------------

IDENTITY = {
    "src/store/app.ts": """import { reactive } from 'vue'
const state = reactive({ opened: false })
export function useAppStore() {
  function open() { state.opened = true }
  return { state, open }
}
""",
    "src/hooks/useTable.ts": """import { ref } from 'vue'
export function useTable() {
  const loaded = ref(false)
  function load() { loaded.value = true }
  return { loaded, load }
}
""",
    "src/views/Child.vue": """<template>
  <section>
    <header>
      <h3>Child</h3>
      <p>its own table</p>
      <p>its own call of useTable()</p>
      <p>.</p>
      <p>.</p>
      <button @click="load">Load child</button>
    </header>
  </section>
</template>
<script setup lang="ts">
import { useTable } from '../hooks/useTable'
const { loaded, load } = useTable()
</script>
""",
    "src/views/a.vue": """<template>
  <button @click="appStore.open()">Open</button>
  <button @click="rename">Rename</button>
  <div v-if="appStore.state.opened">panel</div>
  <div v-if="loaded">table</div>
  <div v-if="form.opened">form</div>
  <Child />
</template>
<script setup lang="ts">
import { reactive } from 'vue'
import { useAppStore } from '../store/app'
import { useTable } from '../hooks/useTable'
import Child from './Child.vue'
const appStore = useAppStore()
const { loaded, load } = useTable()
const form = reactive({ opened: false, name: '' })
function rename() { form.name = 'x' }
</script>
""",
}
IDENTITY_UNITS = [
    unit("u1", "src/views/a.vue", 4, 'v-if="appStore.state.opened"'),
    unit("u2", "src/views/a.vue", 5, 'v-if="loaded"'),
    unit("u3", "src/views/a.vue", 6, 'v-if="form.opened"'),
]


def test_state_of_a_store_written_in_another_file_shows_the_block(tmp_path: Path) -> None:
    write(tmp_path, IDENTITY)
    got = predicted(tmp_path, "src/views/a.vue", IDENTITY_UNITS)
    # the store writes `state.opened`; the page reads `appStore.state.opened`: the same property, under another name
    assert got[2] == ["u1"]
    # `form.name = 'x'` is another property of the object the third block reads
    assert got[3] == []


def test_variable_of_a_composable_belongs_to_the_component_that_called_it(tmp_path: Path) -> None:
    write(tmp_path, IDENTITY)
    got = predicted(tmp_path, "src/views/a.vue", IDENTITY_UNITS)
    # the button of the child component (line 9 of Child.vue) writes the `loaded` of its own call of useTable(), not the one of the page
    assert got[9] == []


# ---- a variable handed to a component as a property -------------------------------------------------------------

HANDED = {
    "src/views/Detail.vue": """<template>
  <div v-if="visible">detail</div>
</template>
<script setup lang="ts">
defineProps<{ visible: boolean }>()
</script>
""",
    "src/views/Edit.vue": """<template>
  <div v-if="open">edit</div>
</template>
<script setup lang="ts">
const open = defineModel<boolean>({ default: false })
</script>
""",
    "src/views/Plain.vue": """<template>
  <div v-if="show">plain</div>
</template>
<script setup>
defineProps({ show: Boolean })
</script>
""",
    "src/views/Inner.vue": """<template>
  <div v-if="props.visible">inner</div>
</template>
<script setup lang="ts">
const props = defineProps<{ visible: boolean }>()
</script>
""",
    "src/views/Wrap.vue": """<template>
  <Inner :visible="open" />
</template>
<script setup lang="ts">
import Inner from './Inner.vue'
defineProps<{ open: boolean }>()
</script>
""",
    "src/views/a.vue": """<template>
  <button @click="detailVisible = true">Detail</button>
  <button @click="edit">Edit</button>
  <button @click="plain = true">Plain</button>
  <button @click="deep = true">Deep</button>
  <button @click="other = true">Other</button>
  <Detail :visible="detailVisible" />
  <Edit v-model="editing" />
  <plain-box :show="plain" />
  <Wrap :open="deep" />
</template>
<script setup lang="ts">
import { ref } from 'vue'
import Detail from './Detail.vue'
import Edit from './Edit.vue'
import PlainBox from './Plain.vue'
import Wrap from './Wrap.vue'
const detailVisible = ref(false)
const editing = ref(false)
const plain = ref(false)
const deep = ref(false)
const other = ref(false)
function edit() { editing.value = true }
</script>
""",
}
HANDED_UNITS = [
    unit("u1", "src/views/Detail.vue", 2, 'v-if="visible"'),
    unit("u2", "src/views/Edit.vue", 2, 'v-if="open"'),
    unit("u3", "src/views/Plain.vue", 2, 'v-if="show"'),
    unit("u4", "src/views/Inner.vue", 2, 'v-if="props.visible"'),
]


def test_variable_handed_to_a_component_shows_the_block_that_reads_the_property(tmp_path: Path) -> None:
    write(tmp_path, HANDED)
    got = predicted(tmp_path, "src/views/a.vue", HANDED_UNITS)
    assert got[2] == ["u1"]   # :visible="detailVisible", read as `visible` (defineProps with a type)
    assert got[3] == ["u2"]   # v-model="editing", read as the variable of defineModel()
    assert got[4] == ["u3"]   # a tag in kebab-case, defineProps with an object, plain JavaScript
    assert got[6] == []       # a variable that is handed to no component


def test_property_handed_down_twice_is_followed(tmp_path: Path) -> None:
    write(tmp_path, HANDED)
    got = predicted(tmp_path, "src/views/a.vue", HANDED_UNITS)
    assert got[5] == ["u4"]   # page :open="deep" -> Wrap :visible="open" -> Inner reads props.visible


# ---- an event sent to the component above --------------------------------------------------------------------

EVENTS = {
    "src/views/Bar.vue": """<template>
  <section>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <button @click="emit('add')">Add</button>
    <button @click="close">Close</button>
    <button @click="$emit('pick-row', 1)">Pick</button>
    <button @click="emit('nobody')">Nobody</button>
  </section>
</template>
<script setup lang="ts">
const open = defineModel<boolean>({ default: true })
const emit = defineEmits<{ (e: 'add'): void; (e: 'closed'): void; (e: 'pickRow', id: number): void; (e: 'nobody'): void }>()
function close() { open.value = false; emit('closed') }
</script>
""",
    "src/views/Old.vue": """<template>
  <section>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <p>.</p>
    <button @click="save">Save</button>
  </section>
</template>
<script>
export default {
  methods: { save() { this.$emit('saved') } },
}
</script>
""",
    "src/views/a.vue": """<template>
  <div v-if="dialogVisible">dialog</div>
  <div v-if="note">note</div>
  <div v-if="!barOpen">closed bar</div>
  <div v-if="picked">picked</div>
  <div v-if="saved">saved</div>
  <Bar v-model="barOpen" @add="openDialog" @closed="note = true" @pick-row="onPick" />
  <old-box @saved="saved = true" />
</template>
<script setup lang="ts">
import { ref } from 'vue'
import Bar from './Bar.vue'
import OldBox from './Old.vue'
const dialogVisible = ref(false)
const note = ref(false)
const barOpen = ref(true)
const picked = ref(false)
const saved = ref(false)
function openDialog() { dialogVisible.value = true }
function onPick(id: number) { picked.value = true }
</script>
""",
}
EVENTS_UNITS = [
    unit("u1", "src/views/a.vue", 2, 'v-if="dialogVisible"'),
    unit("u2", "src/views/a.vue", 3, 'v-if="note"'),
    unit("u3", "src/views/a.vue", 4, 'v-if="!barOpen"'),
    unit("u4", "src/views/a.vue", 5, 'v-if="picked"'),
    unit("u5", "src/views/a.vue", 6, 'v-if="saved"'),
]


def test_event_sent_by_a_component_runs_the_listener_on_its_tag(tmp_path: Path) -> None:
    write(tmp_path, EVENTS)
    got = predicted(tmp_path, "src/views/a.vue", EVENTS_UNITS)
    assert got[11] == ["u1"]              # emit('add') -> @add="openDialog"
    assert got[13] == ["u4"]              # $emit('pick-row') in the template -> @pick-row="onPick"
    assert got[14] == []                  # an event nobody listens to
    assert got[21] == ["u5"]              # this.$emit('saved') in plain JavaScript -> @saved="saved = true"


def test_variable_of_define_model_written_by_the_component_writes_the_variable_bound_with_v_model(tmp_path: Path) -> None:
    write(tmp_path, EVENTS)
    got = predicted(tmp_path, "src/views/a.vue", EVENTS_UNITS)
    # close(): open.value = false is `update:modelValue` -> barOpen = false, which shows the block that waits for !barOpen;
    # emit('closed') -> note = true
    assert sorted(got[12]) == ["u2", "u3"]


def test_method_of_a_parameter_is_asked_from_the_language_service(tmp_path: Path) -> None:
    write(tmp_path, {"src/views/a.vue": """<template>
  <div>
    <button @click="stop">Stop</button>
    <button @click="run(item)">Run</button>
    <button @click="call(done)">Call</button>
  </div>
</template>
<script setup lang="ts">
interface Item { label: string; onClick: () => void }
const item = {} as Item
function done() {}
function stop(e: MouseEvent) { e.stopPropagation(); e?.preventDefault() }
function run(it: Item) { it.onClick() }
function call(cb: () => void) { cb() }
</script>
"""})
    got = graph(tmp_path, "src/views/a.vue", [])
    assert got["buttons"]["3"]["opaque"] is False   # methods of the browser's event object: no effect to read
    assert got["buttons"]["4"]["opaque"] is True    # a function that comes with the parameter
    assert got["buttons"]["5"]["opaque"] is True    # the parameter itself is called


def test_call_that_cannot_be_read_is_seen_several_functions_down(tmp_path: Path) -> None:
    # go -> one -> two -> three: the function that comes with the parameter is called three levels below the handler;
    # deep -> d1 ... d7: there is no limit on the number of levels, so a chain without effect is read to its end;
    # far -> f1 ... f7: the same length, with the call that cannot be read at the very end;
    # loop -> r1 -> r2 -> r1: functions that call each other are read once
    write(tmp_path, {"src/views/a.vue": """<template>
  <div>
    <button @click="go">Go</button>
    <button @click="deep">Deep</button>
    <button @click="plain">Plain</button>
    <button @click="far">Far</button>
    <button @click="loop">Loop</button>
  </div>
</template>
<script setup lang="ts">
interface Item { label: string; onClick: () => void }
const item = {} as Item
function f7(it: Item) { it.onClick() }
function f6() { f7(item) }
function f5() { f6() }
function f4() { f5() }
function f3() { f4() }
function f2() { f3() }
function f1() { f2() }
function far() { f1() }
function r2(n: number) { if (n > 0) r1(n - 1) }
function r1(n: number) { if (n > 0) r2(n - 1) }
function loop() { r1(3) }
function three(it: Item) { it.onClick() }
function two() { three(item) }
function one() { two() }
function go() { one() }
function d7() {}
function d6() { d7() }
function d5() { d6() }
function d4() { d5() }
function d3() { d4() }
function d2() { d3() }
function d1() { d2() }
function deep() { d1() }
function p1() {}
function plain() { p1() }
</script>
"""})
    got = graph(tmp_path, "src/views/a.vue", [])
    assert got["buttons"]["3"]["opaque"] is True
    assert got["buttons"]["4"]["opaque"] is False
    assert got["buttons"]["5"]["opaque"] is False
    assert got["buttons"]["6"]["opaque"] is True
    assert got["buttons"]["7"]["opaque"] is False

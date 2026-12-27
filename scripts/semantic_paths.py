"""Source-backed edit and search checks. Values refer to a single replay, never a live backend."""
import re


def write_probes(graph, bindings, add):
    """Only propose writes for a mapped form or a single-record confirmation."""
    for f in graph["functions"]:
        fid, op = f["id"], f["op"]
        b = bindings.get(fid, {})
        api = f.get("api") or ""
        if not graph.get("collections", {}).get(f["route"]) or not b.get("entry"):
            continue
        if op == "create" and api.startswith("POST /") and "{" not in api and b.get("inputs") and b.get("submit"):
            add("create-ok", "填写新增表单并保存，确认提交字段和成功反馈", (fid, "open"), (fid, "success"))
            add("create-failure", "相同输入提交失败，草稿应保留且不得提示成功", (fid, "open"), (fid, "failure"))
        if op == "delete" and api.startswith("DELETE ") and api.endswith("/{}") and api.count("{}") == 1:
            if not any(e["button"] == b["entry"] and "confirmation box: OK" in e.get("needs", [])
                       for e in b.get("edges", [])):
                continue
            add("delete-ok", "确认删除唯一一条记录，成功后该行应消失", (fid, "open"), (fid, "success"))
            add("delete-cancel", "取消删除，记录应保留且不发送删除请求", (fid, "open"), (fid, "cancel"))
            add("delete-failure", "确认删除但接口失败，记录应保留且不得提示成功", (fid, "open"), (fid, "failure"))


def write_path(plan, nodes, bindings, model):
    fid = plan["steps"][0]["function"]
    f, b = nodes[fid], bindings[fid]
    kind, outcome = plan["kind"].split("-")
    if (not model.get("inferred") or f["op"] != kind or
            [(s["function"], s["outcome"]) for s in plan["steps"]] !=
            [(fid, "open"), (fid, "success" if outcome == "ok" else outcome)]):
        raise ValueError("requires an inferred, single-resource write")
    success = outcome == "ok"
    api = f["api"]
    response = dict(model["responses"]["success" if success else "failure"], endpoint=api, required=True)
    request = dict(request=api, status=response["status"])
    messages = [v for v in b.get("messages", {}).values() if re.search("成功|success", v, re.I)]
    feedback = [dict(message=messages[0], present=success)] if len(messages) == 1 else []
    if kind == "create":
        rule = model["operations"]["create"]
        if rule["function"] != fid or not b.get("submitCloses") or not api.startswith("POST /") or "{" in api:
            raise ValueError("requires a mapped create form that closes on success")
        field = input_key(b)
        anchor = b["inputs"][0]["selector"]
        marker = "UXnew731"
        request["bodyFields"] = {field: marker}
        if success:
            response.update(copyFields=[field], insertId="ux-created-731")
            response["optionalFields"] = [item["field"].split(".")[-1] for item in b["inputs"][1:]
                                          if item.get("field") and not str(item.get("by", "")).startswith("observed")]
        submit = dict(editSubmit=dict(anchor=anchor, submit=b["buttons"][b["submit"]]["action"],
                                      creating=True, value=marker))
        return [dict(actions=["entry"], respond=rule["respond"], checks=[dict(selector=anchor, visible=True)]),
                dict(actions=[submit], respond=[response], checks=[request, dict(selector=anchor, visible=not success)] + feedback)]

    if not api.startswith("DELETE ") or api.count("{}") != 1 or not api.endswith("/{}"):
        raise ValueError("requires one DELETE target")
    if not api.startswith("DELETE /"):
        path = api.split(" ", 1)[1][:-3]
        if not model["list"].endswith("/" + path):
            raise ValueError("relative delete path does not match the list")
        api = "DELETE " + model["list"].split(" ", 1)[1] + "/{}"
        request["request"] = response["endpoint"] = api
    box = ':is(.el-message-box,.ant-modal-confirm,[role="alertdialog"]):visible'
    cancel = outcome == "cancel"
    label = "取消|Cancel" if cancel else "确定|确认|删除|OK|Confirm|Delete"
    click = dict(click=box + ' >> role=button[name=/^(' + label + ')$/i]')
    # A disabled action is still visible. Require a stable row action before testing its disappearance.
    entry = b["buttons"][b["entry"]]["action"]["click"].removesuffix(
        ':not([disabled]):not(.is-disabled):not([aria-disabled="true"])')
    if cancel:
        request = dict(request=api, count=0)
        response.pop("required")
    if success:
        response["remove"] = True
    # Do not silently allow a write before the user confirms.
    return [dict(actions=["entry"], respond=[dict(endpoint=api, status=500)],
                 checks=[dict(selector=box, visible=True), dict(request=api, count=0), dict(selector=entry, visible=True)]),
            dict(actions=[click], respond=[response], checks=[request, dict(selector=box, visible=False),
                 dict(selector=entry, visible=not success)] + feedback)]


def expand_write_retry(plan, nodes, bindings, model):
    """Lower a retry into the same verified open/submit steps as the single-write probes."""
    fid = plan["steps"][0]["function"]
    f, binding = nodes[fid], bindings[fid]
    op = f["op"]
    if (op not in ("create", "delete") or not model.get("inferred") or
            [(x["function"], x["outcome"]) for x in plan["steps"]] != [(fid, "failure"), (fid, "success")]):
        return None
    # Reuse the exact same admission conditions as the original source-backed probes.
    allowed = []
    write_probes(dict(functions=[f], collections={f["route"]: model}), bindings,
                 lambda kind, *_: allowed.append(kind))
    if op + "-failure" not in allowed:
        return None
    if op == "create" and model.get("operations", {}).get(op, {}).get("function") != fid:
        return None
    def probe(outcome):
        spec = dict(kind=op + ("-ok" if outcome == "success" else "-failure"),
                    steps=[dict(function=fid, outcome=value) for value in ("open", outcome)])
        return spec["steps"], write_path(spec, nodes, bindings, model)
    failed, before = probe("failure")
    passed, after = probe("success")
    if op == "create":
        # Submit the retained draft as-is. Refilling it would hide a lost-draft defect.
        passed, after = passed[1:], after[1:]
        after[0]["actions"] = ["submit"]
    return dict(plan, kind=op + "-retry", steps=failed + passed), before + after


def append_paths(graph, add):
    collections = graph.get("collections", {})
    queries, edits = [], []
    for node in graph["functions"]:
        fid = node["id"]
        collection = collections.get(node["route"]) or {}
        endpoint = collection.get("endpoint")
        if not endpoint:
            continue
        if node.get("editField") and node["op"] == "update" and str(node.get("api", "")).startswith(("PUT ", "PATCH ", "POST ")):
            if node["api"].count("{}") == 1:
                add("target-row", "编辑第二条记录，保存请求必须指向选中的对象", (fid, "open"), (fid, "open"))
            add("read-back", "修改字段并保存，重新打开同一记录后应读到实际提交的新值",
                (fid, "open"), (fid, "open"), (fid, "open"))
            edits.append(fid)
        if (node["op"] == "query" and node.get("api") == endpoint and endpoint.startswith(("GET ", "POST "))
                and (not collection.get("file") or any(e.get("file") == collection["file"] for e in node.get("evidence", [])))):
            path = [(fid, "open")] * 3
            add("search-ordered", "顺序查询 A 和 B，最后只显示 B 的结果", *path)
            add("search-late", "先查询 A 再查询 B，迟到的 A 不应覆盖 B 的结果", *path)
            queries.append(fid)
    # Append separately so existing controls and timing variants keep their IDs.
    for fid in queries:
        add("search-failure", "A 成功后查询 B 失败，保留旧结果时应提示失败，重试后应只显示 B",
            (fid, "open"), (fid, "failure"), (fid, "success"))
    for fid in edits:
        add("edit-recovery", "提交 A 失败应保留草稿，改成 B 重新保存后，旧请求不应覆盖 B，重新打开核对实际保存值",
            (fid, "open"), (fid, "failure"), (fid, "success"), (fid, "open"))


def input_key(binding):
    first = (binding.get("inputs") or [{}])[0]
    field = first.get("field", "")
    if not re.fullmatch(r"(?:\w+\.)*[A-Za-z_]\w*", field) or str(first.get("by", "")).startswith("observed"):
        raise ValueError("no known mapping from input to record field")
    key = field.split(".")[-1]
    if key in ("__proto__", "constructor", "prototype", "id"):
        raise ValueError("invalid editable field")
    return key


def edit_path(plan, nodes, bindings, model, edit_form):
    f, rule, api, selector, press = edit_form(plan, nodes, bindings, model)
    binding = bindings[f["id"]]
    field = input_key(binding)
    entry = binding["buttons"][binding["entry"]]["action"]
    target = plan["kind"] == "target-row"
    read = [r for r in rule["respond"] if r.get("payload") == "row"]
    if len(read) > 1 or api.count("{}") > 1 or (target and api.count("{}") != 1):
        raise ValueError("ambiguous target resource")
    first = dict(actions=[dict(rowEntry=entry) if target else "entry"], respond=rule["respond"],
                 checks=[dict(selector=selector, visible=True), dict(selector=selector, inputRecordField=field)])
    write = dict(endpoint=api, required=True, payload="empty", verifyTarget=target)
    submit = dict(editSubmit=dict(anchor=selector, submit=press))
    if target:
        return [first, dict(actions=[submit], respond=[write], checks=[dict(request=api, count=1)])]
    write["copyFields"] = [field]
    if plan["kind"] == "edit-recovery":
        # Keep the failed write out of the fixture. If the app retries it after the
        # correction, apply the actual requests in arrival order, including old A.
        a, b = "UX-edit-731", "UX-edit-732"
        failed = dict(actions=[submit], respond=[dict(endpoint=api, status=500, required=True,
                                                       body={"msg": "请求失败"})],
                      checks=[dict(request=api, status=500, bodyFields={field: a}),
                              dict(selector=selector, value=a)])
        retry = dict(actions=[dict(editSubmit=dict(anchor=selector, submit=press, value=b)), dict(wait=1800)],
                     respond=[write], checks=[dict(request=api, status=200, bodyFields={field: b}),
                                              dict(request=api, count=0, bodyFields={field: a}),
                                              dict(selector=selector, visible=False)])
        return [first, failed, retry, dict(actions=["entry"], respond=rule["respond"],
                                           checks=[dict(selector=selector, value=b)])]
    return [first, dict(actions=[submit], respond=[write],
                        checks=[dict(request=api, bodyFields={field: "UX-edit-731"}), dict(selector=selector, visible=False)]),
            dict(actions=["entry"], respond=rule["respond"],
                 checks=[dict(selector=selector, value="UX-edit-731")])]


def repeat_transition(plan, nodes, bindings, model):
    """A successful state change exposes the inverse operation on the same row."""
    a, b, again = (s["function"] for s in plan["steps"])
    first, second = nodes[a], nodes[b]
    if (not model.get("inferred") or a == b or again != b or first.get("entity") != second.get("entity")
            or [s["outcome"] for s in plan["steps"]] != ["success", "pending", "pending"]):
        raise ValueError("requires two inferred operations on one object")
    rules = model["operations"]
    for f in (first, second):
        if (rules.get(f["op"], {}).get("function") != f["id"] or bindings[f["id"]].get("submit")
                or not str(f.get("api", "")).startswith(("POST ", "PUT ", "PATCH "))):
            raise ValueError("requires direct writes with confirmed controls")
    before, after = (rules[f["op"]] for f in (first, second))
    press = bindings[b]["buttons"][bindings[b]["entry"]]["action"]
    forbidden = [dict(message=c["message"], present=False) for c in after["successChecks"] if c.get("message")]
    if not forbidden or not before.get("afterRefresh") or first["api"] == second["api"]:
        raise ValueError("requires observable change and distinct pending action")
    change = dict(endpoint=first["api"], required=True, payload="empty", effects=first["effects"])
    hold = dict(endpoint=second["api"], pending=True)
    action = dict(press, optional=True) if plan["kind"] == "double-submit" else dict(wait=600)
    return [dict(actions=["entry"], respond=[change],
                 checks=[dict(request=first["api"]), dict(request=model["list"]), dict(selector=press["click"], visible=True)]
                 + before["successChecks"]),
            dict(actions=["entry"], respond=[dict(hold, required=True)],
                 checks=[dict(request=second["api"], status="pending")] + forbidden),
            dict(actions=[action], respond=[hold],
                 checks=[dict(request=second["api"], count=0)] + forbidden)]


def search_path(plan, nodes, bindings, model):
    fid = plan["steps"][0]["function"]
    binding = bindings[fid]
    searches = [binding["searchField"]] if binding.get("searchField") else binding.get("search", [])
    if not model.get("inferred") or len(searches) != 1 or nodes[fid].get("api") != model.get("list"):
        raise ValueError("requires one unambiguous search input and its list endpoint")
    edit = model["operations"].get("update", {}).get("function")
    key, selector = searches[0]["key"], searches[0]["selector"]
    field = key if binding.get("searchField") or not edit else input_key(bindings[edit])
    request_field = "bodyFields" if model["list"].startswith("POST ") else "queryFields"
    late = plan["kind"] == "search-late"
    a, b = "TrialA731", "TrialB732"
    column = searches[0].get("column")
    scope = (f"tr td:nth-child({column})" if type(column) is int and column > 0 else
             ':is(tr,[role="row"],li,[role="listitem"],.el-card,.ant-card,.t-card)')

    def shown(value, visible):
        return dict(selector=f'{scope} :text-is("{value}")', visible=visible)
    def query(value, hold):
        response = dict(endpoint=model["list"], payload="search-result", marker={field: value}, required=True)
        if hold:
            response["hold"] = "first-search"
        actions = [dict(fill=[selector, value])]
        if not binding.get("autoSearch"):
            actions.append("entry")
        else:
            actions.append(dict(wait=700))
        if late and not hold:
            actions.append(dict(resumeSearch=binding["buttons"][binding["entry"]]["action"]))
        return dict(actions=actions, respond=[response],
                    checks=[dict(request=model["list"], status="held" if hold else 200, **{request_field: {key: value}}),
                            dict(selector=selector, value=value)] + ([] if hold else [shown(value, True)]))
    if plan["kind"] == "search-failure":
        failed = query(b, False)
        failed["respond"] = [dict(endpoint=model["list"], status=500, required=True, body={"msg": "请求失败"})]
        failed["checks"][0]["status"] = 500
        failed["checks"][-1] = dict(staleWithoutFeedback=shown(a, True)["selector"])
        retry = query(b, False)
        # Repeat the same search with the actual button, even on auto-search forms.
        retry["actions"] = ["entry"]
        retry["checks"].append(shown(a, False))
        return [query(a, False), failed, retry]
    return [query(a, late), query(b, False),
            dict(actions=[dict(release="first-search") if late else dict(wait=600)],
                 checks=[dict(selector=selector, value=b), shown(b, True), shown(a, False)])]

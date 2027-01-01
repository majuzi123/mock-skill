"""Single-route exploration over witnessed UI transitions."""
from __future__ import annotations

import os
import re
import subprocess
import time
from html import escape
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

from scripts._lib import load_json, sha256_text, write_json, write_text
from scripts.project_temp import configure_temp
from scripts import graph_planner, transition_probes as probes
from scripts.ux_checks import NEGATIVE, SUCCESS


REPEATED = "same form request repeated while pending"
LOCAL_SUCCESS = "success notice after a follow-up without an observed request"
WAITING = 3


def add_command(sub):
    cmd = sub.add_parser("transitions", help="从已有单页点击记录生成多步时序实验")
    cmd.add_argument("--from-run", required=True, type=Path, help="已有单页 run 目录")
    cmd.add_argument("--out", required=True, type=Path, help="新的实验目录")
    cmd.add_argument("--stage", choices=["plan", "run"], default="plan")
    cmd.add_argument("--limit", type=int, default=0, help="最多多少组对照，0 不限")
    cmd.add_argument("--jobs", type=int, default=4)
    cmd.add_argument("--depth-seconds", type=int, help="浏览器软预算，超时后只完成已启动的对照组")
    cmd.add_argument("--node-modules")
    cmd.add_argument("--llm-cmd", help="从标准输入接收规划提示的命令，默认读取 WEBDETECTOR_LLM_CMD 或交接文件")
    cmd.add_argument("--path-plans", type=Path, help="使用已有的整页路径 JSON，跳过模型调用")
    add_planner_flags(cmd)


def add_planner_flags(cmd):
    cmd.add_argument("--llm-paths", type=int, default=5,
                     help="默认开启整页模型规划，每页最多补充 5 条路径，设为 0 关闭")


def awaiting_answer(out):
    # Only resume the handoff, never overwrite a started browser run.
    return (out / "llm/awaiting.json").is_file() and not (out / "graph.json").exists()


def page_key(url):
    parsed = urlsplit(url)
    fragment = parsed.fragment.split("?")[0]
    return (parsed.scheme, parsed.netloc, parsed.path, fragment if fragment.startswith(("/", "!/")) else "")


def graph_from_run(folder):
    cfg = load_json(folder / "config.explore.json")
    if len(cfg["pages"]) != 1:
        raise ValueError("select a single page run directory")
    route, = cfg["pages"]
    if not route or "," in route:
        raise ValueError("expected one nonempty route")
    expected = page_key(cfg["base"] + route)
    paths, excluded = {}, Counter()
    for file in sorted((folder / "3-checklist").glob("clicks*.json")):
        report = folder / "5-render" / file.stem / "report.json"
        if not report.exists():
            excluded["missing-report"] += 1
            continue
        page, = load_json(report)
        if page["route"] != route or page_key(page["url"]) != expected:
            raise ValueError(f"inconsistent route in {report}")
        if not page["stable"] or page_key(page["finalUrl"]) != expected:
            excluded["unstable-or-redirected"] += 1
            continue
        # Merged states share a node only inside the batch that compared them.
        states = {s["id"]: s for s in page["states"]}
        rows = {row["id"]: row for row in page["candidates"]}
        observed = defaultdict(dict)
        missed = defaultdict(set)
        for row in page["candidates"]:
            req = row.get("followup")
            if not req or row.get("skippedActions"):
                continue
            if req["applied"] and not row.get("actionErrors"):
                observed[row["controlId"]][req["step"], req["key"]] = req["recorded"]
            elif (req["applied"] is False and req["recorded"] is False and
                  row.get("actionErrors") == [f"target request absent at action {req['step']}"]):
                # The followup target came from the normal click's sentAfter.
                # A late callback may miss injection on the second run.
                missed[row["controlId"]].add((req["step"], req["key"]))
        for c in load_json(file)[route]:
            actions = c["actions"]
            if c.get("respond") or not actions or any(not a.get("click") or set(a) - {"click", "or"} for a in actions):
                excluded["override-or-nonclick"] += 1
                continue
            source = "click:" + c["id"]
            row = rows.get(source)
            if not row or row.get("actionErrors") or row.get("skippedActions"):
                excluded["unobserved"] += 1
                continue
            target = row["outcome"].split(":")[-1]
            if target == "same-as-baseline":
                dest = "root"
            elif target in states and page_key(states[target]["finalUrl"]) == expected:
                dest = file.stem + "/" + target
            else:
                excluded["unknown-or-left-page"] += 1
                continue
            path = tuple(a["click"] for a in actions)
            requests = {k: recorded for (step, k), recorded in observed[source].items() if step == len(path)}
            request_log = [x for x in (row.get("actionRequests") or []) if x.get("step") == len(path)]
            if not request_log:
                request_log = [x for x in (row.get("sentAfter") or []) if x.get("step") == len(path)]
            commit = row.get("commitEvidence") or {}
            submits = (commit.get("mockedWrites", []) if commit.get("fields") and
                       (commit.get("closed") or commit.get("success")) else [])
            if (len(submits) == 1 and not commit.get("failedWrites") and
                    (len(path), submits[0]) in missed[source] and submits[0] not in requests):
                # Planning only. Both arms must independently demonstrate the
                # request on this step before assess() accepts any evidence.
                requests[submits[0]] = False
                edge_origin = {"controlOnly": submits[0]}
            else:
                edge_origin = {}
            action = actions[-1]
            if isinstance(action.get("click"), str) and action["click"].startswith("[data-uxb~="):
                # Data-block marks intentionally repeat for list-row controls.
                # Treat the first visible row as the source-scoped target,
                # without enabling a text fallback or a different block.
                action = dict(action, repeatedBlock=True)
            paths.setdefault(path, dict(to=dest, action=action, source=source, units=row.get("units", []),
                                        batch=file.stem, requests=requests, requestLog=request_log,
                                        submits=submits, **edge_origin))

    edges, reached = [], {(): ("root", [])}
    for path, edge in sorted(paths.items(), key=lambda item: len(item[0])):
        if path[:-1] not in reached:
            excluded["missing-prefix"] += 1
            continue
        start, prefix = reached[path[:-1]]
        eid = f"e{len(edges)+1}"
        edges.append(dict(edge, id=eid, start=start, prefix=prefix))
        reached[path] = (edge["to"], prefix + [eid])
    graph = dict(route=route, edges=edges, excluded=dict(excluded))
    probes.enrich(graph, folder)
    return graph


def experiments(graph):
    """Expand a frontier at both ends of the in-flight transition.

    At its source, only re-exercise the same request. At its destination try
    witnessed outgoing actions, even when their requests differ.
    """
    outgoing = defaultdict(list)
    nodes = {e["id"]: e for e in graph["edges"]}
    for e in nodes.values():
        outgoing[e["start"]].append(e)
    proposals = []
    def request_count(edge, key):
        rows = [row for row in edge.get("requestLog", []) if row.get("key") == key]
        if rows:
            return sum(max(1, int(row.get("occurrences", 1) or 1)) for row in rows)
        return 1 if key in edge.get("requests", {}) else 0

    for e in nodes.values():
        # Never invent replies to unrecorded setup requests.
        if any(False in nodes[k]["requests"].values() for k in e["prefix"]):
            continue
        for key, recorded in e["requests"].items():
            neighbors = [(e, "repeat")]
            neighbors += [(b, "peer") for b in outgoing[e["start"]]
                          if b != e and key in b["requests"]]
            if e["to"] != e["start"] and e["to"] != "root":
                neighbors += [(b, "next") for b in outgoing[e["to"]]]
            for b, relation in neighbors:
                for mode in (("late", "failure") if recorded else ("pending", "failure")):
                    proposals.append(dict(path=e["prefix"] + [e["id"], b["id"]], relation=relation,
                                          endpoint=key, recorded=recorded, mode=mode,
                                          formSubmit=key in e["submits"],
                                          targetOccurrences=request_count(e, key) or 1,
                                          followupOccurrences=request_count(b, key)))
    # Spend small budgets on in-flight writes and distinct continuations first.
    proposals.extend(probes.variations(graph, proposals))
    return sorted(proposals, key=lambda p: (p["mode"] == "failure", p["recorded"],
                                           p["endpoint"].startswith("GET "), p["relation"] == "peer"))


def _click_case(plan, edges, arm, wait, fault):
    path, key = plan["path"], plan["endpoint"]
    trigger = len(path) - 2
    actions, steps = [], []

    def step(label, action, replies, outcome):
        i = len(steps)
        actions.extend([{"begin": i}, action, {"checkpoint": i}])
        steps.append(dict(function=label, respond=replies, outcome=outcome, checks=[]))

    for i, eid in enumerate(path):
        edge = edges[eid]
        if wait and i > trigger:
            step("wait", {"wait": 600}, [dict(endpoint=key, pending=True)], "wait")
            continue
        replies = []
        if i == trigger:
            override = {"failure": dict(status=500), "pending": dict(pending=True),
                        "late": dict(recorded=True, hold="A"), "normal": dict(recorded=True)}[fault]
            replies.append(dict(endpoint=key, required=True, **override))
        # Every other request emitted by the same operation stays in the
        # background. Recorded responses are replayed from the seed; an
        # unrecorded response is held without contacting the backend.
        seen_background = set()
        for observed in edge.get("requestLog", []):
            other = observed.get("key")
            if not other or other in seen_background:
                continue
            seen_background.add(other)
            # A request to the target endpoint emitted by a later clicked
            # action is part of the experiment, not background traffic. For an
            # unrecorded write it must stay pending so repeatedPending can be
            # attributed to this later step instead of being auto-backgrounded.
            if other == key:
                if i > trigger:
                    replies.append(dict(endpoint=key, **(
                        dict(recorded=True) if observed.get("recorded") else dict(pending=True)
                    )))
                continue
            if observed.get("recorded"):
                replies.append(dict(endpoint=other, background=True, recorded=True))
            else:
                replies.append(dict(endpoint=other, background=True, pending=True))
        if not edge.get("requestLog"):
            for other, seen in edge.get("requests", {}).items():
                if other == key:
                    if i > trigger:
                        replies.append(dict(endpoint=key, **(
                            dict(recorded=True) if seen else dict(pending=True)
                        )))
                    continue
                if not seen and other not in seen_background:
                    replies.append(dict(endpoint=other, background=True, pending=True))
        action = edge["action"]
        if i > trigger and arm == "probe":
            action = dict(action, follow=True)
        step(eid, action, replies, fault if i == trigger else "click")
    if fault == "late":
        step("release", {"release": "A"}, [], "release")
    scenario = dict(transition=True, steps=steps)
    if plan.get("background"):
        steps[-1]["outcome"] = "pending"
        scenario.update(delayedRead=plan["background"], repeatTransition=True,
                        guardRelease=dict(edges[path[-1]]["action"], optional=True))
    return dict(actions=actions, scenario=scenario)


def compile_cases(graph, plans):
    edges = {e["id"]: e for e in graph["edges"] + graph.get("supplemental", [])}
    cases, controls = [], {}
    for plan in plans:
        path, mode, key = plan["path"], plan["mode"], plan["endpoint"]
        for arm in ("control", "probe"):
            # Recorded A: change delivery order/outcome, hold B fixed.
            # Unrecorded A: hold the fault fixed, change wait into action B.
            special = plan["relation"] in ("dialog", "query", "interrupt", "model")
            wait = not special and arm == "control" and not plan["recorded"]
            fault = "normal" if arm == "control" and plan["recorded"] else mode
            token = (tuple(path[:-1] if wait else path), key, fault, plan.get("background"))
            if plan["relation"] == "model":
                token = (tuple(path), key, plan["trigger"], plan["expect"], plan.get("background"))
            elif special:
                # The ordered query control always ends in a wait, even if
                # the failure probe's third action is an explicit retry.
                token = (tuple(path[:2] if plan["relation"] == "query" else path), key,
                         plan["relation"], plan.get("items"))
            if arm == "control" and token in controls:
                plan[arm] = controls[token]
                continue
            case = (probes.specialized_case(plan, edges, arm) if special
                    else _click_case(plan, edges, arm, wait, fault))
            name = ("m" if plan["relation"] == "model" else "s") + str(len(cases)+1)
            if arm == "control":
                controls[token] = name
            plan[arm] = name
            cases.append(dict(id=name, source="transition", **case))
    return cases


def assess(plan, rows, stable):
    if not stable:
        return "inconclusive", "unstable baseline"
    index = len(plan["path"]) - 2
    endpoint = plan["endpoint"]
    events = {}
    traces = {}
    guard = None
    for arm in ("control", "probe"):
        row = rows.get("transition:" + plan[arm])
        if not row or not row.get("trace"):
            return "inconclusive", f"{arm}: incomplete action (missing trace)"
        trace = row["trace"]
        traces[arm] = trace
        if row.get("actionErrors"):
            failures = row.get("actionFailures") or []
            if failures:
                first = failures[0]
                code = first.get("code") or first.get("kind") or "action-failed"
                detail = f"[{code}] {first.get('detail') or ''}".strip()
                step = first.get("step")
                step_text = f" at step {step + 1}" if isinstance(step, int) and step >= 0 else ""
                if first.get("category") == "action-failure" and re.search(
                        r"missing (?:dialog text|draft) field|missing local query input", str(detail), re.I):
                    return "inconclusive", f"{arm}: plan precondition unavailable: {detail}{step_text}"
                if first.get("category") == "action-failure" and code in {"selector-hidden", "selector-missing"}:
                    pending = [r for r in trace.get("requests", []) if r.get("via") == "background-pending"
                               and isinstance(r.get("step"), int) and r["step"] >= 0
                               and (not isinstance(step, int) or r["step"] <= step)]
                    if pending:
                        background = pending[0]
                        return "inconclusive", (
                            f"{arm}: background request has no recorded response: {background.get('key')} "
                            f"at step {background['step'] + 1}; target control was not reached")
            else:
                detail = str(row["actionErrors"][0])[:180]
            return "inconclusive", f"{arm}: incomplete action {detail}".strip()
        if row.get("skippedActions"):
            detail = row["skippedActions"][0].get("reason") or "skipped"
            return "inconclusive", f"{arm}: incomplete action (skipped: {detail})"
        late = arm == "probe" and plan["mode"] == "late"
        if trace["blocked"] or trace["unused"]:
            records = trace["blocked"] or trace["unused"]
            detail = records[0] if isinstance(records, list) and records else records
            if isinstance(detail, dict):
                message = detail.get("message") or detail.get("reason") or "request not observed"
                key = detail.get("key") or detail.get("endpoint")
                step = detail.get("step")
                if key and str(key) not in str(message):
                    message = f"{key}: {message}"
                if isinstance(step, int) and f"step {step + 1}" not in str(message):
                    message = f"{message} at step {step + 1}"
                detail = message
            return "inconclusive", f"{arm}: request isolation failed: {detail}"
        if plan["relation"] in ("query", "dialog", "interrupt", "model"):
            continue
        if plan.get("background"):
            reads = [r for r in trace["requests"] if r["key"] == plan["background"]]
            if (len(reads) != 1 or not reads[0].get("releasedUnderMask") or reads[0].get("step") != -1
                    or reads[0].get("finishedAtStep") != index + 1 or reads[0].get("cancelled")):
                return "inconclusive", f"{arm}: background delivery unverified"
        if len(trace["checkpoints"]) != len(plan["path"]) + int(late):
            return "inconclusive", f"{arm}: incomplete checkpoints"
        # Background labels only describe why a request was held. A request
        # to the experiment's target endpoint is still experiment evidence and
        # must be attributed to exactly the planned step.
        target = [r for r in trace["requests"] if r["key"] == endpoint]
        if any(r.get("cancelled") for r in target):
            return "inconclusive", f"{arm}: request cancelled"
        by_step = defaultdict(list)
        for event in target:
            if isinstance(event.get("step"), int) and event["step"] >= 0:
                by_step[event["step"]].append(event)
        first = by_step.get(index, [])
        window = trace["checkpoints"][index].get("retryWindow")
        failure = plan["mode"] == "failure" and (arm == "probe" or not plan["recorded"])
        if failure and not window:
            return "inconclusive", f"{arm}: failure window missing"
        if window and (window["attempts"] != len(first) or window["quietMs"] < 1600):
            return "inconclusive", f"{arm}: failure not settled"
        if len(first) > 1 and failure and all(
                r.get("serialRetry") and r["status"] == 500 and r.get("finishedAtStep") == index
                for r in first[1:]):
            first = first[:1]
        expected_targets = int(plan.get("targetOccurrences", 1) or 1)
        if len(first) != expected_targets:
            return "inconclusive", f"{arm}: request trigger count mismatch for {endpoint} at step {index + 1} (expected {expected_targets}, observed {len(first)})"
        for step, observed in sorted(by_step.items()):
            if step not in {index, index + 1} and observed:
                return ("inconclusive",
                        f"{arm}: target request count mismatch for {endpoint} at step {step + 1} "
                        f"(expected 0, observed {len(observed)})")
        for event in first:
            if event.get("background") or event.get("via") != "mock":
                return ("inconclusive",
                        f"{arm}: target endpoint treated as background ({endpoint} at step {index + 1})")
            if late:
                if event.get("deliveredAtStep") != index + 2 or event.get("finishedAtStep") != index + 2:
                    return "inconclusive", "late delivery not verified"
            elif plan["mode"] == "pending":
                if event["status"] != "pending" or "finishedAtStep" in event:
                    return "inconclusive", f"{arm}: request did not remain pending"
            elif event.get("finishedAtStep") != index:
                return "inconclusive", f"{arm}: response timing not verified"
            elif failure and event["status"] != 500:
                return "inconclusive", f"{arm}: expected HTTP 500"
        events[arm] = by_step.get(index + 1, [])
        if any(r.get("background") or r.get("via") == "background-pending" for r in events[arm]):
            return ("inconclusive",
                    f"{arm}: target endpoint treated as background ({endpoint} at step {index + 2})")
        boundary = trace["checkpoints"][index + 1].get("guard")
        if boundary:
            if (arm != "probe" or boundary.get("kind") not in probes.OPERATION_GUARD_KINDS
                    or boundary.get("confirmedMs", 0) < 600
                    or any(r["step"] == index + 1 for r in trace["requests"])
                    or not trace["checkpoints"][index + 1].get("image")):
                return "inconclusive", f"{arm}: unverified guard"
            guard = boundary.get("code") or boundary["kind"]
            continue
        if "followupOccurrences" in plan:
            expected_followup = int(plan.get("followupOccurrences") or 0)
            if not plan["recorded"] and arm == "control":
                expected_followup = 0
            if len(events[arm]) != expected_followup:
                return ("inconclusive",
                        f"{arm}: target request count mismatch for {endpoint} at step {index + 2} "
                        f"(expected {expected_followup}, observed {len(events[arm])})")
            if plan["recorded"] and any(r.get("finishedAtStep") != index + 1 for r in events[arm]):
                return "inconclusive", f"{arm}: second response not observed"
        elif plan["recorded"] and plan["relation"] != "next":
            if len(events[arm]) != 1 or events[arm][0].get("finishedAtStep") != index + 1:
                return "inconclusive", f"{arm}: second response not observed"
    if plan["relation"] in ("query", "dialog", "interrupt", "model"):
        return probes.assess_special(plan, traces)
    if not plan["recorded"] and events["control"]:
        return "inconclusive", "request also repeated without a click"
    if guard:
        return "guarded", guard
    if (plan["mode"] == "pending" and plan["relation"] == "repeat" and
            endpoint.split()[0] in {"POST", "PUT", "PATCH", "DELETE"} and
            any(r.get("repeatedPending") for r in events["probe"])):
        # POST also serves lookups. Only raise an issue when the original
        # action separately demonstrated a form commit.
        if plan["formSubmit"]:
            return "candidate", probes.INTERFERENCE if plan.get("background") else REPEATED
        return "observed", "repeat without form evidence"
    if not plan["recorded"] and plan["relation"] == "next":
        # A local change can legitimately succeed. Ask for review only when a
        # distinct action introduced a new success notice, without any other
        # observed request that could account for it.
        def notices(points):
            return {m["text"] for cp in points for m in cp.get("messages", [])
                    if SUCCESS.search(m["text"]) and not NEGATIVE.search(m["text"])}

        probe = traces["probe"]["checkpoints"]
        other = any(r["step"] >= index and (r["key"] != endpoint or r["step"] > index)
                    for t in traces.values() for r in t["requests"])
        if not other and notices(probe[-1:]) - notices(probe[:-1]) - notices(traces["control"]["checkpoints"]):
            return "candidate", LOCAL_SUCCESS
    return "observed", "sequence observed, no automatic verdict"


def summarize(out, graph, selected, seconds, report, *, planned=None, planner=None):
    rows = {r["id"]: r for r in report["candidates"]}
    edges = {e["id"]: e for e in graph["edges"] + graph.get("supplemental", [])}
    groups = defaultdict(list)
    route = graph["route"]
    slug = re.sub(r"^_|_$", "", re.sub(r"[^a-zA-Z0-9_]+", "_", route)) or "root"

    def prefix(pair):
        return "llm/" if pair.get("origin") == "llm" else ""

    def available(pair, point):
        image = out / prefix(pair) / "render" / slug / (point.get("image") or "")
        return image.is_file() and image.stat().st_size > 0

    for pair in selected:
        if pair["control"] in report.get("skippedByBudget", []):
            pair.update(status="skipped", reason="budget")
            continue
        stable = report.get("modelStable") if prefix(pair) else report.get("stable")
        pair["status"], pair["reason"] = assess(pair, rows, stable)
        if pair["status"] != "inconclusive":
            for arm in ("control", "probe"):
                points = rows["transition:" + pair[arm]]["trace"]["checkpoints"]
                if not all(available(pair, point) for point in points):
                    pair.update(status="inconclusive", reason=f"{arm}: missing step image")
                    break
        if pair["status"] == "candidate":
            button = edges[pair["path"][-1]]["action"]["click"]
            groups[pair["reason"], pair["endpoint"], button].append(pair)
    counts = Counter(p["status"] for p in selected)
    inconclusive_by_reason = Counter(inconclusive_category(p["reason"]) for p in selected if p["status"] == "inconclusive")
    guards_by_reason = Counter(p["reason"] for p in selected if p["status"] == "guarded")
    action_failure_by_reason = Counter(
        failure.get("code") or failure.get("kind") or "action-failed"
        for row in rows.values() for failure in (row.get("actionFailures") or [])
    )
    # A blocked retry after a settled failure can itself be a finding.
    # Keep it reviewable without claiming we clicked the disabled control.
    blocked_findings = sum(p["reason"] == probes.STUCK for p in selected)
    reviewable = counts["observed"] + counts["candidate"] + counts["guarded"]
    completed = reviewable - counts["guarded"] - blocked_findings
    strategies = defaultdict(Counter)
    for p in selected:
        strategies[probes.strategy(p)][p["status"]] += 1
    planned = len(selected) if planned is None else planned
    reviews = []
    lines = [f"# 单页交互对照 · {route}", "",
             f"生成 {planned} 组对照，入选 {len(selected)} 组，耗时 {seconds} 秒。待复核 {counts['candidate']} 组，"
             f"按接口、按钮和现象合并为 {len(groups)} 组。仅观察 {counts['observed']} 组，"
             f"控件受限 {counts['guarded']} 组，证据不足 {counts['inconclusive']} 组，"
             f"预算跳过 {counts['skipped']} 组。", "",
             f"实际完成操作和时序验证 {completed} 组。含已确认的控件受限，共 {reviewable} 组可复核。"
             "仅观察表示未自动判定问题，仍需结合界面判断。", ""]
    if planner:
        model = [p for p in selected if prefix(p)]
        planner["counts"] = Counter(p["status"] for p in model)
        lines += [f"整页规划 {planner['status']}，耗时 {planner['seconds']} 秒，"
                  f"新增 {len(model)} 组，待复核 {planner['counts']['candidate']} 组。"
                  " [规划记录](llm/planning.json) · [输入](llm/context.json)", ""]
        if model:
            lines += ["## 模型提出的补充路径", "",
                      "对照组保持等待，实验组在后续操作后放回旧响应。模拟提交成功沿用广度阶段的合成回包。", ""]
            for p in model:
                hypothesis = escape(" ".join(p["hypothesis"].split())).replace("`", "&#96;")
                lines.append(f"- {p['probe']} · {' → '.join(p['path'])} · {p['mode']} · {p['status']} · `{hypothesis}`")
                for arm in ("control", "probe"):
                    trace = rows.get("transition:" + p[arm], {}).get("trace") or {}
                    shots = [f"[{i}](llm/render/{slug}/{cp['image']})"
                             for i, cp in enumerate(trace.get("checkpoints", []), 1) if cp.get("image")]
                    if shots:
                        lines.append(f"  - {p[arm]} · " + " · ".join(shots))
            lines.extend(["", "[假设与预期](llm/pairs.json)", ""])
    if blocked_findings:
        lines += [f"待复核中有 {blocked_findings} 组在请求失败后仍受限，未执行重试，已从完成数扣除。", ""]
    if strategies:
        lines += ["| 对照类型 | 入选 | 仅观察 | 待复核 | 受限 | 证据不足 | 跳过 |",
                  "|---|---:|---:|---:|---:|---:|---:|"]
        for name, c in strategies.items():
            lines.append(f"| {name} | {sum(c.values())} | {c['observed']} | {c['candidate']} | "
                         f"{c['guarded']} | {c['inconclusive']} | {c['skipped']} |")
        lines.append("")
    if not selected:
        lines += ["没有可用的同页请求对照，本页未进行多步验证。请检查点击记录、页面稳定性和 --action-followups 设置。", ""]
    for (reason, endpoint, button), pairs in groups.items():
        reviews.append(dict(endpoint=endpoint, selector=button, reason=reason,
                            probes=[p["probe"] for p in pairs]))
        title = probes.TITLES.get(reason) or ("请求未结束时再次发送相同请求" if reason == REPEATED else "后续点击出现成功提示，未观察到新请求")
        lines += [f"## {title} · `{endpoint}`", ""]
        for p in pairs:
            lines.append(f"- {probes.strategy(p)} · {edges[p['path'][-1]]['source']}")
            for arm, label in (("control", "对照"), ("probe", "实验")):
                row = rows["transition:" + p[arm]]
                shots = [f"[第 {i} 步]({prefix(p)}render/{slug}/{cp['image']})"
                         for i, cp in enumerate(row["trace"]["checkpoints"], 1)]
                lines.append(f"  - {label}（{p[arm]}） " + " · ".join(shots))
        note = {REPEATED: "需复核该操作是否允许并发。", LOCAL_SUCCESS: "需复核该操作是否仅在前端生效。"}.get(reason, "请对照截图与逐步请求复核。")
        lines += ["", note + "测试未验证后端写入结果。", ""]
    if counts["guarded"]:
        lines += ["## 后续操作受限", "", "两次采样均确认按钮禁用或被遮挡。未执行该次点击，不计为已执行完整动作。", ""]
        for p in selected:
            if p["status"] == "guarded":
                point = next(cp for cp in rows["transition:" + p["probe"]]["trace"]["checkpoints"] if cp.get("guard"))
                lines.append(f"- [{p['probe']} · {p['reason']}](render/{slug}/{point['image']}) · {p['endpoint']}")
        lines.append("")
    if counts["inconclusive"]:
        lines += ["## 未能判定的原因", ""]
        reasons = Counter(p["reason"] for p in selected if p["status"] == "inconclusive")
        lines.extend(f"- {reason} × {n}" for reason, n in reasons.items())
        lines += ["", "| 归类 | 数量 |", "|---|---:|"]
        lines += [f"| {reason} | {n} |" for reason, n in sorted(inconclusive_by_reason.items())]
    write_text(out / "REPORT.md", "\n".join(lines) + "\n")
    metrics = dict(depth_planned=planned, depth_selected=len(selected), depth_replays=len(rows),
                   depth_completed=completed, depth_reviewable=reviewable,
                   depth_inconclusive_by_reason=dict(inconclusive_by_reason),
                   depth_candidates=counts["candidate"], depth_review_groups=len(groups),
                   depth_reviewed_by_llm=0, depth_guarded_by_reason=dict(guards_by_reason),
                   depth_action_failure_by_reason=dict(action_failure_by_reason))
    write_json(out / "results.json", dict(pairs=selected, counts=counts, reviewGroups=reviews, seconds=seconds,
                                           planned=planned, replays=len(rows), edges=len(graph["edges"]),
                                           supplemental=len(graph.get("supplemental", [])), strategies=strategies,
                                           blockedFindings=blocked_findings, **({"planner": planner} if planner else {}),
                                           evidence=dict(selected=len(selected), completed=completed, reviewable=reviewable),
                                           metrics=metrics))
    print(dict(counts))


def inconclusive_category(reason):
    text = str(reason).lower()
    if "unstable baseline" in text:
        return "unstable_baseline"
    if "missing step image" in text or "missing image" in text:
        return "missing_screenshot"
    if "plan precondition" in text:
        return "plan_precondition"
    if "incomplete action" in text or "left its starting page" in text:
        return "incomplete_action"
    if "no recorded successful" in text or "no successful json" in text:
        return "no_recorded_success_response"
    if "no recorded response" in text or "unverified request sequence" in text:
        return "background_or_target_not_recorded"
    if "ambiguous trigger" in text or "trigger count mismatch" in text:
        return "request_trigger_not_unique"
    if "blocked" in text or "unmatched" in text or "isolation failed" in text or "unisolated" in text:
        return "target_request_not_isolated"
    if "timing" in text or "pending" in text or "delivery" in text or "sequence" in text:
        return "response_timing_not_verified"
    if "guard" in text or "busy" in text or "dialog" in text or "retry" in text:
        return "operation_state_not_verified"
    return "other"


def run(args, *, pipeline=None):
    configure_temp()
    if args.limit < 0 or args.jobs < 1:
        raise ValueError("limit must be non-negative and jobs must be positive")
    budget = getattr(args, "depth_seconds", None)
    if budget is not None and not 1 <= budget <= 600:
        raise ValueError("depth-seconds must be between 1 and 600")
    folder = args.from_run.resolve()
    graph = graph_from_run(folder)
    plans = experiments(graph)
    selected = plans[:args.limit or None]
    limit = getattr(args, "llm_paths", 0)
    command = getattr(args, "llm_cmd", None)
    source = getattr(args, "path_plans", None)
    if limit < 0 or (source and (command or not limit or not source.is_file())):
        raise ValueError("check --llm-paths and --path-plans (use an existing file without --llm-cmd)")
    out = args.out.resolve()
    capacity = min(limit, args.limit - len(selected)) if args.limit else limit
    handoff = (capacity and args.stage == "run" and not command and not source
               and any(e["requests"] for e in graph["edges"]))
    pending = out / "llm/awaiting.json"
    resume = awaiting_answer(out)
    out.mkdir(parents=True, exist_ok=resume)
    if handoff:
        answer = out / "llm/answer.json"
        prompt = out / "llm/prompt.md"
        data = graph_planner.context(graph, plans)
        signature = sha256_text(graph_planner.prompt(data, capacity, answer))
        if resume and load_json(pending).get("signature") != signature:
            raise ValueError("点击图或规划参数已改变，请使用新的输出目录，避免复用旧答复")
        if not answer.is_file():
            graph_planner.propose(out / "llm", graph, plans, capacity, None, None, None, 0)
            write_json(pending, dict(signature=signature))
            print(f"整页路径规划等待模型。请将 {prompt} 交给模型，写入 {answer} 后重跑原命令。"
                  "也可配置 --llm-cmd 自动执行。", flush=True)
            return WAITING
        source = answer
    if resume:
        pending.unlink()
    write_json(out / "graph.json", graph)
    start = time.monotonic()
    planner = None
    extra = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = None
        if capacity and (command or source or args.stage == "plan"):
            future = pool.submit(graph_planner.propose, out / "llm", graph, plans, capacity, command,
                                 source, pipeline.env if pipeline else os.environ, min(budget or 60, 60))
        report = _render(args, pipeline, graph, selected, out, budget, start)
        if future:
            extra, planner = future.result()
            if pipeline and command and planner and planner.get("status") != "exported":
                pipeline.record_model_call()
    if extra:
        remaining = int((budget or 600) - (time.monotonic() - start))
        replay_start = time.monotonic()
        model = _render(args, pipeline, graph, extra, out / "llm", remaining, start)
        planner["replaySeconds"] = round(time.monotonic() - replay_start, 2)
        report["modelStable"] = model.get("stable")
        report["candidates"].extend(model["candidates"])
        report.setdefault("skippedByBudget", []).extend(model.get("skippedByBudget", []))
    if args.stage == "run":
        summarize(out, graph, selected + extra, round(time.monotonic() - start, 2), report,
                  planned=len(plans)+len(extra), planner=planner)
    return 0


def _render(args, pipeline, graph, selected, out, budget, start):
    folder = args.from_run.resolve()
    cases = compile_cases(graph, selected)
    if budget:
        # A waiting control can be shared by several continuations. Admit
        # them together so a deadline never leaves an unpaired observation.
        groups = {p[arm]: p["control"] for p in selected for arm in ("control", "probe")}
        for case in cases:
            case["scenario"]["budgetGroup"] = groups[case["id"]]
    write_json(out / "pairs.json", selected)
    write_json(out / "candidates.json", {graph["route"]: cases})
    print(f"{len(graph['edges'])} transitions, {len(selected)} pairs, {len(cases)} replays", flush=True)
    report = dict(candidates=[])
    if args.stage == "plan":
        return report
    if budget is not None and budget < 1:
        return dict(candidates=[], skippedByBudget=[c["id"] for c in cases])
    if cases:
        argv = ["--config", folder / "config.explore.json", "--pages", graph["route"],
                "--candidates", out / "candidates.json", "--no-checklist",
                "--jobs", str(args.jobs), "--out", out / "render"]
        if budget:
            argv += ["--depth-seconds", str(budget)]
        if pipeline is not None:
            # The marked breadth run already has a source-scoped login and
            # baseline. Keep its cache key and recheck incomplete recordings.
            flags = pipeline.render_flags(marked=True)
            if pipeline.args.depth_step_evidence:
                flags.append("--step-evidence")
            pipeline.node("depth", "explore.js", *argv, *flags)
        else:
            env = os.environ.copy()
            if args.node_modules:
                env["NODE_PATH"] = str(Path(args.node_modules).resolve())
            tool = Path(__file__).resolve().parents[1] / "tools" / "explore.js"
            if not budget:
                argv.append("--overlap-transitions")
            subprocess.run(["node", tool, *argv, "--step-evidence", "--profile-render", "--fast", "--no-freeze"],
                           env=env, check=True, timeout=max(1, 600 - (time.monotonic() - start)))
        rendered = load_json(out / "render/report.json")
        if budget and not rendered:
            perf = load_json(out / "render/performance.json")
            report["skippedByBudget"] = perf["skippedByBudget"][graph["route"]]
        else:
            report, = rendered
    return report

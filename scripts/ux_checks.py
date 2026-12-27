"""Independent UX oracles over completed single-page observations, regardless of planner."""
from collections import Counter, defaultdict
import re


LABELS = {
    "duplicate-notice": "同一步出现重复提示",
    "false-success": "请求失败后出现成功提示",
    "silent-failure": "请求失败后未观察到反馈",
    "busy": "请求结束后仍显示加载状态",
    "disabled": "请求失败后按钮仍禁用或无法重试",
    "draft-lost": "提交失败后输入被清空或表单关闭",
    "cancel-leak": "新打开的表单出现已取消的输入",
    "duplicate-write": "同一步重复发送相同写请求",
    "stale-list": "保存并重读后列表仍显示旧值",
}
SUCCESS = re.compile(r"成功|\bsuccess(?:ful(?:ly)?)?\b|\b(?:saved|created|updated|deleted)\b", re.I)
NEGATIVE = re.compile(r"失败|错误|异常|未成功|不成功|取消|\b(?:not|never|failed|error|unsuccessful)\b", re.I)


def evaluate(point, index, trace, op):
    """Yield applicable checks only. A missing observation is never evidence of a pass."""
    ui = point.get("ux")
    if not ui:
        return
    messages = point.get("messages", [])
    notices = defaultdict(set)
    for m in messages:
        if "element" in m and m.get("text") and len(m["text"]) < 80:
            notices[m["text"].strip()].add(m["element"])
    if notices:
        yield "duplicate-notice", max(map(len, notices.values())) > 1
    if "afterCancel" in ui:
        yield "cancel-leak", ui["afterCancel"] > 0

    # Reuse an explicit query window rather than adding a second wait.
    for c in point["checks"]:
        if c.get("check", {}).get("loadingAfterFailure"):
            yield "busy", not c["ok"]
        if c.get("check", {}).get("retryAvailable"):
            yield "disabled", not c["ok"]
    if not ui.get("settled"):
        return
    events = [r for r in trace.get("requests", []) if r.get("step") == index]
    mocked = [r for r in events if r.get("via") == "mock"]
    if not mocked or any(r.get("finishedAtStep") != index or r.get("status") in ("held", "pending") for r in mocked):
        return

    def failed(r):
        status = r.get("status")
        return status == "abort" or isinstance(status, int) and status >= 400

    failures = [r for r in mocked if failed(r)]
    writes = [r for r in mocked if r["key"].startswith(("POST ", "PUT ", "PATCH ", "DELETE "))]
    writing = bool(writes) and op not in ("query", "preview", "export")
    # A mixed set of unrelated calls cannot establish which operation a toast refers to.
    failure = (len(failures) == len(mocked) or
               (writing and all(failed(r) for r in writes) and len(failures) == len(writes)))
    if failure:
        yield "false-success", any(SUCCESS.search(m["text"]) and not NEGATIVE.search(m["text"]) for m in messages)
        if writing and ui.get("edited"):
            yield "draft-lost", bool(ui["cleared"] or ui["closed"])
        if ui.get("quietMs", 0) >= 1500:
            feedback = any(c.get("actual", {}).get("feedback") for c in point["checks"]
                           if c.get("check", {}).get("staleWithoutFeedback"))
            yield "silent-failure", not (messages or ui.get("inline") or feedback)
            if ui.get("beforeWait", {}).get("disabled"):
                yield "disabled", ui.get("disabled", False)

    if ui.get("quietMs", 0) >= 1500 and ui.get("beforeWait", {}).get("loading"):
        yield "busy", ui["loading"]
    if writing and not failures:
        expected_many = any(c.get("check", {}).get("count", 1) > 1 for c in point["checks"]
                            if c.get("check", {}).get("request"))
        if not expected_many and any("sameBody" in r for r in writes):
            yield "duplicate-write", any(r.get("sameBody") for r in writes)
        if ui.get("refresh") and any(r.get("via") == "fixture" and r.get("finishedAtStep") == index
                                     for r in events[events.index(writes[-1])+1:]):
            for field in ui["refresh"]:
                if field["oldVisible"] or field["newVisible"]:
                    yield "stale-list", field["oldVisible"] and not field["newVisible"]


def apply(rows, graph):
    """Run after control validation. Keep original failures and their replay identities intact."""
    ops = {f["id"]: f.get("op") for f in graph["functions"]}
    totals, hits = Counter(), Counter()
    observations, promoted = [], []
    for row in rows:
        if row["status"] == "inconclusive":
            continue
        trace = row["trace"]
        original = row["status"]
        for i, point in enumerate(trace["checkpoints"]):
            evaluated = {}
            for key, failed in evaluate(point, i, trace, ops.get(point.get("function"))):
                evaluated[key] = evaluated.get(key, False) or failed
            if not evaluated:
                continue
            point["uxChecks"] = evaluated
            totals.update(evaluated.keys())
            failures = [key for key, failed in evaluated.items() if failed]
            if not failures:
                continue
            hits.update(failures)
            observations.append(dict(id=row["id"], route=row["route"], step=i+1, function=point["function"],
                                     image=point.get("image"), signals=failures, original=original))
            if original == "pass":
                for key in failures:
                    check = dict(check=dict(ux=key), actual=True, expected=False, ok=False)
                    point["checks"].append(check)
                    row["failed"].append(check)
        if original == "pass" and row["failed"]:
            row["status"] = "candidate"
            promoted.append(row["id"])
    return dict(evaluated=totals, hits=hits, observations=observations, promoted=promoted, labels=LABELS)

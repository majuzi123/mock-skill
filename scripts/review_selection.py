"""Spend a bounded walkthrough budget on diverse, user-visible transitions."""
import re
from collections import Counter


_CREATE = re.compile(r"新增|添加|新建|创建|\b(?:new|create|add)\b", re.I)
_SUBMIT = re.compile(r"(?:确定|确认|提交|保存|发布|提交表单|保存权限|save(?:changes)?|submit|confirm|ok|publish)", re.I)
_FAILURE = re.compile(r" then (?:http[45]\d\d|timeout|pending) (\w+) ")


def action_risk(state):
    """Classify the recorded action, not an alternate cause of the same screenshot."""
    cause = (state.get("from") or [""])[0]
    if not cause.startswith("click:") or state.get("actionErrors") or state.get("skippedActions"):
        return "", 0
    labels = re.findall(r'"([^"]+)"', cause.split(" then ", 1)[0])
    if not labels:
        return "", 0
    failed = _FAILURE.search(cause)
    submit = _SUBMIT.fullmatch(re.sub(r"\s+", "", labels[-1]))
    create = bool(_CREATE.search(labels[0]))
    if submit and failed and " then pending " not in cause and failed[1] in {"POST", "PUT", "PATCH"}:
        # Silent failures and technical errors both warrant inspection.
        return "submit-failure", 5 + 2 * create + int(not state.get("toasts"))
    if failed and len(labels) > 1 and (submit or create) and not re.search(r"cancel|close|取消|关闭", labels[-1], re.I):
        if " then pending " in cause:
            return "action-pending", 1
        return "action-failure", 1 + int(bool(state.get("toasts")))
    if submit and " then " not in cause:
        errors = any(p.get("check") == "script-error" for p in state.get("problems") or [])
        return "submit", 1 + 2 * create + 3 * errors + int(state.get("writeObserved", False))
    return "", 0


def _include_actions(selected, order, states, limit):
    # Spend at most two of the usual twelve slots on a submit and a failure.
    # Prefer displacing repeated stress cases, not the only example of a risk.
    budget = min(2, limit // 6)
    if not budget:
        return selected
    actions = {key: action_risk(states[key]) for key in order}
    kinds = {key: risk(states[key])[0] for key in selected}
    for targets in ({"submit-failure", "action-failure", "action-pending"}, {"submit"}):
        if not budget:
            break
        if any(actions[key][0] in targets for key in selected):
            continue
        candidates = [k for k in order if actions[k][0] in targets]
        if not candidates:
            continue
        pages = Counter(k.split("/")[1] for k in selected)
        counts = Counter(kinds[k] for k in selected)

        def replace_cost(k):
            many = (states[k].get("from") or [""])[0].startswith("shape:many ")
            repeated = bool(kinds[k]) and counts[kinds[k]] > 1
            return (not many, not repeated, bool(kinds[k]), -selected.index(k))

        for key in sorted(candidates, key=lambda k: -actions[k][1]):
            screen = states[key].get("hash")
            same = [k for k in selected if screen and states[k].get("hash") == screen]
            choices = [k for k in (same or selected) if not actions[k][0]
                       and (pages[k.split("/")[1]] > 1 or k.split("/")[1] == key.split("/")[1])]
            if not choices:
                continue
            old = min(choices, key=replace_cost)
            selected[selected.index(old)] = key
            kinds[key] = actions[key][0]
            budget -= 1
            break
    return selected


def risk(state):
    causes = state.get("from") or []
    first = causes[0] if causes else ""
    change = (state.get("diff") or {}).get("ratio") or 0
    size = min(1, change) + min(1, state.get("pixelRatio") or 0)
    diff = state.get("diff") or {}
    messages = state.get("toasts") or []
    if any(n >= 4 for n in Counter(messages).values()):
        return "repeated-feedback", 12 + size
    if any(c.startswith("empty ") and re.search(r"permission|roles?\b|menu|route|authority|access", c, re.I) for c in causes):
        return "empty-access", 10 + size
    if first.startswith(("http500 ", "http403 ", "timeout ")) and (messages or state.get("messages")) and change > .08:
        # A short toast after a list disappears has no persistent explanation.
        if first.startswith("http") and change < .9 and diff.get("removed", 0) > 5 * diff.get("added", 0):
            return "failure-feedback", 9 + change
        return "failure-redirect", 5 + size
    if first.startswith("pending ") and .03 < change < .85:
        # Many elements disappeared with little visual change: inspect the remaining empty/loading cues.
        if (state.get("pixelRatio") or 0) < .05 and diff.get("removed", 0) > 5 * diff.get("added", 0):
            return "loading-subtle", 8 + change + (1 if re.search(r"menu|route|userInfo|/me\b", first, re.I) is None else 0)
        return "loading-content", 7 + size
    if first.startswith("click:") and " then " not in first and " > " not in first and not state.get("actionErrors"):
        if "icon button" in first and change > .05 and diff.get("removed", 0) > diff.get("added", 0):
            return "icon-toggle", 9 + size + (1 if diff.get("added", 0) <= 1 else 0)
        if re.search(r'新增|添加|新建|create|add\b', first, re.I):
            return "create", 9 + round(size, 1)
        if re.search(r'编辑|修改|edit\b', first, re.I):
            return "edit", 6 + size
    if first.startswith("shape:") and state.get("problems"):
        return "field-error", 5 + size
    return "", 0


def prioritize(order, states, limit):
    # Reserve part of the budget for the ordinary round-robin and novel causes.
    if limit <= 0 or len(order) <= limit:
        return order
    selected, pages, kinds, screens, causes = [], Counter(), set(), set(), set()
    pool = []
    for key in order:
        s = states[key]
        kind, score = risk(s)
        if kind:
            pool.append((key, kind, score, key.split('/')[1], s.get("hash"), tuple(sorted(s.get("from") or []))))
    while pool and len(selected) < (limit * 2 + 2) // 3:
        key, kind, _, page, screen, cause = max(pool, key=lambda row: row[2] - .35 * pages[row[3]])
        selected.append(key)
        kinds.add(kind)
        pages[page] += 1
        screens.add(screen)
        causes.add(cause)
        pool = [x for x in pool if x[1] not in kinds and not (x[4] and x[4] in screens) and x[5] not in causes]
    late = []
    for key in order:
        if key in selected:
            continue
        s = states[key]
        screen, cause = s.get("hash"), tuple(sorted(s.get("from") or []))
        if (screen and screen in screens) or (cause and cause in causes):
            late.append(key)
            continue
        selected.append(key)
        screens.add(screen)
        causes.add(cause)
        if len(selected) == limit:
            break
    return _include_actions((selected + late)[:limit], order, states, limit)

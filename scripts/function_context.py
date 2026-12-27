"""Read bounded, project-local evidence for one grounding request. Never execute app code."""
import re
from pathlib import Path

DECL = re.compile(r"^(?:export\s+)?(?:async\s+)?(?:function|const|let|var)\s+([\w$]+)")
IMPORT = re.compile(r"""\bfrom\s+['"]([^'"]+)['"]""")
EXT = (".ts", ".js", ".tsx", ".jsx", ".vue")


def exploration_context(graph, plans, previous=None):
    """Compact, page-local evidence for planning. No field values, messages or request bodies."""
    known = {node["id"]: node for node in graph["functions"]}
    observed = {fid: set() for fid in known}
    exercised = set()
    for row in (previous or {}).get("results", []):
        if row.get("status") not in ("pass", "candidate"):
            continue
        points = row.get("trace", {}).get("checkpoints", [])
        if not points or any(p.get("function") not in known or
                             known[p["function"]]["route"] != row["route"] or
                             p.get("route", row["route"]) != row["route"] for p in points):
            continue
        for p in points:
            observed[p["function"]].update(p.get("uxChecks", {}))
        exercised.add(tuple((p["function"], p["outcome"]) for p in points))
    # A rule is a planned observation, not proof that the path was exercised.
    proposed = {}
    for p in plans:
        proposed.setdefault(p["kind"], []).append(list(dict.fromkeys(s["function"] for s in p["steps"])))
    gaps = {}
    for fid, node in known.items():
        op = node["op"]
        if op in ("create", "update"):
            targets = ["draft-lost", "cancel-leak", "duplicate-write", "false-success", "silent-failure"]
        elif op == "query":
            targets = ["silent-failure", "busy", "disabled"]
        else:
            targets = ["false-success", "silent-failure"]
        missing = [t for t in targets if t not in observed[fid]]
        if missing:
            gaps[fid] = missing
    return dict(ruleIntents=proposed, exercised=sorted(exercised), unobserved=gaps)


def source_context(root, pages, nodes, bindings, collections, max_chars=42000):
    root = Path(root).resolve()
    files, references = {}, {}

    def read(file):
        if not file:
            return []
        path = (root / file).resolve()
        if (not path.is_relative_to(root) or path.suffix not in EXT or not path.is_file()
                or path.stat().st_size > 1024 * 1024 or "node_modules" in path.parts):
            return []
        if path not in files:
            files[path] = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return files[path]

    for n in nodes:
        b = bindings[n["id"]]
        for ref in [*n.get("evidence", []), *b.get("buttons", {}).values()]:
            f = ref.get("file") or pages[n["route"]]
            references.setdefault(f, []).append(ref)
        references.setdefault(pages[n["route"]], [])

    snippets, omitted = [], set()

    def add(file, lines, spans):
        nonlocal max_chars
        merged = []
        for start, end in sorted(spans):
            start, end = max(0, start), min(len(lines), end)
            if start >= end:
                continue
            if merged and start <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], end)
            else:
                merged.append([start, end])
        for start, end in merged:
            text = "\n".join(lines[start:end])
            if len(text) > max_chars:
                omitted.add(file)
                text = text[:max_chars]
            if text:
                snippets.append(dict(file=file, line=start + 1, text=text))
                max_chars -= len(text)

    related = set()
    for file, refs in references.items():
        lines = read(file)
        if not lines:
            continue
        spans, names = [], set()
        for ref in refs:
            if isinstance(ref.get("line"), int):
                spans.append((ref["line"] - 5, ref["line"] + 8))
            if ref.get("handler"):
                names.add(ref["handler"])
        declarations = {}
        for i, line in enumerate(lines):
            match = DECL.match(line)
            if match:
                name = match[1]
                end = next((j for j in range(i + 1, min(i + 100, len(lines)))
                            if DECL.match(lines[j]) or lines[j].startswith(("</script", "import ", "/**"))), i + 100)
                declarations[name] = (i, min(end, len(lines)))
                if re.search(r"rules|validator|initialForm|_STATUS_|^params$", name, re.I):
                    names.add(name)
            if re.search(r'v-model|:rules=|prop=|v-for=|:disabled=|@change=|:data=|:model-value=', line):
                spans.append((i - 2, i + 4))
            for src in IMPORT.findall(line):
                if not (src.startswith(("@/", "./", "../")) and re.search(r'api|service|types', src, re.I)):
                    continue
                base = Path("src") / src[2:] if src.startswith("@/") else Path(file).parent / src
                for target in [base, *(Path(str(base) + x) for x in EXT), *(base / ("index" + x) for x in EXT)]:
                    if read(target):
                        related.add(str(target))
                        if target.stem == "index":
                            related.add(str(target.with_name("types.ts")))
                        break
        # Follow local helpers referenced by an entry, submit or cancel handler.
        for _ in range(3):
            used = set()
            for name in names.intersection(declarations):
                i, end = declarations.pop(name)
                spans.append((i, end))
                used.update(re.findall(r"[\w$]+", "\n".join(lines[i:end])))
            names = used
        add(file, lines, spans)
    for route in {n["route"] for n in nodes}:
        via = (collections.get(route) or {}).get("via")
        if via:
            related.add(via)
    # Prefer the resource modules used by the selected pages over shared types.
    resources = {Path(f).parent.name for f in references}
    for file in sorted(related, key=lambda f: (Path(f).parent.name not in resources, f)):
        lines = read(file)
        if len(lines) > 125:
            omitted.add(file)
        add(file, lines, [(0, 125)])
    return dict(snippets=snippets, truncated=sorted(omitted))

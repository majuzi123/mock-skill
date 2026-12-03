#!/usr/bin/env python3
"""Starter inventory scanner.

Supports: simple router routes, Vue v-if/v-else-if/v-else/v-show, @click and href.
Known limits: navgraph returns no edges, fields returns no fields, variable routes,
helper closures, data-driven clicks and JSX conditionals are not resolved. A real
project must add project-specific scanners under preview/tmp/tools/ and record them in
00-scope.json.rescan.

Contract: read JSON_OUT (write JSON there) or print a human summary; include `scanner`;
never read/write 00-scope.json; never write timestamps or absolute paths; byte-identical
reruns; arrays sorted by ID codepoint.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import compute_page_keys, write_json  # noqa: E402

SOURCE_EXTS = {".vue", ".js", ".ts", ".jsx", ".tsx"}
ROUTER_DIRS = ("src/router", "src/routes")
PAGE_DIRS = ("src/pages", "src/views")
# Attributes may be double- or single-quoted and may contain the other quote,
# e.g. v-if="protocol === 'ws'". The old regex stopped at the inner quote.
VUE_COND_RE = re.compile(r"""\bv-(if|else-if|show)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
VUE_ELSE_RE = re.compile(r"\bv-else\b")
CLICK_RE = re.compile(r"""@click(?:\.\w+)?\s*=\s*(?:"([^"]*)"|'([^']*)')""")
HREF_RE = re.compile(r""":?href\s*=\s*(?:"([^"]*)"|'([^']*)')""")
TEST_PATH_RE = re.compile(r"(^|/)(__tests__|__mocks__|tests?)/|\.(spec|test)\.")


def iter_sources(root: Path, dirs: tuple[str, ...]) -> list[Path]:
    files: list[Path] = []
    for d in dirs:
        base = root / d
        if not base.exists():
            continue
        for ext in SOURCE_EXTS:
            files.extend(base.rglob(f"*{ext}"))
    return sorted(set(files))


def rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def normalize_component(root: Path, spec: str) -> str | None:
    spec = spec.strip().strip("'\"")
    if spec.startswith("@"):
        spec = "src/" + spec[2:].lstrip("/") if not spec.startswith("@/") else "src/" + spec[2:]
    elif spec.startswith("~/"):
        spec = "src/" + spec[2:]
    for prefix in ("./", "../"):
        if spec.startswith(prefix):
            spec = spec[len(prefix):]
    spec = spec.lstrip("/")
    candidates = [spec]
    if not Path(spec).suffix:
        candidates = [f"{spec}{ext}" for ext in (".vue", ".ts", ".js", ".tsx", ".jsx")]
    for cand in candidates:
        if (root / cand).is_file():
            return cand.rsplit(".", 1)[0]
    # Unresolved component: only keep if a matching page directory exists.
    if any((root / d / spec).exists() for d in PAGE_DIRS):
        return spec
    return None


def route_pages(root: Path) -> list[dict]:
    rows: list[dict] = []
    router_files = iter_sources(root, ROUTER_DIRS)
    for path in router_files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        lines = text.splitlines()
        current_path = None
        for idx, line in enumerate(lines, start=1):
            m_path = re.search(r'\bpath\s*:\s*["\']([^"\']*)["\']', line)
            if m_path:
                current_path = m_path.group(1)
            m_comp = re.search(r"\bcomponent\s*:\s*(?:\(\s*\)\s*=>\s*)?(?:import\()?\s*[\"']([^\"']+)[\"']", line)
            if not m_comp:
                m_comp = re.search(r"\bcomponent\s*:\s*(\w+)", line)
            if m_comp:
                raw = m_comp.group(1)
                if raw.endswith(".vue") or "/" in raw:
                    page = normalize_component(root, raw)
                    if page:
                        rows.append({
                            "id": f"{rel(root, path)}:{idx}:{page}",
                            "page": page,
                            "route": current_path or "",
                            "evidence": f"{rel(root, path)}:{idx}",
                        })
                current_path = None
    if not rows:
        for path in iter_sources(root, PAGE_DIRS):
            relpath = rel(root, path)
            if TEST_PATH_RE.search(relpath):
                continue
            page = relpath.rsplit(".", 1)[0]
            rows.append({
                "id": f"{relpath}:1:{page}",
                "page": page,
                "route": "",
                "evidence": f"{relpath}:1",
            })
    dedup: dict[str, dict] = {}
    for row in rows:
        dedup.setdefault(row["page"], row)
    return sorted(dedup.values(), key=lambda r: r["page"])


def branch_rows(root: Path, page_of_file: dict[str, str]) -> list[dict]:
    rows: list[dict] = []
    for path in iter_sources(root, PAGE_DIRS + ROUTER_DIRS + ("src/components",)):
        if path.suffix not in {".vue", ".jsx", ".tsx"}:
            continue
        relpath = rel(root, path)
        page = page_of_file.get(relpath)
        if not page:
            continue
        for idx, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            m = VUE_COND_RE.search(line)
            if m:
                expr = (m.group(2) if m.group(2) is not None else m.group(3) or "").strip()
                rows.append({"id": f"{relpath}:{idx}:{expr}", "page": page,
                             "file": relpath, "line": idx, "expr": expr})
                continue
            if VUE_ELSE_RE.search(line):
                rows.append({"id": f"{relpath}:{idx}:", "page": page,
                             "file": relpath, "line": idx, "expr": ""})
    return sorted(rows, key=lambda r: r["id"])


def click_rows(root: Path, page_of_file: dict[str, str]) -> list[dict]:
    rows: list[dict] = []
    for path in iter_sources(root, PAGE_DIRS):
        if path.suffix != ".vue":
            continue
        relpath = rel(root, path)
        page = page_of_file.get(relpath)
        if not page:
            continue
        for idx, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
            for m in CLICK_RE.finditer(line):
                handler = (m.group(1) if m.group(1) is not None else m.group(2) or "").strip()
                handler_name = re.split(r"[.(]", handler)[0] or "inline"
                rows.append({
                    "id": f"{relpath}:{idx}:{handler_name}",
                    "page": page,
                    "kind": "unrecognized",
                    "handler": handler_name,
                    "label": handler_name,
                    "file": relpath,
                    "line": idx,
                    "effects": [],
                    "targets": [],
                })
            for m in HREF_RE.finditer(line):
                target = (m.group(1) if m.group(1) is not None else m.group(2) or "").strip()
                if target.startswith(("http://", "https://", "//")):
                    kind = "external"
                elif target.startswith("#") or target.startswith("/"):
                    kind = "route"
                else:
                    kind = "unrecognized"
                rows.append({
                    "id": f"{relpath}:{idx}:href",
                    "page": page,
                    "kind": kind,
                    "handler": "href",
                    "label": target,
                    "file": relpath,
                    "line": idx,
                    "effects": [],
                    "targets": [target],
                })
    return sorted(rows, key=lambda r: r["id"])


def load_mapping(root: Path) -> dict[str, str]:
    """file -> page mapping derived from routes, falling back to directory ownership."""
    mapping: dict[str, str] = {}
    routes = route_pages(root)
    for row in routes:
        page = row["page"]
        mapping.setdefault(f"{page}.vue", page)
    return mapping


def page_for_file(root: Path, file_rel: str, pages: list[str]) -> str | None:
    for page in pages:
        if file_rel == f"{page}.vue":
            return page
    best = None
    for page in pages:
        if file_rel.startswith(page + "/"):
            if best is None or len(page) > len(best):
                best = page
    return best


def branch_eval(root: Path) -> dict:
    specs_dir = root / "preview/specs"
    branches_path = root / "preview/run/02-inventory/branches.json"
    if not branches_path.exists():
        return {"scanner": command_text("branch-eval"), "results": []}
    branches = json.loads(branches_path.read_text(encoding="utf-8")).get("branches", [])
    if not specs_dir.exists():
        return {"scanner": command_text("branch-eval"), "results": []}

    specs: dict[str, dict] = {}
    for spec_path in sorted(specs_dir.rglob("*.json")):
        spec = json.loads(spec_path.read_text(encoding="utf-8"))
        if spec.get("page"):
            specs[spec["page"]] = spec

    results = []
    for branch in sorted(branches, key=lambda b: b["id"]):
        page = branch.get("page")
        spec = specs.get(page, {})
        scenes = spec.get("scenarios", [])
        values = []
        for scene in scenes:
            ok, value = eval_expr(branch.get("expr", ""), scene_context(scene))
            if not ok:
                values.append(None)
            else:
                values.append(bool(value))
        if not values or any(v is None for v in values):
            status = "unverified"
        elif all(values):
            status = "always-true"
        elif not any(values):
            status = "always-false"
        else:
            status = "flipped"
        results.append({"id": branch["id"], "status": status})
    return {"scanner": command_text("branch-eval"), "results": results}


def scene_context(scene: dict) -> dict:
    ctx: dict[str, Any] = {}
    for key in ("vars", "store", "kv", "extraAttrs"):
        for k, v in (scene.get(key) or {}).items():
            ctx[k] = v
    entry = scene.get("entry") or ""
    for part in entry.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            ctx[k] = v
    for endpoint, payload in (scene.get("cgi") or {}).items():
        data = (payload or {}).get("data")
        if isinstance(data, dict):
            for k, v in data.items():
                ctx[k] = v
        ctx[endpoint] = payload
    return ctx


def eval_expr(expr: str, ctx: dict) -> tuple[bool, Any]:
    text = (expr or "").strip()
    if not text:
        return True, False
    text = text.replace("===", "==").replace("!==", "!=")
    text = text.replace("&&", " and ").replace("||", " or ")
    text = re.sub(r"\btrue\b", "True", text, flags=re.I)
    text = re.sub(r"\bfalse\b", "False", text, flags=re.I)
    text = re.sub(r"\bnull\b", "None", text, flags=re.I)
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return False, None
    try:
        return True, _eval_node(tree.body, ctx)
    except Exception:
        return False, None


def _eval_node(node: ast.AST, ctx: dict) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in ("True", "False", "None"):
            return {"True": True, "False": False, "None": None}[node.id]
        return ctx.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _eval_node(node.value, ctx)
        if isinstance(base, dict):
            return base.get(node.attr)
        return getattr(base, node.attr, None) if base is not None else None
    if isinstance(node, ast.Subscript):
        base = _eval_node(node.value, ctx)
        key = _eval_node(node.slice, ctx)
        try:
            return base[key]
        except Exception:
            return None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not _eval_node(node.operand, ctx)
    if isinstance(node, ast.BoolOp):
        values = [_eval_node(v, ctx) for v in node.values]
        if isinstance(node.op, ast.And):
            return all(values)
        return any(values)
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, ctx)
        for op, comparator in zip(node.ops, node.comparators):
            right = _eval_node(comparator, ctx)
            if isinstance(op, ast.Eq) and not left == right:
                return False
            if isinstance(op, ast.NotEq) and not left != right:
                return False
            if isinstance(op, ast.Lt) and not left < right:
                return False
            if isinstance(op, ast.LtE) and not left <= right:
                return False
            if isinstance(op, ast.Gt) and not left > right:
                return False
            if isinstance(op, ast.GtE) and not left >= right:
                return False
            left = right
        return True
    if isinstance(node, ast.Call):
        func = _eval_node(node.func, ctx)
        if callable(func):
            return func(*[_eval_node(a, ctx) for a in node.args])
        return None
    if isinstance(node, ast.List):
        return [_eval_node(e, ctx) for e in node.elts]
    if isinstance(node, ast.Dict):
        return {_eval_node(k, ctx): _eval_node(v, ctx) for k, v in zip(node.keys, node.values)}
    return None


def command_text(mode: str) -> str:
    root = os.environ.get("PROJECT_ROOT", ".")
    return f"PROJECT_ROOT={Path(root)} python3 preview/tmp/preview_scanner.py {mode}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=["routes", "branches", "clickmap", "navgraph", "fields", "branch-eval", "page-keys"])
    ap.add_argument("--root", default=os.environ.get("PROJECT_ROOT"))
    args = ap.parse_args()
    if not args.root:
        raise SystemExit("set PROJECT_ROOT or pass --root")
    root = Path(args.root).resolve()

    if args.mode == "routes":
        data = {"scanner": command_text("routes"), "routes": route_pages(root)}
    elif args.mode == "branches":
        pages = [r["page"] for r in route_pages(root)]
        mapping = {f"{p}.vue": p for p in pages}
        data = {"scanner": command_text("branches"), "branches": branch_rows(root, mapping)}
    elif args.mode == "clickmap":
        pages = [r["page"] for r in route_pages(root)]
        mapping = {f"{p}.vue": p for p in pages}
        data = {"scanner": command_text("clickmap"), "items": click_rows(root, mapping)}
    elif args.mode == "navgraph":
        data = {"scanner": command_text("navgraph"), "edges": []}
    elif args.mode == "fields":
        data = {"scanner": command_text("fields"), "fields": []}
    elif args.mode == "branch-eval":
        data = branch_eval(root)
    else:
        pages = sorted({r["page"] for r in route_pages(root)})
        data = {"pageKeys": compute_page_keys(pages)}
        write_json(root / "preview/run/02-inventory/page-keys.json", data)
        print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    out = os.environ.get("JSON_OUT")
    if out:
        write_json(out, data)
    else:
        counts = {k: len(v) for k, v in data.items() if isinstance(v, list)}
        print(json.dumps({"mode": args.mode, "scanner": data["scanner"], "counts": counts},
                         ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

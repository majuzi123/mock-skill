#!/usr/bin/env python3
"""S8: build nodes, edges, actions, candidates and the review HTML."""

from __future__ import annotations

import argparse
import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, sort_by_id, write_json, write_text  # noqa: E402


def load_optional(path: Path) -> dict:
    return load_json(path) if path.exists() else {}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    scope = load_json(run / "00-scope.json")
    nav = load_optional(run / "02-inventory/navgraph.json")
    clicks = load_optional(run / "02-inventory/clickmap.json")
    sitemap = load_optional(run / "sitemap-nodes.json")
    knowledge = load_optional(run / "scene-knowledge.json")
    if not knowledge:
        knowledge = load_optional(root / "preview/scene-knowledge.json")

    page_aliases = {alias: page for alias, page in (knowledge.get("pageAliases") or {}).items()}

    pages = set(scope.get("pages", []))
    for edge in nav.get("edges", []):
        pages.add(edge.get("from"))
        pages.add(edge.get("to"))
    for node in sitemap.get("nodes", []):
        pages.add(node.get("id"))
    pages = sorted(p for p in pages if p)

    shots = [p for p in sorted((root / "preview/pages").rglob("*.png"))]
    used = set()
    nodes = []
    for page in pages:
        key = scope.get("pageKeys", {}).get(page, page.rsplit("/", 1)[-1])
        prefixes = {key}
        prefixes.update(alias for alias, target in page_aliases.items() if target == page)
        groups = []
        for prefix in prefixes:
            matched = [p for p in shots if p.name.startswith(f"{prefix}--")]
            if matched:
                groups.append(matched)
        matched = max(groups, key=len) if groups else []
        for item in matched:
            used.add(item)
        screenshots = [{"file": f"pages/{item.relative_to(root / 'preview/pages').as_posix()}",
                        "label": item.stem.split("--", 1)[-1]} for item in matched]

        assert_file = run / "assertions" / f"{page}.json"
        assertions = load_optional(assert_file).get("scenes", [])
        title = next((n.get("title") for n in sitemap.get("nodes", []) if n.get("id") == page), None) or page
        nodes.append({
            "id": page,
            "title": title,
            "screenshots": screenshots,
            "assertions": assertions,
            "jumpNote": "",
            "returnNote": "",
            "outgoing": sum(1 for e in nav.get("edges", []) if e.get("from") == page),
        })

    edges = sort_by_id(nav.get("edges", []))
    actions = sort_by_id(clicks.get("items", []))
    unmatched = [f"pages/{p.relative_to(root / 'preview/pages').as_posix()}" for p in shots if p not in used]

    candidates = []
    for node in nodes:
        if not node["screenshots"] and node["outgoing"]:
            candidates.append({"type": "missing-screenshot", "page": node["id"],
                               "detail": "page has outgoing edges but no screenshot"})
    for action in actions:
        if action.get("kind") == "external" and not any(a.get("from", "").startswith(action.get("file", "")) for a in []):
            candidates.append({"type": "external-jump", "id": action.get("id"),
                               "page": action.get("page"), "detail": "external jump may lose context"})
    for node in nodes:
        labels = " ".join(a.get("label", "") for a in actions if a.get("page") == node["id"])
        if any(word in labels for word in ("删除", "停用", "清空")) and not any(word in labels for word in ("确认", "取消")):
            candidates.append({"type": "strong-action-without-confirmation", "page": node["id"],
                               "detail": "delete-like action without visible confirmation"})

    bundle = {
        "schemaVersion": 1,
        "nodes": nodes,
        "edges": edges,
        "actions": actions,
        "unmatchedVisualState": sorted(unmatched),
        "candidates": sorted(candidates, key=lambda c: (c.get("type", ""), c.get("page", ""), c.get("id", ""))),
    }
    write_json(run / "interaction-bundle.json", bundle)

    cards = "".join(
        f"<section><h3>{html.escape(n['title'])}</h3><p>{html.escape(n['id'])}</p>"
        f"<p>{len(n['screenshots'])} screenshots · {n['outgoing']} outgoing</p>"
        + "".join(f"<img src='../{html.escape(s['file'])}' loading='lazy'>" for s in n["screenshots"])
        + "</section>" for n in nodes
    )
    page = f"""<!doctype html><meta charset="utf-8"><title>Interaction path review</title>
<style>body{{font-family:sans-serif;margin:24px}}section{{margin-bottom:32px}}
img{{max-width:320px;border:1px solid #ddd;margin:4px}}</style>
<h1>Interaction path review</h1><p>{len(nodes)} pages · {len(edges)} edges · {len(actions)} actions</p>{cards}"""
    write_text(run / "interaction-path-review.html", page)
    print(f"bundle nodes={len(nodes)} edges={len(edges)} actions={len(actions)} unmatched={len(unmatched)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

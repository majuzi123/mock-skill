#!/usr/bin/env python3
"""S8：为审查 Agent 生成证据卡、用户旅程和覆盖率。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import load_json, require_root, write_json, write_text  # noqa: E402


def load_optional(path: Path) -> dict:
    return load_json(path) if path.exists() else {}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    args = ap.parse_args()
    root = require_root(args.root)
    run = root / "preview/run"
    bundle = load_json(run / "interaction-bundle.json")
    ledger = load_json(run / "transition-review-ledger.json")
    knowledge = load_optional(run / "scene-knowledge.json") or load_optional(root / "preview/scene-knowledge.json")

    cards = []
    for node in bundle["nodes"]:
        if node["screenshots"]:
            for shot in node["screenshots"]:
                cards.append({
                    "cardId": f"EC-{node['id']}--{shot['label']}",
                    "pageId": node["id"],
                    "title": node["title"],
                    "screenshot": shot["file"],
                    "assertions": [a for a in node.get("assertions", []) if (a.get("scene") or a.get("id")) == shot["label"]],
                    "incoming": [e["id"] for e in bundle["edges"] if e.get("to") == node["id"]],
                    "outgoing": [e["id"] for e in bundle["edges"] if e.get("from") == node["id"]],
                    "actions": [a["id"] for a in bundle["actions"] if a.get("page") == node["id"]],
                })
        else:
            cards.append({
                "cardId": f"EC-{node['id']}--missing",
                "pageId": node["id"],
                "title": node["title"],
                "screenshot": None,
                "status": "missing-screenshot",
                "incoming": [e["id"] for e in bundle["edges"] if e.get("to") == node["id"]],
                "outgoing": [e["id"] for e in bundle["edges"] if e.get("from") == node["id"]],
                "actions": [a["id"] for a in bundle["actions"] if a.get("page") == node["id"]],
            })

    goals = knowledge.get("goals", [])
    journeys = []
    for goal in goals:
        hints = set(goal.get("pageHints") or [])
        keywords = goal.get("keywords") or []
        mapped = []
        for node in bundle["nodes"]:
            if node["id"] in hints:
                mapped.append({"pageId": node["id"], "confidence": "knowledge-provided", "evidence": "explicit-hint"})
                continue
            haystack = f"{node['id']} {node['title']} " + " ".join(s["label"] for s in node["screenshots"])
            score = sum(1 for kw in keywords if kw and kw in haystack)
            if score:
                mapped.append({"pageId": node["id"], "confidence": "candidate", "evidence": f"keyword:{score}"})
        mapped = sorted(mapped, key=lambda m: (m["confidence"] != "knowledge-provided", -len(m["evidence"])))[:8]
        journeys.append({"goalId": goal.get("goalId"), "name": goal.get("name"),
                         "mappedPages": mapped,
                         "status": "mapped" if mapped else "no-ui-evidence"})

    reviewed = sum(1 for e in ledger.get("entries", []) if e.get("status") != "pending")
    total = len(ledger.get("entries", []))
    coverage = {
        "schemaVersion": 1,
        "transitionCoverage": {"total": total, "reviewed": reviewed},
        "stepCoverage": {"total": len(bundle["nodes"]), "reviewed": len({c["pageId"] for c in cards})},
    }

    write_json(run / "evidence-cards.json", {"cards": cards})
    write_json(run / "journeys.json", {"goals": journeys})
    journeys_dir = run / "journeys"
    journeys_dir.mkdir(parents=True, exist_ok=True)
    for index, journey in enumerate(journeys, start=1):
        name = str(journey.get("goalId") or f"G{index}").replace("/", "_")
        write_json(journeys_dir / f"{name}.json", journey)
    write_json(run / "coverage-report.json", coverage)
    lines = ["# AI review packet", "",
             f"- pages: {len(bundle['nodes'])}",
             f"- transitions: {total}",
             f"- evidence cards: {len(cards)}",
             f"- goals mapped: {sum(1 for j in journeys if j['status'] == 'mapped')}/{len(journeys)}", "",
             "Read `ai-review-packet.md`, then `transition-packets/*.json`. Every packet must",
             "cite the images it actually opened. Submit through `review_queue.py submit`."]
    write_text(run / "ai-review-packet.md", "\n".join(lines) + "\n")
    print(f"cards={len(cards)} journeys={len(journeys)} coverage={reviewed}/{total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

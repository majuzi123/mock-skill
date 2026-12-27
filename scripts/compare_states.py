"""Compare saved state reports without a browser. Keep batch counts separate from DOM hashes."""
import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def collect(root, routes):
    batches, cases, units, fingerprints, baselines = {}, Counter(), set(), set(), set()
    for report in sorted((root / "5-render").glob("*/report.json")):
        for p in read(report):
            route = p["route"]
            if routes and route not in routes:
                continue
            batch = report.parent.name
            candidates = p["candidates"]
            states = [s for s in p["states"] if s["id"] != "baseline"]
            baseline, = [s for s in p["states"] if s["id"] == "baseline"]
            baselines.add((route, baseline["hash"]))
            fingerprints.update((route, s["hash"]) for s in states)
            units.update((route, u) for u in p["baselineUnits"])
            for c in candidates:
                cases[batch, route, c["id"]] += 1
                units.update((route, u) for u in c["units"])
            batches[batch, route] = dict(
                candidates=len(candidates), states=len(states), withToast=sum(bool(s.get("toasts")) for s in states),
                invalid=len(p.get("invalid", [])), unmapped=len(p.get("unmapped", [])),
                actionErrors=sum(bool(c.get("actionErrors")) for c in candidates),
                unstable=int(not p["stable"]))
    if not batches or set(routes) - {r for _, r in batches}:
        raise ValueError(f"missing requested render reports under {root}")
    totals = Counter()
    for row in batches.values():
        totals.update(row)
    totals.update(units=len(units), distinctDOM=len(fingerprints - baselines))
    return batches, totals, cases, units, fingerprints | baselines


def compare(before, after, routes=()):
    a, left, old, previous, old_hashes = collect(before, routes)
    b, right, new, current, new_hashes = collect(after, routes)
    return dict(before=left, after=right,
                batches=[dict(batch=k[0], route=k[1], before=a.get(k), after=b.get(k)) for k in sorted(a.keys() | b.keys())],
                missingCases=sorted((old-new).elements()), addedCases=sorted((new-old).elements()),
                missingUnits=sorted(previous-current), addedUnits=sorted(current-previous),
                missingDOM=sorted(old_hashes-new_hashes), addedDOM=sorted(new_hashes-old_hashes))


def functional(root, routes=()):
    out = root / "functional"
    pages = [p for p in read(out / "render/report.json") if not routes or p["route"] in routes]
    rows = [r for r in read(out / "results.json")["results"] if not routes or r["route"] in routes]
    if not pages or set(routes) - {p["route"] for p in pages}:
        raise ValueError(f"missing requested function reports under {root}")
    verdicts = {(r["route"], "function:" + r["id"]): r["status"] for r in rows}
    groups = defaultdict(list)
    for p in pages:
        for s in p["states"]:
            for name in s["from"]:
                status = verdicts.get((p["route"], name))
                if status in ("pass", "candidate"):
                    groups[p["route"], s["id"]].append((name, status))
    paths = [r for r in rows if r["status"] != "inconclusive"]
    visits = [(p.get("route", r["route"]), p.get("hash")) for r in paths for p in r["trace"]["checkpoints"]]
    last = {(p.get("route", r["route"]), p.get("hash")) for r in paths for p in r["trace"]["checkpoints"][-1:]}
    complete = all(h for _, h in visits)
    return dict(verdicts=Counter(verdicts.values()), finalStates=sum(len(p["states"])-1 for p in pages),
                checkpoints=len(visits), stepDOM=len(set(visits)) if complete else None,
                intermediateOnlyDOM=len(set(visits)-last) if complete else None,
                mixedVerdicts=[dict(route=k[0], state=k[1], cases=v) for k, v in groups.items()
                               if len({status for _, status in v}) > 1])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--before", required=True, type=Path)
    ap.add_argument("--after", required=True, type=Path)
    ap.add_argument("--route", action="append", default=[])
    ap.add_argument("--functions", action="append", type=Path, default=[])
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    result = compare(args.before, args.after, args.route)
    result["functional"] = {str(f): functional(f, args.route) for f in args.functions}
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps([result["before"], result["after"]]))

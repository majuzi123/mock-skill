"""Re-run candidate paths with their controls. Keep denominators separate from discovery."""
from collections import Counter
import hashlib
import json


def fingerprint(project, row, control):
    # Ignore hypothesis IDs, wording, screenshot names and actual transient values.
    def path(r):
        return [[p.get("route", r["route"]), p["function"], p["outcome"]]
                for p in r["trace"]["checkpoints"]]
    failed = [[i, c.get("check")] for i, p in enumerate(row["trace"]["checkpoints"])
              for c in p["checks"] if not c["ok"]]
    payload = [project, path(row), path(control) if control else None,
               sorted(failed, key=lambda x: json.dumps(x, sort_keys=True))]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:20]


def group_candidates(rows, controls, project):
    groups = {}
    by_id = {r["id"]: r for r in rows}
    for row in rows:
        if row["status"] != "candidate":
            continue
        control = controls.get(row["id"])
        key = fingerprint(project, row, by_id.get(control))
        row["issueId"] = key
        group = groups.setdefault(key, dict(issueId=key, route=row["route"], control=control,
                                  checks=[c.get("check") for c in row["failed"]], scenarios=[]))
        group["scenarios"].append(row["id"])
    return groups


def reproduce(out, result, compiled, controls, rounds, execute):
    candidates = [row for row in result["results"] if row["status"] == "candidate"]
    wanted = {r["id"] for r in candidates}
    wanted.update(controls[k] for k in list(wanted) if k in controls)
    subset = {route: [c for c in cases if c["id"] in wanted] for route, cases in compiled.items()}
    subset = {r: cases for r, cases in subset.items() if cases}
    records = {r["id"]: dict(id=r["id"], issueId=r["issueId"], control=controls.get(r["id"]), attempts=[])
               for r in candidates}
    # A primary assertion can reproduce even when the accompanying toast disappears.
    for observation in result.get("uxChecks", {}).get("observations", []):
        entry = records[observation["id"]]
        for code in observation["signals"]:
            entry.setdefault("uxSignals", []).append(dict(step=observation["step"], code=code, attempts=[]))
    if records:
        for i in range(1, rounds + 1):
            folder = out / "replay" / str(i)
            folder.mkdir(parents=True, exist_ok=True)
            repeated = execute(folder, subset)
            actual = {r["id"]: r for r in repeated["results"]}
            for key, entry in records.items():
                observed = actual.get(key, {})
                state = observed.get("status", "inconclusive")
                if state == "candidate":
                    state = "matched" if entry["issueId"] == observed.get("issueId") else "different"
                entry["attempts"].append(dict(round=i, status=state, evidence=f"replay/{i}/results.json"))
                points = observed.get("trace", {}).get("checkpoints", [])
                for signal in entry.get("uxSignals", []):
                    step = signal["step"]
                    checks = points[step-1].get("uxChecks", {}) if step <= len(points) else {}
                    signal["attempts"].append(checks.get(signal["code"]) if state != "inconclusive" else None)
    for entry in records.values():
        counts = Counter(x["status"] for x in entry["attempts"])
        entry["counts"] = counts
        entry["stable"] = counts["matched"] == rounds if rounds else None
        for signal in entry.get("uxSignals", []):
            signal["stable"] = all(signal["attempts"]) if rounds else None
    stable = {v["issueId"] for v in records.values() if v["stable"]}
    index = dict(rounds=rounds, stableGroups=len(stable), scenarios=list(records.values()))
    (out / "reproduction.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")
    if rounds:
        with (out / "FUNCTIONS.md").open("a", encoding="utf-8") as report:
            report.write(f"\n## 独立复现\n\n[复现记录](reproduction.json)中有 {len(stable)} 组线索至少有一条路径在全部 {rounds} 轮触发相同断言。复现不计入首次执行。\n\n")
            for record in records.values():
                links = " ".join(f"[{a['round']} {a['status']}]({a['evidence']})" for a in record["attempts"])
                report.write(f"- {record['id']}  {record['issueId']}  {links}\n")
    return index


def collect_runs(roots, legacy_project=None):
    """Combine evidence across runs without inflating counts for repeated experiments."""
    issues = {}
    for root in roots:
        out = root / "functional"
        data = json.loads((out / "results.json").read_text(encoding="utf-8"))
        rows = {r["id"]: r for r in data["results"]}
        prior = {k: g.get("control") for g in data.get("reviewGroups", []) for k in g["scenarios"]}
        replay_file = out / "reproduction.json"
        records = json.loads(replay_file.read_text(encoding="utf-8"))["scenarios"] if replay_file.exists() else []
        stable = {(s["id"], s["issueId"]) for s in records if s["stable"]}
        for row in rows.values():
            if row["status"] != "candidate":
                continue
            key = row.get("issueId")
            if not key:
                if not legacy_project or row["id"] not in prior:
                    raise ValueError(f"{root} lacks issue IDs. Older runs need reviewGroups and --legacy-project")
                key = fingerprint(legacy_project, row, rows.get(prior[row["id"]]))
            issue = issues.setdefault(key, dict(route=row["route"], runs={}, reproduced=False))
            issue["runs"].setdefault(str(root), []).append(row["id"])
            issue["reproduced"] |= (row["id"], key) in stable
    return dict(groups=len(issues), reproduced=sum(i["reproduced"] for i in issues.values()), issues=issues)


if __name__ == "__main__":
    import argparse
    from pathlib import Path
    parser = argparse.ArgumentParser(description="按功能路径、对照和断言合并多个运行目录中的异常记录")
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--legacy-project", help="缺少 issueId 的旧结果对应的项目名，必须与新运行一致")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = collect_runs(list(dict.fromkeys(args.runs)), args.legacy_project)
    args.out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

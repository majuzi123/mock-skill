from __future__ import annotations

import json
import sys
from pathlib import Path

from conftest import load_json, run, write_json

RULES = None


def call(script: str, root: Path, *args: str, skill_root: Path) -> int:
    return run([sys.executable, str(skill_root / "scripts" / script), "--root", str(root), *args], root).returncode


def build_review(root: Path, skill_root: Path) -> None:
    for script in ("build_review.py", "review_method.py", "enrich_review_packets.py", "ai_inputs.py"):
        proc = run([sys.executable, str(skill_root / "scripts" / script), "--root", str(root)], root)
        assert proc.returncode == 0, f"{script}: {proc.stdout}"


def make_result(packet: dict, verdict: str = "pass", with_finding: bool = False) -> dict:
    rules = packet["reviewRules"]
    results = []
    for rule_id in rules:
        if with_finding and rule_id == "UX-05":
            results.append({"ruleId": rule_id, "status": "finding",
                            "observation": "列表工具栏在空数据时被压缩，按钮组贴边"})
        else:
            results.append({"ruleId": rule_id, "status": "pass",
                            "observation": "检查通过，未发现明显问题"})
    findings = []
    if with_finding:
        findings.append({
            "ruleId": "UX-05", "severity": "major", "confidence": "proven",
            "title": "空数据时工具栏贴边", "impact": "主操作被挤压",
            "recommendation": "保留工具栏最小高度",
            "evidence": ["pages/home--正常态.png", "src/views/home.vue:5"],
        })
    return {
        "transitionId": packet["transitionId"],
        "verdict": verdict,
        "imagesInspected": list(packet["imagesToInspect"]),
        "ruleResults": results,
        "findings": findings,
    }


def submit(root: Path, skill_root: Path, tmp_path: Path, result: dict) -> int:
    path = tmp_path / f"{result['transitionId']}-{result['verdict']}.json"
    write_json(path, result)
    return run([sys.executable, str(skill_root / "scripts/review_queue.py"),
                "submit", str(path), "--root", str(root)], root).returncode


def test_review_pipeline_and_queue(run_root: Path, skill_root: Path, tmp_path: Path) -> None:
    build_review(run_root, skill_root)
    packets = sorted((run_root / "preview/run/transition-packets").glob("*.json"))
    assert packets
    packet = load_json(packets[0])
    assert packet["imagesToInspect"]

    assert call("selftest_guards.py", run_root, skill_root=skill_root) == 0

    good = make_result(packet)
    assert submit(run_root, skill_root, tmp_path, good) == 0

    short_images = make_result(packet)
    short_images["imagesInspected"] = short_images["imagesInspected"][:-1]
    assert submit(run_root, skill_root, tmp_path, short_images) == 1

    short_rules = make_result(packet)
    short_rules["ruleResults"] = short_rules["ruleResults"][:-1]
    assert submit(run_root, skill_root, tmp_path, short_rules) == 1

    source_only = make_result(packet, verdict="finding", with_finding=True)
    source_only["findings"][0]["evidence"] = ["src/views/home.vue:5"]
    assert submit(run_root, skill_root, tmp_path, source_only) == 1

    finding = make_result(packet, verdict="finding", with_finding=True)
    assert submit(run_root, skill_root, tmp_path, finding) == 0
    findings = load_json(run_root / "preview/run/ai-findings.json")["findings"]
    assert len(findings) == 1

    assert call("audit_component_layout.py", run_root, skill_root=skill_root) == 0
    assert call("audit_interaction_logic.py", run_root, skill_root=skill_root) == 0
    assert call("build_live_review_queue.py", run_root, skill_root=skill_root) == 0
    queue = load_json(run_root / "preview/run/live-review-queue.json")
    assert len(queue["items"]) == 1


def test_live_writeback_and_gates(run_root: Path, skill_root: Path, tmp_path: Path) -> None:
    build_review(run_root, skill_root)
    packet = load_json(sorted((run_root / "preview/run/transition-packets").glob("*.json"))[0])
    assert submit(run_root, skill_root, tmp_path, make_result(packet, "finding", True)) == 0

    finding = load_json(run_root / "preview/run/ai-findings.json")["findings"][0]
    obs = {
        "findingId": finding["id"],
        "liveCheck": {
            "status": "confirmed", "environment": "test", "environmentName": "fixture",
            "url": "https://example.test/home", "build": "v1",
            "steps": ["打开首页", "清空数据"], "expected": "工具栏保留",
            "actual": "工具栏贴边", "reproducedAt": "2026-01-15T08:00:00+08:00",
            "evidence": ["pages/home--正常态.png"], "writeRequired": False,
        },
    }
    obs_path = tmp_path / "obs.json"
    write_json(obs_path, obs)
    proc = run([sys.executable, str(skill_root / "scripts/apply_live_review.py"),
                "--root", str(run_root), "--input", str(obs_path)], run_root)
    assert proc.returncode == 0, proc.stdout

    assert call("check_reproduction_gate.py", run_root, skill_root=skill_root) == 0
    assert call("dedupe_findings.py", run_root, skill_root=skill_root) == 0
    assert call("human_report.py", run_root, skill_root=skill_root) == 0
    assert (run_root / "preview/run/human-report.md").is_file()

    proc = run([sys.executable, str(skill_root / "scripts/annotate_screenshot.py"),
                "--root", str(run_root), "--image", "pages/home--正常态.png",
                "--box", "0,0,1,1"], run_root)
    assert proc.returncode == 0, proc.stdout
    assert (run_root / "preview/run/annotated/home--正常态.png").is_file()

    proc = run([sys.executable, str(skill_root / "scripts/check_issue_evidence.py"),
                "--root", str(run_root), "--evidence", "pages/home--正常态.png"], run_root)
    assert proc.returncode == 0, proc.stdout


def test_style_dependency_detection(run_root: Path, skill_root: Path) -> None:
    pkg = load_json(run_root / "package.json")
    pkg["dependencies"] = {"element-plus": "^2.0.0"}
    write_json(run_root / "package.json", pkg)
    proc = run([sys.executable, str(skill_root / "scripts/check_style_deps.py"),
                "--root", str(run_root), "--strict"], run_root)
    assert proc.returncode == 1
    report = load_json(run_root / "preview/run/style-deps.json")
    assert report["missingCss"] == ["element-plus"]

    main = run_root / "src/main.js"
    main.write_text("import 'element-plus/dist/index.css'\n", encoding="utf-8")
    proc = run([sys.executable, str(skill_root / "scripts/check_style_deps.py"),
                "--root", str(run_root), "--strict"], run_root)
    assert proc.returncode == 0, proc.stdout


def test_batch_grouping_validation_and_resume(tmp_path, skill_root):
    folder = tmp_path / "preview/run"
    packets = []
    for i, page in enumerate(["home", "other", "home", "home"]):
        tid = f"TR-{i}"
        packet = dict(transitionId=tid, transition={"pageId": page}, reviewRules=["UX-05"],
                      imagesToInspect=[f"pages/{page}--正常态.png", f"pages/{i}.png"])
        write_json(folder / "transition-packets" / f"{tid}.json", packet)
        packets.append(packet)
    ledger = folder / "transition-review-ledger.json"
    write_json(ledger, {"entries": [dict(transitionId=p["transitionId"], status="pending") for p in packets]})

    def queue(*args):
        return run([sys.executable, str(skill_root / "scripts/review_queue.py"), *args,
                    "--root", str(tmp_path), "--size", "2"], tmp_path)

    first = json.loads(queue("next-batch").stdout)
    assert first["packets"] == [packets[0], packets[2]]
    assert len(first["imagesToInspect"]) == 3
    draft = tmp_path / "result.json"
    good = [make_result(packets[0], "finding", True), make_result(packets[2])]
    for bad in [good[:1], good[:1] * 2, good[:1] + [make_result(packets[1])],
                [good[0], dict(good[1], imagesInspected=good[0]["imagesInspected"])],
                [good[0], dict(good[1], ruleResults=[])]]:
        write_json(draft, bad)
        assert queue("submit-batch", str(draft)).returncode != 0
        assert not (folder / "transition-results").exists()
        assert not (folder / "ai-findings.json").exists()
        assert all(e["status"] == "pending" for e in load_json(ledger)["entries"])
    write_json(draft, good)
    assert queue("submit-batch", str(draft)).returncode == 0
    assert queue("submit-batch", str(draft)).returncode != 0
    assert load_json(folder / "coverage-report.json")["transitionCoverage"]["reviewed"] == 2
    assert len(load_json(folder / "ai-findings.json")["findings"]) == 1
    for i in (1, 3):
        assert json.loads(queue("next-batch").stdout)["packets"] == [packets[i]]
        write_json(draft, [make_result(packets[i])])
        assert queue("submit-batch", str(draft)).returncode == 0
    assert not queue("next-batch").stdout


def test_reviewers_side_by_side_get_separate_pages_and_lose_no_result(tmp_path, skill_root):
    folder = tmp_path / "preview/run"
    packets = []
    for i, page in enumerate(["home", "other", "home", "third", "other"]):
        tid = f"TR-{i}"
        packet = dict(transitionId=tid, transition={"pageId": page}, reviewRules=["UX-05"],
                      imagesToInspect=[f"pages/{page}--正常态.png", f"pages/{i}.png"])
        write_json(folder / "transition-packets" / f"{tid}.json", packet)
        packets.append(packet)
    ledger = folder / "transition-review-ledger.json"
    write_json(ledger, {"entries": [dict(transitionId=p["transitionId"], status="pending") for p in packets]})
    script = [sys.executable, str(skill_root / "scripts/review_queue.py")]
    tail = ["--root", str(tmp_path), "--size", "4"]

    served = {}
    for shard in ("0/2", "1/2"):
        out = run([*script, "next-batch", "--shard", shard, *tail], tmp_path).stdout
        served[shard] = [p["transitionId"] for p in json.loads(out)["packets"]]
    assert served == {"0/2": ["TR-0", "TR-2"], "1/2": ["TR-1", "TR-4"]}
    # a batch of another reviewer is refused; both reviewers submitting at the same moment keep both results
    other = tmp_path / "other.json"
    write_json(other, [make_result(packets[1]), make_result(packets[4])])
    assert run([*script, "submit-batch", str(other), "--shard", "0/2", *tail], tmp_path).returncode != 0
    mine = tmp_path / "mine.json"
    write_json(mine, [make_result(packets[0], "finding", True), make_result(packets[2])])
    import subprocess
    both = [subprocess.Popen([*script, "submit-batch", str(f), "--shard", s, *tail], cwd=tmp_path) for f, s in ((mine, "0/2"), (other, "1/2"))]
    assert [p.wait() for p in both] == [0, 0]
    status = {e["transitionId"]: e["status"] for e in load_json(ledger)["entries"]}
    assert status == {"TR-0": "finding", "TR-1": "pass", "TR-2": "pass", "TR-3": "pending", "TR-4": "pass"}
    assert len(load_json(folder / "ai-findings.json")["findings"]) == 1
    # the third page belongs to the first reviewer; without a shard everything left is served
    assert json.loads(run([*script, "next-batch", "--shard", "0/2", *tail], tmp_path).stdout)["packets"] == [packets[3]]
    assert not run([*script, "next-batch", "--shard", "1/2", *tail], tmp_path).stdout
    assert json.loads(run([*script, "next-batch", *tail], tmp_path).stdout)["packets"] == [packets[3]]


def test_single_page_batches_stay_fixed_on_resume(tmp_path):
    from scripts.review_queue import batch_ids, next_batch, schedule

    directory = tmp_path / "transition-packets"
    entries = {}
    for i in range(26):
        tid = f"TR-{i:04d}"
        entries[tid] = dict(transitionId=tid, status="pending")
        write_json(directory / f"{tid}.json", dict(transitionId=tid, transition=dict(pageId="one"),
                   imagesToInspect=["normal.png" if i != 12 else "different.png", f"{i}.png"]))
    batches = batch_ids(entries, directory, 6)
    assert [len(b) for b in batches] == [6, 6, 1, 6, 6, 1]
    assert batches[2] == ["TR-0012"]
    # Only two slots remain. A completed batch must not shift later IDs to a different worker.
    def fetch(i):
        return [p["transitionId"] for p in next_batch(entries, directory, 6, (i, 2))]
    assert fetch(0) == batches[0] and fetch(1) == batches[1]
    for tid in batches[0]:
        entries[tid]["status"] = "pass"
    assert fetch(0) == batches[2] and fetch(1) == batches[1]
    for tid in batches[3] + batches[5] + batches[1][:2]:
        entries[tid]["status"] = "pass"
    plan = schedule(entries, directory, 6, 4)
    assert plan == [[batches[4]], [batches[1][2:]], [batches[2]]]
    assert len(schedule(entries, directory, 1, 4)) == 4


def test_pipeline_parallel_same_page_and_fallback(tmp_path, skill_root):
    import re
    import shlex
    import threading
    from types import SimpleNamespace
    from main import Pipeline

    pipe = object.__new__(Pipeline)
    pipe.args = SimpleNamespace(skip_llm=False, llm_cmd="test-reviewer", review_jobs=4,
                                review_batch_size=6, legacy=False, review_all_rules=False, compact_review=True)
    pipe.review = tmp_path / "review"
    pipe.review_inputs = lambda: ([], [], [], None, "unchanged")
    folder = pipe.review / "preview/run"
    directory = folder / "transition-packets"
    ids = [f"TR-{i:04d}" for i in range(13)]
    for tid in ids:
        write_json(directory / f"{tid}.json", dict(transitionId=tid, transition=dict(pageId="home"),
                   imagesToInspect=["pages/home--正常态.png", f"pages/{tid}.png"], reviewRules=["UX-05"]))
    write_json(folder / "transition-review-ledger.json",
               dict(entries=[dict(transitionId=tid, status="pending") for tid in ids]))
    write_json(pipe.review / "input-digest.json", "unchanged")
    (pipe.review / "select.txt").write_text("")
    barrier = threading.Barrier(3, timeout=20)
    received = {}

    def reviewer(step, prompt, tag=""):
        commands = re.findall(r"`([^`]+)`", prompt.read_text())
        fetch = shlex.split(next(c for c in commands if " next-batch " in c))
        submit = shlex.split(next(c for c in commands if " submit-batch " in c))
        if tag:
            assert "--scheduled" in fetch and "--scheduled" in submit
            barrier.wait()
        batch = json.loads(run(fetch, tmp_path).stdout)["packets"]
        received[tag] = [p["transitionId"] for p in batch]
        if tag == "w1":
            return 1
        draft = tmp_path / f"{tag}-result.json"
        write_json(draft, [dict(transitionId=p["transitionId"], imagesInspected=p["imagesToInspect"],
                                ruleResults=[], verdict="pass", findings=[]) for p in batch])
        submit[submit.index("<result-file>")] = str(draft)
        assert run(submit, tmp_path).returncode == 0
        assert not run(fetch, tmp_path).stdout
        return 0

    pipe.run_llm = reviewer
    assert pipe.step_review() == "13 packets reviewed, 0 findings"
    assert received == {"w0": ids[:6], "w1": ids[6:12], "w2": ids[12:], "": ids[6:12]}
    assert load_json(folder / "coverage-report.json")["transitionCoverage"] == dict(total=13, reviewed=13)
    pipe.run_llm = lambda *args: sys.exit("completed packets were resubmitted")
    assert pipe.step_review() == "13 packets reviewed, 0 findings"


def test_only_the_rules_that_are_not_satisfied_need_an_answer(tmp_path, skill_root):
    sys.path.insert(0, str(skill_root / "scripts"))
    from review_queue import validate
    packet = dict(transitionId="TR-1", transition={"pageId": "home"}, reviewRules=["UX-05", "UX-06"],
                  imagesToInspect=["pages/home--正常态.png"])
    full = make_result(dict(packet, reviewRules=["UX-05"]), "finding", True)
    assert validate(packet, full) == ["ruleResults must contain exactly the reviewRules"]
    assert validate(packet, full, findings_only=True) == []
    assert validate(packet, dict(full, ruleResults=[], findings=[], verdict="pass"), findings_only=True) == []
    # a satisfied rule is left out, a rule is named once, and only rules of the packet are named
    for extra in ({"ruleId": "UX-06", "status": "pass", "observation": "fine"},
                  dict(full["ruleResults"][0]),
                  {"ruleId": "UX-99", "status": "finding", "observation": "x"}):
        assert validate(packet, dict(full, ruleResults=full["ruleResults"] + [extra]), findings_only=True)


def test_grouping_keeps_independent_defects_and_raw_evidence(tmp_path, skill_root):
    folder = tmp_path / "preview/run"
    ledger = folder / "transition-review-ledger.json"
    ids = ["TR-01", "TR-02"]
    write_json(ledger, {"entries": [dict(transitionId=t, status="pending") for t in ids]})
    batch = []
    for tid in ids:
        packet = dict(transitionId=tid, transition={"pageId": "home"}, reviewRules=["UX-05", "UX-08"],
                      imagesToInspect=["pages/home--正常态.png", f"pages/{tid}.png"])
        write_json(folder / "transition-packets" / f"{tid}.json", packet)
        result = make_result(packet, "finding", True)
        primary = result["findings"][0]
        primary["issueKey"] = "empty-user-redirect"
        result["ruleResults"][1]["status"] = "finding"
        result["findings"].extend([
            dict(primary, ruleId="UX-08", title="误导文案", confidence="candidate",
                 severity="critical", evidence=[packet["imagesToInspect"][1]]),
            dict(primary, title="独立问题", issueKey="password-visible"),
        ])
        batch.append(result)

    path = tmp_path / "observations.json"
    command = [sys.executable, str(skill_root / "scripts/review_queue.py"), "submit-batch", str(path),
               "--root", str(tmp_path), "--require-issue-key"]
    batch[-1]["findings"][-1]["issueKey"] = " "
    write_json(path, batch)
    assert run(command, tmp_path).returncode == 1
    assert not (folder / "ai-findings.json").exists()
    batch[-1]["findings"][-1]["issueKey"] = "password-visible"
    write_json(path, batch)
    assert run(command, tmp_path).returncode == 0
    saved = load_json(folder / "ai-findings.json")["findings"]
    assert len(saved) == 4
    for tid, result in zip(ids, batch):
        a, b = [f for f in saved if f["transitionId"] == tid]
        assert a["observationCount"] == 2 and a["ruleIds"] == ["UX-05", "UX-08"]
        assert a["confidence"] == "candidate" and a["severity"] == "critical"
        assert a["evidence"][-1] == f"pages/{tid}.png"
        assert b["issueKey"] == "password-visible"
        assert load_json(folder / "transition-results" / f"{tid}.json") == result
        assert next(e for e in load_json(ledger)["entries"] if e["transitionId"] == tid)["findings"] == [a["id"], b["id"]]


def test_duplicate_rule_observations_preserve_separate_findings(tmp_path, skill_root):
    folder = tmp_path / "preview/run"
    ledger = folder / "transition-review-ledger.json"
    ids = ["TR-01", "TR-02"]
    write_json(ledger, {"entries": [dict(transitionId=t, status="pending") for t in ids]})
    batch = []
    for tid in ids:
        images = ["pages/home--正常态.png", f"pages/{tid}.png"]
        packet = dict(transitionId=tid, transition={"pageId": "home"}, reviewRules=["UX-05"],
                      imagesToInspect=images)
        write_json(folder / "transition-packets" / f"{tid}.json", packet)
        result = make_result(packet, "finding", True)
        first = result["ruleResults"][0]
        first.update(issueKey="toolbar", evidence=images[:1])
        result["ruleResults"].append(dict(first, issueKey="header", observation=f"{tid} 表头被截断",
                                          evidence=images))
        finding = result["findings"][0]
        finding["issueKey"] = "toolbar"
        result["findings"].append(dict(finding, issueKey="header", title="表头被截断", evidence=images[1:]))
        batch.append(result)

    path = tmp_path / "batch.json"
    command = [sys.executable, str(skill_root / "scripts/review_queue.py"), "submit-batch", str(path),
               "--root", str(tmp_path), "--findings-only", "--require-issue-key"]
    # One invalid finding still rejects the entire batch, even when all duplicate rows are repairable.
    refs = batch[1]["findings"][1].pop("evidence")
    write_json(path, batch)
    assert run(command, tmp_path).returncode == 1
    assert all(e["status"] == "pending" for e in load_json(ledger)["entries"])
    assert not (folder / "ai-findings.json").exists()
    assert not (folder / "transition-results/TR-01.json").exists()

    batch[1]["findings"][1]["evidence"] = refs
    write_json(path, batch)
    assert run(command, tmp_path).returncode == 0
    assert load_json(path) == batch
    for tid, original in zip(ids, batch):
        saved = load_json(folder / "transition-results" / f"{tid}.json")
        merged, = saved["ruleResults"]
        assert merged["mergedObservations"] == original["ruleResults"]
        assert merged["observation"] == "\n".join(r["observation"] for r in original["ruleResults"])
        assert merged["evidence"] == original["imagesInspected"]
        assert "issueKey" not in merged
        assert saved["findings"] == original["findings"]
        assert submit(tmp_path, skill_root, tmp_path, original) == 0
        assert load_json(folder / "transition-results" / f"{tid}.json") == saved
    assert [f["issueKey"] for f in load_json(folder / "ai-findings.json")["findings"]] == [
        "toolbar", "header", "toolbar", "header"]


def test_rule_normalization_never_masks_invalid_or_conflicting_rows():
    from scripts.review_queue import normalize_rule_results, validate

    packet = dict(transitionId="TR-1", reviewRules=["UX-05"], imagesToInspect=["pages/home--正常态.png"])
    result = make_result(packet, "finding", True)
    first, = result["ruleResults"]
    for invalid in [dict(first, status="pass"), dict(first, status="needs-runtime-check"),
                    dict(first, observation=" "), dict(first, evidence="bad")]:
        raw = dict(result, ruleResults=[first, invalid])
        assert validate(packet, normalize_rule_results(raw), findings_only=True)
    unknown = dict(first, ruleId="UX-99")
    assert validate(packet, normalize_rule_results(dict(result, ruleResults=[first, unknown, unknown])),
                    findings_only=True)
    normalized = normalize_rule_results(dict(result, ruleResults=[first, first]))
    assert normalize_rule_results(normalized) == normalized
    assert normalized["ruleResults"][0]["observation"] == first["observation"]
    assert validate(dict(packet, reviewRules=["UX-05", "UX-06"]), normalized)

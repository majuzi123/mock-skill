#!/usr/bin/env python3
"""One entry point for the state-construction and verification pipeline.

    python3 main.py run     --config project.json --out <dir> [options]
    python3 main.py status  --out <dir>
    python3 main.py restore --config project.json

The pipeline has seven steps (plus the recording that feeds them). Each step calls the tools in
tools/ in a fixed order and writes its results under <dir>. A finished step is skipped on the next
`run`, so the pipeline can be stopped and continued. See PIPELINE.md for the full description.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

SKILL = Path(__file__).resolve().parent
TOOLS = SKILL / "tools"
NODE_MODULES = ["playwright-core", "@vue/compiler-sfc", "@babel/parser", "@babel/traverse"]
MARK_BYTES = re.compile(rb' data-(?:u|uxb)="[^"]*"')
WAITING = 3  # exit code: the pipeline stopped because it waits for an LLM result

# name, number on the slides, what it does
CLICKS = ["clicks", "clicks2", "clicks3", "clicks4", "clicks5", "clicks6"]  # one render folder per level of the block graph

STEPS = [
    ("record", "0", "open every page once and record the API responses"),
    ("inventory", "1", "list content blocks and buttons in the source, mark the blocks"),
    ("links", "2", "link response fields to the places in the templates, confirm by clicking"),
    ("checklist", "3", "build the fixed checklist (per endpoint, per field, per button)"),
    ("render-checklist", "5", "run the checklist on the real pages, freeze every state"),
    ("propose", "4", "LLM: propose how to show the blocks that are still hidden"),
    ("render-proposals", "5", "run the LLM proposals on the real pages, freeze every state"),
    ("checks", "6", "program checks: page checks and relation checks"),
    ("review", "7", "LLM: rule walkthrough of the states, with the cause of each state"),
    ("summary", "-", "collect the numbers"),
]
NAMES = [s[0] for s in STEPS]


class Stop(Exception):
    """A step cannot continue; the message tells the user what to do."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def say(text: str = "") -> None:
    print(text, flush=True)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


class Pipeline:
    def __init__(self, args):
        self.args = args
        self.cfg_path = Path(args.config).resolve()
        self.cfg = read_json(self.cfg_path)
        for key in ("root", "base", "pages"):
            if key not in self.cfg:
                raise Stop(f"config is missing \"{key}\" ({self.cfg_path})")
        if not isinstance(self.cfg["pages"], dict) or not self.cfg["pages"]:
            raise Stop('config "pages" must be an object: {"/route": "src/views/page.vue", ...}')
        self.root = (self.cfg_path.parent / self.cfg["root"]).resolve()
        if not (self.root / "src").is_dir():
            raise Stop(f"project root has no src/ folder: {self.root}")
        for route, file in self.cfg["pages"].items():
            if not (self.root / file).is_file():
                raise Stop(f"page file of {route} not found: {self.root / file}")
        self.pages = self.cfg["pages"]
        self.pages_json = json.dumps(self.pages, ensure_ascii=False)
        self.routes = ",".join(self.pages)
        self.out = Path(args.out).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "logs").mkdir(exist_ok=True)
        self.state_path = self.out / "state.json"
        self.state = read_json(self.state_path) if self.state_path.exists() else {"done": {}}
        self.env = dict(os.environ)
        modules = args.node_modules or self.cfg.get("nodeModules")
        if modules:
            modules = str((self.cfg_path.parent / modules).resolve()) if not os.path.isabs(modules) else modules
            self.env["NODE_PATH"] = modules + (os.pathsep + self.env["NODE_PATH"] if self.env.get("NODE_PATH") else "")
        elif (SKILL / "node_modules").is_dir() and not self.env.get("NODE_PATH"):
            self.env["NODE_PATH"] = str(SKILL / "node_modules")
        # the tools read a config without "root" and with the pages as a list
        self.explore_cfg = self.out / "config.explore.json"
        write_json(self.explore_cfg, {**{k: v for k, v in self.cfg.items() if k not in ("root", "pages", "name", "nodeModules")}, "pages": list(self.pages)})
        # result locations
        o = self.out
        self.rec = o / "0-record"
        self.inv = o / "1-inventory" / "inventory.json"
        self.points = o / "1-inventory" / "points.json"
        self.graph = o / "2-links" / "graph.json"
        self.flow = o / "2-links" / "flow.json"
        self.probe = o / "2-links" / "probe.json"
        self.cand_fields = o / "3-checklist" / "fields.json"
        self.cand_clicks = o / "3-checklist" / "clicks.json"
        self.blocks = o / "3-checklist" / "blocks.json"
        self.runs = o / "5-render"
        self.targets = o / "4-propose" / "targets.json"
        self.prompt4 = o / "4-propose" / "prompt.md"
        self.cand_llm = o / "4-propose" / "candidates.json"
        self.skipped = o / "4-propose" / "skipped.json"
        self.checks = o / "6-checks"
        self.review = o / "7-review"
        for d in (self.inv.parent, self.graph.parent, self.cand_fields.parent, self.runs, self.targets.parent, self.checks):
            d.mkdir(parents=True, exist_ok=True)

    # ---- helpers -------------------------------------------------------------------------------

    def node(self, step: str, tool: str, *argv, ok=(0,)) -> str:
        cmd = ["node", str(TOOLS / tool), *[str(a) for a in argv]]
        log = self.out / "logs" / f"{step}.log"
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"\n$ {' '.join(shlex.quote(c) for c in cmd)}\n")
            fh.flush()
            started = time.time()
            p = subprocess.run(cmd, env=self.env, cwd=str(self.out), text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            fh.write(p.stdout)
            fh.write(f"[exit {p.returncode}, {time.time() - started:.0f}s]\n")
        tail = [line for line in p.stdout.strip().splitlines() if line.strip()][-6:]
        for line in tail:
            say(f"    {line[:200]}")
        if p.returncode not in ok:
            raise Stop(f"{tool} failed (exit {p.returncode}); full output in {log}")
        return p.stdout

    def explore(self, step: str, name: str, candidates: Path | None, marked: bool = True) -> Path:
        out = (self.rec if name == "record" else self.runs / name)
        argv = ["--config", self.explore_cfg, "--pages", self.routes, "--jobs", self.args.jobs, "--out", out]
        if marked:
            argv += ["--inventory", self.inv]
        if candidates is not None:
            argv += ["--candidates", candidates, "--no-checklist"]
        elif name == "record":
            argv += ["--no-checklist"]
        self.node(step, "explore.js", *argv)
        if not (out / "report.json").exists():
            raise Stop(f"explore.js wrote no report for \"{name}\"; see {self.out / 'logs' / (step + '.log')}")
        return out

    def marked_files(self) -> list[Path]:
        return [p for p in (self.root / "src").rglob("*.vue") if "node_modules" not in p.parts and b'data-u="' in p.read_bytes()]

    def click_names(self) -> list[str]:
        return [n for n in CLICKS if (self.runs / n / "report.json").exists()]

    def reports(self, names) -> list[Path]:
        return [self.runs / n / "report.json" for n in names if (self.runs / n / "report.json").exists()]

    def coverage(self, names, out: Path) -> dict:
        self.node("summary", "targets.js", "--root", self.root, "--inventory", self.inv, "--pages", self.pages_json,
                  "--reports", ",".join(str(r) for r in self.reports(names)), "--out", out)
        return read_json(out)

    def llm(self, step: str, prompt: Path, done, what: str) -> None:
        """Hand a prompt to an LLM agent. Without --llm-cmd the pipeline stops and waits for the result."""
        if done():
            return
        if not self.args.llm_cmd:
            raise Stop(
                f"step \"{step}\" needs an LLM agent.\n"
                f"  Give this prompt to an agent that can read and write files:\n    {prompt}\n"
                f"  It must produce: {what}\n"
                f"  Then run the same `main.py run` command again; it continues from here.\n"
                f"  (Or pass --llm-cmd '<command that reads the prompt on stdin>' to run it automatically.)", WAITING)
        say(f"    running: {self.args.llm_cmd}")
        log = self.out / "logs" / f"{step}.llm.log"
        with prompt.open(encoding="utf-8") as stdin, log.open("a", encoding="utf-8") as fh:
            p = subprocess.run(self.args.llm_cmd, shell=True, stdin=stdin, stdout=fh, stderr=subprocess.STDOUT, cwd=str(self.out), env=self.env)
        if p.returncode != 0 or not done():
            raise Stop(f"the LLM command finished (exit {p.returncode}) but did not produce {what}; see {log}")

    # ---- preflight -----------------------------------------------------------------------------

    def preflight(self) -> None:
        if subprocess.run(["node", "--version"], capture_output=True).returncode != 0:
            raise Stop("node is not installed or not on PATH")
        check = ";".join(f"require.resolve('{m}')" for m in NODE_MODULES)
        p = subprocess.run(["node", "-e", check], env=self.env, cwd=str(TOOLS), capture_output=True, text=True)
        if p.returncode != 0:
            raise Stop("the tools cannot find their node modules (" + ", ".join(NODE_MODULES) + ").\n"
                       "  Install them in any folder and pass --node-modules <that folder>/node_modules; see PIPELINE.md.")
        url = self.cfg["base"].split("#")[0]
        try:
            urllib.request.urlopen(url, timeout=8).close()
        except Exception as err:  # noqa: BLE001
            code = getattr(err, "code", None)
            if code is None:
                raise Stop(f"the frontend does not answer at {url} ({err}). Start its dev server first.") from err

    # ---- steps ---------------------------------------------------------------------------------

    def step_record(self) -> str:
        if self.marked_files() and not self.inv.exists():
            raise Stop("the source already carries data-u marks from an earlier run, but this output folder has no inventory.\n"
                       f"  Run: python3 main.py restore --config {self.cfg_path}   and start again.")
        self.explore("record", "record", None, marked=False)
        pages = read_json(self.rec / "report.json")
        n = sum(len(p.get("seeds") or []) for p in pages)
        unstable = [p["route"] for p in pages if not p.get("stable")]
        moved = [p["route"] for p in pages if p["route"] not in (p.get("finalUrl") or p["route"])]
        if moved:
            raise Stop("these pages were redirected elsewhere when opened (usually: the login did not work or did not persist): "
                       + ", ".join(moved) + f"\n  Look at {self.rec}/<page>/baseline.png and fix \"login\" in the config.")
        if n == 0:
            raise Stop("no API response was recorded on any page. Check \"login\", \"apiPrefix\" and \"jsonIsApi\" in the config.")
        return f"{len(pages)} pages, {n} responses recorded" + (f"; not stable between two loads: {', '.join(unstable)}" if unstable else "")

    def step_inventory(self) -> str:
        if self.marked_files():
            if not self.inv.exists():
                raise Stop(f"the source is already marked. Run: python3 main.py restore --config {self.cfg_path}")
            say("    source is already marked; keeping the existing inventory")
        else:
            self.node("inventory", "content-inventory.js", "--root", self.root, "--apply", "--out", self.inv)
        self.node("inventory", "points.js", "--root", self.root, "--pages", self.pages_json, "--out", self.points)
        units = read_json(self.inv)["units"]
        say("    The source files now carry data-u marks. The dev server must serve the marked files:")
        say("    most dev servers reload by themselves; restart it if the next steps report no blocks.")
        time.sleep(float(self.args.reload_wait))
        return f"{len(units)} content blocks in the project, {len(self.marked_files())} files marked"

    def step_links(self) -> str:
        self.node("links", "component-graph.js", "--root", self.root, "--pages", self.pages_json, "--run", self.rec, "--inventory", self.inv, "--out", self.graph)
        self.node("links", "flow-links.js", "--root", self.root, "--graph", self.graph, "--run", self.rec, "--out", self.flow)
        self.node("links", "click-probe.js", "--config", self.explore_cfg, "--root", self.root, "--graph", self.graph, "--run", self.rec,
                  "--flow", self.flow, "--inventory", self.inv, "--out", self.probe, *(["--verify-all"] if self.args.verify_links else []))
        s = read_json(self.flow)["summary"]
        t = (read_json(self.probe).get("summary") or {})
        tr, nm = t.get("traced", {}), t.get("nameOnly", {})
        return (f"{s.get('flowVerified', 0)} links traced (trusted" + (f"; checked on the page: {tr.get('seen', 0)} seen, {tr.get('notSeen', 0)} not seen" if self.args.verify_links else "")
                + f"), {s.get('nameLinked', 0)} by name ({nm.get('confirmed', 0)} seen on the page)")

    def step_checklist(self) -> str:
        self.node("checklist", "data-shapes.js", "--run", self.rec, "--out", self.cand_fields, "--max", self.args.max_fields, "--probe", self.probe)
        nf = sum(len(v) for v in read_json(self.cand_fields).values())
        return f"{nf} field changes (the 4 endpoint situations and the click paths of the block graph are added while rendering)"

    def step_render_checklist(self) -> str:
        self.explore("render-checklist", "endpoints", None)
        base = read_json(self.runs / "endpoints" / "report.json")
        if not any(p.get("baselineUnits") for p in base):
            raise Stop("no marked content block is visible on any page. The dev server is probably still serving the unmarked files:\n"
                       "  restart it, then run the same command again.")
        self.explore("render-checklist", "fields", self.cand_fields)
        # clicks: level by level along the block graph. Each level clicks the buttons inside the blocks that the
        # previous level brought on screen; the result of each level confirms or leaves open the predicted edges.
        for name in CLICKS:
            shutil.rmtree(self.runs / name, ignore_errors=True)
        for f in self.cand_clicks.parent.glob("clicks*.json"):
            f.unlink()
        self.blocks.unlink(missing_ok=True)
        last = None
        for level, name in enumerate(CLICKS[: int(self.args.click_depth)], start=1):
            cand = self.cand_clicks if level == 1 else self.cand_clicks.with_name(f"clicks{level}.json")
            argv = ["--root", self.root, "--pages", self.pages_json, "--inventory", self.inv, "--baseline", self.runs / "endpoints" / "report.json",
                    "--state", self.blocks, "--out", cand, "--max", self.args.max_clicks, "--depth", self.args.click_depth, "--flow", self.flow, "--run", self.rec,
                    "--data", f"{self.runs / 'endpoints' / 'report.json'},{self.runs / 'fields' / 'report.json'}", "--data-candidates", self.cand_fields]
            self.node("render-checklist", "block-graph.js", *argv, *(["--report", last] if last else []))
            if not any(read_json(cand).values()):
                cand.unlink()
                break
            last = self.explore("render-checklist", name, cand) / "report.json"
        else:
            self.node("render-checklist", "block-graph.js", "--root", self.root, "--pages", self.pages_json, "--inventory", self.inv,
                      "--baseline", self.runs / "endpoints" / "report.json", "--state", self.blocks, "--out", self.out / "logs" / "clicks.rest.json",
                      "--max", self.args.max_clicks, "--depth", self.args.click_depth, "--report", last)
        g = read_json(self.blocks)["summary"]
        return (self.count_states(["endpoints", "fields", *self.click_names()]) + f"; block graph: {g['clicked']} click paths ran (longest {g['longestPath']} clicks), "
                f"{g['blocksReached']} blocks reached, predicted edges {g['predicted']}: {g['confirmedPredicted']} confirmed, {g['unconfirmed']} unconfirmed, {g['notTested']} not tested; "
                f"{g['confirmedNotPredicted']} edges found only by running")

    def step_propose(self) -> str:
        self.node("propose", "targets.js", "--root", self.root, "--inventory", self.inv, "--pages", self.pages_json,
                  "--reports", ",".join(str(r) for r in self.reports(["endpoints", "fields", *CLICKS])), "--out", self.targets, "--blocks", self.blocks)
        t = read_json(self.targets)
        n = sum(len(p["targets"]) for p in t.values())
        placeholder = self.cand_llm.with_suffix(".placeholder")  # marks an empty file written by this script, not by an LLM
        if placeholder.exists():
            placeholder.unlink()
            self.cand_llm.unlink(missing_ok=True)
        if n == 0 or self.args.skip_llm:
            write_json(self.cand_llm, {r: [] for r in self.pages})
            placeholder.write_text("", encoding="utf-8")
            return "every content block has already been shown; nothing to ask the LLM" if n == 0 else f"{n} blocks still hidden; LLM step skipped (--skip-llm)"
        if self.cand_llm.exists():
            say(f"    using the proposals already in {self.cand_llm} (delete the file to ask again)")
        self.prompt4.write_text(self.propose_prompt(), encoding="utf-8")

        def done() -> bool:
            try:
                return isinstance(read_json(self.cand_llm), dict)
            except Exception:  # noqa: BLE001
                return False

        self.llm("propose", self.prompt4, done, str(self.cand_llm))
        c = read_json(self.cand_llm)
        return f"{n} blocks still hidden -> {sum(len(v) for v in c.values())} proposals"

    def step_render_proposals(self) -> str:
        c = read_json(self.cand_llm)
        if not any(c.values()):
            return "no proposals to render"
        self.explore("render-proposals", "llm", self.cand_llm)
        cands = [x for p in read_json(self.runs / "llm" / "report.json") for x in p["candidates"]]
        reached = sum(1 for x in cands if x.get("targetReached"))
        return f"{len(cands)} proposals run, {reached} reached their target; " + self.count_states(["llm"])

    def step_checks(self) -> str:
        self.checks.mkdir(parents=True, exist_ok=True)
        for name in ("endpoints", "fields", *CLICKS, "llm"):
            if (self.runs / name).is_dir():
                self.node("checks", "relations.js", "--run", self.runs / name, "--out", self.runs / name / "relations.json")
        self.node("checks", "relations.js", "--run", self.runs, "--out", self.checks / "relations.json")
        problems = []
        for name in ("endpoints", "fields", *CLICKS, "llm"):
            for rep in sorted((self.runs / name).glob("*/report.json")) if (self.runs / name).is_dir() else []:
                page = read_json(rep)
                for s in page["states"]:
                    for pr in s.get("problems") or []:
                        problems.append({"route": page["route"], "run": name, "state": s["id"], "cause": (s.get("from") or [""])[0],
                                         "check": pr["check"], "level": pr["level"], "detail": pr["detail"],
                                         "screenshot": str(rep.parent / f"{s['id']}.png"), "frozenPage": str(rep.parent / f"{s['id']}.html")})
        write_json(self.checks / "page-problems.json", problems)
        # the injected request failure restated by the request library is kept in the file but not counted as a finding
        counted = [p for p in problems if p["check"] != "request-error-uncaught"]
        distinct = {(p["route"], p["check"], p["detail"][:70]) for p in counted}
        rel = read_json(self.checks / "relations.json")
        return f"page checks: {len(distinct)} distinct findings in {len(counted)} states ({len(problems) - len(counted)} uncaught request errors set apart); relation checks: {sum(len(p['findings']) for p in rel['pages'])} findings"

    def step_review(self) -> str:
        if self.args.skip_llm:
            return "LLM step skipped (--skip-llm)"
        names = [n for n in ("endpoints", "fields", *CLICKS, "llm") if (self.runs / n / "report.json").exists()]
        select = self.review / "select.txt"
        packets = self.review / "preview" / "run" / "transition-packets"
        if not packets.is_dir():
            self.review.mkdir(parents=True, exist_ok=True)
            chosen = self.choose_states(names, int(self.args.review_limit))
            select.write_text("\n".join(chosen) + "\n", encoding="utf-8")
            cands = [str(c) for c in (self.cand_fields, *sorted(self.cand_clicks.parent.glob("clicks*.json")), self.cand_llm) if c.exists()]
            self.node("review", "states-to-review.js", "--runs", ",".join(str(self.runs / n) for n in names), "--out", self.review,
                      "--candidates", ",".join(cands), "--inventory", self.inv, "--select", select)
        (self.review / "prompt.md").write_text(self.review_prompt(), encoding="utf-8")
        ledger = self.review / "preview" / "run" / "transition-review-ledger.json"

        def pending() -> list[str]:
            return sorted(e["transitionId"] for e in read_json(ledger).get("entries", []) if e.get("status") == "pending")

        self.llm("review", self.review / "prompt.md", lambda: not pending(), f"a submitted result for every packet ({len(pending())} pending)")
        findings = self.review / "preview" / "run" / "ai-findings.json"
        n = len(read_json(findings).get("findings", [])) if findings.exists() else 0
        return f"{len(list(packets.glob('TR-*.json')))} packets reviewed, {n} findings"

    def step_summary(self) -> str:
        sdir = self.out / "summary"
        sdir.mkdir(exist_ok=True)
        stages = [("normal page + endpoint checklist", ["endpoints"]), ("+ field checklist", ["endpoints", "fields"]),
                  ("+ click paths (block graph)", ["endpoints", "fields", *self.click_names()]), ("+ LLM proposals", ["endpoints", "fields", *self.click_names(), "llm"])]
        rows = []
        last = None
        for i, (label, names) in enumerate(stages):
            if not all((self.runs / n / "report.json").exists() for n in names):
                continue
            last = self.coverage(names, sdir / f"coverage.{i}.json")
            rows.append({"stage": label, "shown": sum(len(p["seen"]) for p in last.values()), "total": sum(p["total"] for p in last.values())})
        states = {n: self.state_count(n) for n in ("endpoints", "fields", *CLICKS, "llm") if (self.runs / n).is_dir()}
        problems = read_json(self.checks / "page-problems.json") if (self.checks / "page-problems.json").exists() else []
        rel = read_json(self.checks / "relations.json") if (self.checks / "relations.json").exists() else {"pages": [], "count": {}}
        findings = self.review / "preview" / "run" / "ai-findings.json"
        summary = {
            "project": self.cfg.get("name") or self.root.name, "pages": list(self.pages),
            "contentBlocks": rows, "statesPerRun": states, "statesTotal": sum(states.values()),
            "stillHidden": {r: [t["target"] for t in p["targets"]] for r, p in (last or {}).items()},
            "pageCheckFindings": len({(p["route"], p["check"], p["detail"][:70]) for p in problems if p["check"] != "request-error-uncaught"}),
            "uncaughtRequestErrors": len({(p["route"], p["detail"][:70]) for p in problems if p["check"] == "request-error-uncaught"}),
            "relationCheckFindings": rel.get("count", {}),
            "reviewFindings": len(read_json(findings).get("findings", [])) if findings.exists() else None,
        }
        write_json(self.out / "summary.json", summary)
        lines = [f"# Summary: {summary['project']}", "", f"Pages: {', '.join(self.pages)}", "", "## Content blocks shown", "", "| After | Shown | Of |", "|---|---|---|"]
        lines += [f"| {r['stage']} | {r['shown']} | {r['total']} |" for r in rows]
        lines += ["", "## States (distinct pages, the normal page not counted)", "", "| Run | States |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in states.items()] + [f"| total | {summary['statesTotal']} |"]
        lines += ["", "## Findings", "", f"- Page checks: {summary['pageCheckFindings']} distinct (6-checks/page-problems.json); set apart: {summary['uncaughtRequestErrors']} uncaught request errors that only restate the injected failure",
                  f"- Relation checks: {json.dumps(summary['relationCheckFindings'], ensure_ascii=False)} (6-checks/relations.json)",
                  f"- Rule walkthrough: {summary['reviewFindings'] if summary['reviewFindings'] is not None else 'not run'} (7-review/preview/run/ai-findings.json)"]
        hidden = [f"- {r}: {', '.join(v)}" for r, v in summary["stillHidden"].items() if v]
        lines += ["", "## Content blocks never shown", ""] + (hidden or ["- none"])
        apart = [(r, p.get("registryOnly") or {}) for r, p in (last or {}).items()]
        if any(a.get("blocks") for _, a in apart):
            lines += ["", "## Counted apart", "", "Blocks of components that the files of the page only name in a registry (for example a map from field type to component) and that were never seen on the page. The code does not say that the page creates these components, so they are not in the totals above."]
            lines += [f"- {r}: {a['blocks']} blocks in {len(a['files'])} components" for r, a in apart if a.get("blocks")]
        if self.skipped.exists():
            lines += ["", "Reasons given by the LLM for blocks it did not try are in 4-propose/skipped.json. They are claims, not verified."]
        (self.out / "SUMMARY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        say("")
        say("\n".join(lines))
        return f"written to {self.out / 'SUMMARY.md'}"

    # ---- small computations --------------------------------------------------------------------

    def state_count(self, name: str) -> int:
        return sum(1 for rep in (self.runs / name).glob("*/report.json") for s in read_json(rep)["states"] if s["id"] != "baseline")

    def count_states(self, names) -> str:
        return ", ".join(f"{n}: {self.state_count(n)} states" for n in names)

    def choose_states(self, names, limit: int) -> list[str]:
        """States for the walkthrough: take turns over runs and pages so that every kind of cause is present.

        A request that every page sends (who is logged in, the menu) gives the same state on every page. Such a
        cause is taken once: a state whose cause was already chosen on another page waits until no other is left.
        """
        queues = []
        for n in names:
            for rep in sorted((self.runs / n).glob("*/report.json")):
                items = [(f"{n}/{rep.parent.name}/{s['id']}", " + ".join(sorted(s.get("from") or [])))
                         for s in read_json(rep)["states"] if s["id"] != "baseline"]
                if items:
                    queues.append(items)
        chosen, used, late = [], set(), []
        while queues and (limit <= 0 or len(chosen) < limit):
            for q in list(queues):
                if limit > 0 and len(chosen) >= limit:
                    break
                while q and q[0][1] and q[0][1] in used:
                    late.append(q.pop(0)[0])
                if q:
                    name, cause = q.pop(0)
                    chosen.append(name)
                    used.add(cause)
                if not q:
                    queues.remove(q)
        room = len(late) if limit <= 0 else max(0, limit - len(chosen))
        return chosen + late[:room]

    # ---- prompts -------------------------------------------------------------------------------

    def propose_prompt(self) -> str:
        lines = []
        for rep in sorted((self.runs / "endpoints").glob("*/report.json")):
            lines.append(f"- {read_json(rep)['route']}: {rep.parent / 'seeds.json'}")
        seeds = "\n".join(lines)
        return f"""Task: a Vue frontend has been scanned for every piece of UI content its source code can show (conditional blocks, dialogs/drawers/popovers, tab panes, hard-coded toast messages). Each piece is a "unit". The pages were then rendered in the normal case and under a generic checklist (request pending / HTTP 500 / HTTP 403 / empty list; each field null / very long / very large / list of 60 rows; each labelled button of the page clicked once on its own, without changing data). Some units have never appeared on screen. For each such unit ("target"), propose how to make it appear: an API response variation and/or a sequence of user interactions. Your proposals ("candidates") will be rendered automatically afterwards and checked against the screen; you do not render anything.

Pages (route -> source file): {self.pages_json}

Targets file (your ONLY view of the source code): {self.targets}
Per page it has: total, seen (unit ids already shown), targets, alreadyTried. Each target has: target (unit id), kind, file, line, condition, fixedText, perRow (true = depends on one row's data), inside (enclosing units, outermost last, with shownBefore: if an enclosing unit was never shown you must first make it appear, e.g. open the dialog, then satisfy the inner condition), hints (optional; facts from the block graph that was already run on the page: "container" = a click sequence that is CONFIRMED to bring the enclosing block on screen, "trigger" = a button whose handler leads to this target according to the code, with the click sequence that reaches that button and what happened when it was clicked. When a hint has "actions", start your candidate's actions with exactly those actions and add only what is still missing, e.g. fill the form fields, select a row, change the response of the request the handler sends), code (template lines around it; the attribute data-u="uN" marks units), script (related script snippets), origin (where the variables of the condition come from: their declaration, the places that assign them, the functions called there, followed into other files such as composables, stores and API wrappers, and for a component prop the place in the parent that passes it; each piece says why it is included. Use it to find which request and which response field the condition finally depends on).

Recorded normal API responses per page, read these first:
{seeds}

Output format (read it, follow it exactly): {SKILL / 'references' / 'candidate-format.md'}
Additionally every candidate MUST have a field "target": "<unit id>" naming the unit it is meant to show (if one candidate is expected to show several targets, use "target": "u1 u2"). Set "source": "llm".

Rules:
- Work target by target, using only that target's packet plus the recorded responses. You MUST NOT open, list or search any file of the project repository, and must not read any file other than those named in this prompt.
- At most 2 candidates per target (a second one only when you are unsure which of two mechanisms applies). If a target cannot be shown by any response change or interaction (dead code, needs another route, needs a role the session does not have), do not invent a candidate; record it in the skipped file with a one-line reason.
- A request that is not in the recorded responses (sent only after a click: save, delete, open a detail) is no reason to skip: answer it yourself with "respond" (see the output format), copying the response envelope from a recorded response. A network failure is "abort", a file input is filled with the "upload" action.
- Selectors for clicks must be robust: prefer text-based selectors scoped to a visible container (e.g. ".el-table__body tr:nth-child(1) button:has-text('Edit')"), because pages may contain invisible duplicates.
- Do not run the app, a browser, npm, node, or any build/test command. Do not modify any file except your two output files.
- Write the candidates as valid JSON (object: route -> list of candidates; every route listed above must be a key, with an empty list when you have no candidate) to: {self.cand_llm}
- Write the targets you skipped as valid JSON (object: route -> list of {{"target": "<unit id>", "reason": "<one line>"}}) to: {self.skipped}
- Final reply: per page, number of targets, number of candidates, number skipped. Nothing else.
"""

    def review_prompt(self) -> str:
        r = self.review
        return f"""Task: UX rule walkthrough of rendered page states. Each "packet" names two screenshots of the same page: the normal page and one constructed state. Judge the state against the UX rules and submit one result per packet. You only read files and submit results; you do not run the app or a browser.

Review root: {r}
Rules (read first, all of it): {SKILL / 'references' / 'ux-rules.md'}
Rule list as data: {r / 'preview' / 'run' / 'ux-rules.json'}

For every pending packet:
1. List what is pending:   python3 {SKILL / 'scripts' / 'review_queue.py'} list --root {r}
2. Read the packet:        python3 {SKILL / 'scripts' / 'review_queue.py'} show <TR-id> --root {r}
3. Open every image in `imagesToInspect` (paths are relative to {r / 'preview'}) and look at the pixels. `frozenPages` are the same states as self-contained HTML; read them when the text or structure matters.
4. Follow `instructions` in the packet. When the packet has `cause`, it states exactly what was done to produce the state (which response was changed, which clicks were performed); judge whether the page's reaction fits that cause.
5. Write the result as JSON to {r / 'preview' / 'run' / 'results-draft'}/<TR-id>.json with these fields:
   "transitionId", "verdict" (pass | finding | insufficient-evidence | needs-runtime-check),
   "imagesInspected" (exactly the packet's imagesToInspect),
   "ruleResults": one entry per rule in the packet's reviewRules: {{"ruleId", "status" (pass | finding | not-applicable | insufficient-evidence | needs-runtime-check), "observation", "reason" (required when not-applicable), "evidence": [...]}},
   "findings": [{{"ruleId", "severity" (blocker | critical | major | minor | trivial), "confidence" (proven | candidate), "title", "impact", "recommendation", "evidence": ["pages/<file>.png", ...]}}]
   A finding with confidence "proven" must cite one of the inspected screenshots.
6. Submit it:              python3 {SKILL / 'scripts' / 'review_queue.py'} submit <result file> --root {r}
   A rejected result prints REJECT lines; fix the file and submit again.

Rules of conduct:
- Report only problems of the product. A value that the cause itself set (for example a very long text) is test input; how the page copes with it is what counts.
- The pages run on replayed recordings: a write does not change what later requests return. Do not report that.
- Do not modify any file outside {r / 'preview' / 'run' / 'results-draft'} except through the submit command.
- Stop when the list command prints nothing. Final reply: number of packets submitted and number of findings. Nothing else.
"""

    # ---- driver --------------------------------------------------------------------------------

    def run(self) -> int:
        first = NAMES.index(self.args.from_step) if self.args.from_step else 0
        last = NAMES.index(self.args.to_step) if self.args.to_step else len(NAMES) - 1
        self.preflight()
        for i, (name, num, text) in enumerate(STEPS):
            if i < first or i > last:
                continue
            label = f"[step {num}] {name}" if num != "-" else f"[{name}]"
            if name in self.state["done"] and not self.args.force and not (self.args.from_step and i >= first):
                say(f"{label}: done earlier ({self.state['done'][name]['result']})")
                continue
            say(f"{label}: {text}")
            for stale in NAMES[i:]:
                self.state["done"].pop(stale, None)  # this step runs again: its old result and all later ones no longer hold
            write_json(self.state_path, self.state)
            started = time.time()
            try:
                result = getattr(self, "step_" + name.replace("-", "_"))()
            except Stop as stop:
                say(f"  STOPPED: {stop}")
                return stop.code
            self.state["done"][name] = {"result": result, "seconds": round(time.time() - started), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            write_json(self.state_path, self.state)
            say(f"  -> {result}")
        return 0


def cmd_status(args) -> int:
    path = Path(args.out).resolve() / "state.json"
    done = read_json(path)["done"] if path.exists() else {}
    for name, num, text in STEPS:
        d = done.get(name)
        say(f"{'done   ' if d else 'pending'}  step {num:<2} {name:<17} {d['result'] if d else text}")
    return 0


def cmd_restore(args) -> int:
    cfg_path = Path(args.config).resolve()
    root = (cfg_path.parent / read_json(cfg_path)["root"]).resolve()
    n = 0
    for p in (root / "src").rglob("*.vue"):
        if "node_modules" in p.parts:
            continue
        data = p.read_bytes()  # bytes, so that line endings and encoding stay exactly as they were
        if b'data-u="' in data or b'data-uxb="' in data:  # block marks and button marks
            p.write_bytes(MARK_BYTES.sub(b"", data))
            n += 1
    say(f"removed the marks (data-u, data-uxb) from {n} file(s) under {root / 'src'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="State construction and verification pipeline (see PIPELINE.md).")
    sub = ap.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run the pipeline, or continue it")
    run.add_argument("--config", required=True, help="project config (JSON)")
    run.add_argument("--out", required=True, help="output folder")
    run.add_argument("--from", dest="from_step", choices=NAMES, help="run again starting at this step")
    run.add_argument("--to", dest="to_step", choices=NAMES, help="stop after this step")
    run.add_argument("--force", action="store_true", help="run every selected step again, also finished ones")
    run.add_argument("--llm-cmd", help="shell command that receives a prompt on stdin and acts on it (an agent that can read and write files)")
    run.add_argument("--skip-llm", action="store_true", help="skip steps 4 and 7 (program steps only)")
    run.add_argument("--review-limit", default="12", help="number of states for the rule walkthrough; 0 = all (default 12)")
    run.add_argument("--node-modules", help="folder with playwright-core, @vue/compiler-sfc, @babel/parser")
    run.add_argument("--jobs", default="4", help="pages rendered in parallel (default 4)")
    run.add_argument("--max-fields", default="40", help="field changes per endpoint at most (default 40)")
    run.add_argument("--max-clicks", default="25", help="click paths per page and level at most (default 25)")
    run.add_argument("--click-depth", default="4", help="longest click path of the block graph (default 4)")
    run.add_argument("--verify-links", action="store_true", help="also check on the page the links that the static analysis is certain of (slower; default: trust them)")
    run.add_argument("--reload-wait", default="8", help="seconds to wait after marking the source, for the dev server to reload (default 8)")
    st = sub.add_parser("status", help="show which steps are done")
    st.add_argument("--out", required=True)
    rs = sub.add_parser("restore", help="remove the data-u marks from the project source")
    rs.add_argument("--config", required=True)
    args = ap.parse_args()
    try:
        if args.command == "status":
            return cmd_status(args)
        if args.command == "restore":
            return cmd_restore(args)
        return Pipeline(args).run()
    except Stop as stop:
        say(f"ERROR: {stop}")
        return stop.code


if __name__ == "__main__":
    sys.exit(main())

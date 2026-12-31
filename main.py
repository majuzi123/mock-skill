#!/usr/bin/env python3
"""One entry point for the state-construction and verification pipeline.

    python3 main.py run     --config project.json --out <dir> [options]
    python3 main.py status  --out <dir>
    python3 main.py restore --config project.json

The pipeline explores one page at a time, including functional scenarios. Each step calls the tools in
tools/ in a fixed order and writes its results under <dir>. A finished step is skipped on the next
`run`, so the pipeline can be stopped and continued. See PIPELINE.md for the full description.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts.project_temp import configure_temp

SKILL = Path(__file__).resolve().parent
TOOLS = SKILL / "tools"
NODE_MODULES = ["playwright-core", "@vue/compiler-sfc", "@babel/parser", "@babel/traverse"]
MARK_BYTES = re.compile(rb' data-(?:u|uxb)="[^"]*"')
WAITING = 3  # exit code: the pipeline stopped because it waits for an LLM result

# Resolve the profile after parsing so explicit --no-* overrides always win.
RISK_DEFAULTS = (
    "risk_stop", "risk_order", "light_explore", "request_activity", "commit_evidence",
    "stop_repeated_errors", "reuse_baseline", "overlap_graph", "recheck_baseline",
    "reuse_assets", "share_timeouts", "bounded_screening", "reuse_probe_login",
    "retry_confirm_row", "action_followups", "overlap_screening", "depth_step_evidence",
    "parallel_watch", "probe_guard_release",
)

# Compare effective values (including explicit opt-outs) at the earliest affected step.
# Downstream steps are invalidated by run_steps. Deep-only changes preserve broad review.
STEP_OPTIONS = {
    "record": ("legacy", "jobs", "profile_render", "reuse_baseline", "parallel_watch", "recheck_baseline"),
    "inventory": ("reload_wait",),
    "links": ("max_probe_clicks", "verify_links", "reuse_probe_login"),
    "checklist": ("max_fields",),
    "render-checklist": ("max_clicks", "click_depth", "overlap_graph", "risk_order", "risk_stop",
                         "commit_evidence", "light_explore", "request_activity", "stop_repeated_errors",
                         "share_timeouts", "reuse_assets", "bounded_screening", "retry_confirm_row",
                         "action_followups", "overlap_screening"),
    "render-proposals": ("propose_supplement_budget",),
    "depth": ("depth_mode", "probe_guard_release", "depth_step_evidence", "no_prefix_reuse", "ground_missing",
              "ground_batch_size", "replay", "depth_limit", "depth_seconds"),
}


STEPS = [
    ("record", "0", "open every page once and record the API responses"),
    ("inventory", "1", "list content blocks and buttons in the source, mark the blocks"),
    ("links", "2", "link response fields to the places in the templates, confirm by clicking"),
    ("checklist", "3", "build the fixed checklist (per endpoint, per field, per button)"),
    ("render-checklist", "5", "run the checklist on the real pages, freeze every state"),
    ("propose", "4", "LLM: propose how to show the blocks that are still hidden"),
    ("render-proposals", "5", "run the LLM proposals on the real pages, freeze every state"),
    ("checks", "6", "program checks: page checks and relation checks"),
    ("depth", "6b", "执行单页多步对照，记录请求时序与逐步证据"),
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
        static = getattr(args, "command", None) == "functions" and args.stage != "run"
        self.cfg_path = Path(args.config).resolve() if args.config else None
        if self.cfg_path:
            self.cfg = read_json(self.cfg_path)
            base_dir = self.cfg_path.parent
        else:
            from scripts.function_pipeline import discover_pages
            if not static:
                raise Stop("browser execution needs --config with real routes and a base URL")
            base_dir = Path(args.root).resolve()
            self.cfg = {"root": ".", "pages": discover_pages(base_dir)}
        for key in (("root", "pages") if static else ("root", "base", "pages")):
            if key not in self.cfg:
                raise Stop(f"config is missing \"{key}\" ({self.cfg_path})")
        if not isinstance(self.cfg["pages"], dict) or not self.cfg["pages"]:
            raise Stop('config "pages" must be an object: {"/route": "src/views/page.vue", ...}')
        self.root = (base_dir / self.cfg["root"]).resolve()
        if not (self.root / "src").is_dir():
            raise Stop(f"project root has no src/ folder: {self.root}")
        for route, file in self.cfg["pages"].items():
            if not (self.root / file).is_file():
                raise Stop(f"page file of {route} not found: {self.root / file}")
        chosen_page = getattr(args, "page", None)
        if chosen_page:
            if chosen_page not in self.cfg["pages"]:
                raise Stop(f"page is not in configuration: {chosen_page}")
            self.cfg["pages"] = {chosen_page:self.cfg["pages"][chosen_page]}
        self.pages = self.cfg["pages"]
        if (getattr(args, "depth_mode", None) == "transitions" and (args.depth_all or args.depth_limit)
                and len(self.pages) != 1):
            raise Stop("状态图对照需要单页记录。用 --page 选择一页，或启用 --risk-driven 自动逐页执行。")
        self.pages_json = json.dumps(self.pages, ensure_ascii=False)
        self.routes = ",".join(self.pages)
        self.out = Path(args.out).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        (self.out / "logs").mkdir(exist_ok=True)
        self.state_path = self.out / "state.json"
        self.state = read_json(self.state_path) if self.state_path.exists() else {"done": {}}
        self.state.setdefault("run", {}).setdefault("startedAt", time.time())
        self.state.setdefault("usage", {}).setdefault("modelCalls", 0)
        self._usage_lock = threading.Lock()
        self.temp_dir = configure_temp()
        self.env = dict(os.environ)
        modules = args.node_modules or self.cfg.get("nodeModules")
        if modules:
            modules = str((base_dir / modules).resolve()) if not os.path.isabs(modules) else modules
            self.env["NODE_PATH"] = modules + (os.pathsep + self.env["NODE_PATH"] if self.env.get("NODE_PATH") else "")
        elif (SKILL / "node_modules").is_dir() and not self.env.get("NODE_PATH"):
            self.env["NODE_PATH"] = str(SKILL / "node_modules")
        # the tools read a config without "root" and with the pages as a list
        self.explore_cfg = self.out / "config.explore.json"
        if not static:
            if (getattr(args, "command", None) == "run" and self.state_path.is_file() and self.explore_cfg.is_file()
                    and read_json(self.explore_cfg).get("pages") != list(self.pages)):
                raise Stop("Page selection changed. Use a separate output directory for each page selection.")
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
        self.prompt_supp = o / "4-propose" / "supplement-prompt.md"
        self.cand_supp = o / "4-propose" / "supplement-candidates.json"
        self.skipped_supp = o / "4-propose" / "supplement-skipped.json"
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

    def render_cache(self):
        # Separate runs (including resumes) and invalidate on local source changes.
        version = hashlib.sha256()
        for file in sorted((self.root / "src").rglob("*")):
            if "node_modules" not in file.parts and file.is_file():
                stat = file.stat()
                version.update(f"{file}:{stat.st_size}:{stat.st_mtime_ns}\n".encode())
        return self.cache_root / version.hexdigest()

    def render_flags(self, marked: bool) -> list:
        argv = ["--profile-render"] if getattr(self.args, "profile_render", False) else []
        if marked and getattr(self.args, "recheck_baseline", False):
            argv.append("--recheck-baseline")
        if marked and getattr(self.args, "risk_stop", False):
            argv.append("--risk-stop")
        if marked and getattr(self.args, "stop_repeated_errors", False) and not self.args.legacy:
            argv.append("--stop-repeated-errors")
        if marked and getattr(self.args, "light_explore", False):
            argv.append("--light-explore")
        if marked and (getattr(self.args, "request_activity", False) or getattr(self.args, "light_explore", False)):
            argv.append("--request-activity")
        if marked and getattr(self.args, "commit_evidence", False):
            argv.append("--commit-evidence")
        if marked and getattr(self.args, "risk_order", False):
            argv.append("--risk-order")
        if not self.args.legacy:
            argv.append("--fast")
            if marked:
                argv += ["--cache-dir", self.render_cache()]
                if getattr(self.args, "parallel_watch", False):
                    argv.append("--parallel-watch")
                if getattr(self.args, "bounded_screening", False):
                    argv.append("--bounded-screening")
                if getattr(self.args, "share_timeouts", False):
                    argv.append("--share-timeouts")
                if getattr(self.args, "reuse_assets", False):
                    argv.append("--reuse-assets")
        if marked:
            argv += ["--inventory", self.inv]
        return argv

    def explore(self, step: str, name: str, candidates: Path | None, marked: bool = True) -> Path:
        out = (self.rec if name == "record" else self.runs / name)
        argv = ["--config", self.explore_cfg, "--pages", self.routes, "--jobs", self.args.jobs, "--out", out]
        argv += self.render_flags(marked)
        if name == "fields" and getattr(self.args, "overlap_screening", False):
            argv.append("--overlap-screening")
        if name.startswith("clicks") and getattr(self.args, "action_followups", False):
            argv.append("--action-followups")
        if name.startswith("clicks") and getattr(self.args, "retry_confirm_row", False):
            argv.append("--block-writes")
        if candidates is not None:
            argv += ["--candidates", candidates, "--no-checklist"]
            baseline = self.runs / "endpoints" / "report.json"
            if marked and not self.args.legacy and baseline.is_file():
                argv += ["--baseline-report", baseline]
        elif name == "record":
            argv += ["--no-checklist"]
        self.node(step, "explore.js", *argv)
        if not (out / "report.json").exists():
            raise Stop(f"explore.js wrote no report for \"{name}\"; see {self.out / 'logs' / (step + '.log')}")
        return out

    def marked_files(self) -> list[Path]:
        return [p for p in (self.root / "src").rglob("*.vue") if "node_modules" not in p.parts and b'data-u="' in p.read_bytes()]

    def click_names(self, *, include_partial=False) -> list[str]:
        folders = [p for p in self.runs.glob("clicks*") if re.fullmatch(r"clicks(?:[1-9]\d*)?", p.name)
                   and p.is_dir() and (include_partial or (p / "report.json").exists())]
        return [p.name for p in sorted(folders, key=lambda p: int(p.name[6:] or 1))]

    def proposal_names(self) -> list[str]:
        return [name for name in ("llm", "llm-supplement")
                if (self.runs / name / "report.json").exists()]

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
        if self.run_llm(step, prompt) != 0 or not done():
            raise Stop(f"the LLM command finished but did not produce {what}; see {self.out / 'logs' / f'{step}.llm.log'}")

    def run_llm(self, step: str, prompt: Path, tag: str = "") -> int:
        say(f"    running: {self.args.llm_cmd}{' [' + tag + ']' if tag else ''}")
        log = self.out / "logs" / f"{step}{'.' + tag if tag else ''}.llm.log"
        self.record_model_call()
        with prompt.open(encoding="utf-8") as stdin, log.open("a", encoding="utf-8") as fh:
            return subprocess.run(self.args.llm_cmd, shell=True, stdin=stdin, stdout=fh, stderr=subprocess.STDOUT, cwd=str(self.out), env=self.env).returncode

    def record_model_call(self) -> None:
        """Account for every launched model command, including graph planning."""
        lock = getattr(self, "_usage_lock", None)
        if lock:
            lock.acquire()
        try:
            usage = self.state.setdefault("usage", {})
            usage["modelCalls"] = int(usage.get("modelCalls") or 0) + 1
            write_json(self.state_path, self.state)
        finally:
            if lock:
                lock.release()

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
        marked = bool(self.marked_files())
        verified = marked and (getattr(self.args, "risk_driven", False) or getattr(self.args, "reuse_baseline", False))
        self.ready_marks = None
        if verified:
            version = self.render_cache()
            self.node("record", "content-inventory.js", "--root", self.root, "--verify-marked", "--out", self.inv)
        if marked and not self.inv.exists():
            raise Stop("the source already carries data-u marks from an earlier run, but this output folder has no inventory.\n"
                       f"  Run: python3 main.py restore --config {self.cfg_path}   and start again.")
        # Before a first marking pass the browser still sees unmarked source.
        # Only an already verified tree can use the same recording as the checklist.
        stop = getattr(self.args, "to_step", None)
        reuse = verified and getattr(self.args, "reuse_baseline", False) and not self.args.legacy and (
            not stop or NAMES.index(stop) >= NAMES.index("render-checklist"))
        self.explore("record", "record", None, marked=reuse)
        pages = read_json(self.rec / "report.json")
        if verified:
            ids = {u["id"] for u in read_json(self.inv)["units"] if u.get("kind") != "message"}
            if ({p["route"] for p in pages} == set(self.pages) and
                    all(p.get("stable") and ids.intersection(p.get("baselineUnits", [])) for p in pages)):
                self.ready_marks = version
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
        delay = self.args.reload_wait
        if delay is None and getattr(self, "ready_marks", None) and self.render_cache() == self.ready_marks:
            say("    already observed verified marks on every selected page; no reload needed")
        else:
            time.sleep(float(delay) if delay is not None else 8)
        return f"{len(units)} content blocks in the project, {len(self.marked_files())} files marked"

    def step_links(self) -> str:
        self.node("links", "component-graph.js", "--root", self.root, "--pages", self.pages_json, "--run", self.rec, "--inventory", self.inv, "--out", self.graph)
        self.node("links", "flow-links.js", "--root", self.root, "--graph", self.graph, "--run", self.rec, "--out", self.flow)
        probe_flags = [] if self.args.legacy else ["--fast"]
        if self.args.verify_links:
            probe_flags = ["--verify-all"]
        if (getattr(self.args, "reuse_probe_login", False) and probe_flags == ["--fast"]
                and len(self.pages) == 1 and getattr(self, "ready_marks", None)
                and self.ready_marks == self.render_cache()):
            probe_flags += ["--cache-dir", self.ready_marks]
        self.node("links", "click-probe.js", "--config", self.explore_cfg, "--root", self.root, "--graph", self.graph, "--run", self.rec,
                  "--flow", self.flow, "--inventory", self.inv, "--out", self.probe, "--jobs", self.args.jobs,
                  "--max", getattr(self.args, "max_probe_clicks", 0), *probe_flags)
        s = read_json(self.flow)["summary"]
        t = (read_json(self.probe).get("summary") or {})
        tr, nm = t.get("traced", {}), t.get("nameOnly", {})
        return (f"{s.get('flowVerified', 0)} links traced (trusted" + (f"; checked on the page: {tr.get('seen', 0)} seen, {tr.get('notSeen', 0)} not seen" if self.args.verify_links else "")
                + f"), {s.get('nameLinked', 0)} by name ({nm.get('confirmed', 0)} seen on the page)")

    def step_checklist(self) -> str:
        self.node("checklist", "data-shapes.js", "--run", self.rec, "--out", self.cand_fields, "--max", self.args.max_fields, "--probe", self.probe,
                      *([] if self.args.legacy else ["--graph", self.graph, "--root", self.root]))
        nf = sum(len(v) for v in read_json(self.cand_fields).values())
        return f"{nf} field changes (the 4 endpoint situations and the click paths of the block graph are added while rendering)"

    def render_data(self) -> None:
        self.explore("render-checklist", "endpoints", None)
        base = read_json(self.runs / "endpoints" / "report.json")
        if not any(p.get("baselineUnits") for p in base):
            raise Stop("no marked content block is visible on any page. The dev server is probably still serving the unmarked files:\n"
                       "  restart it, then run the same command again.")
        self.explore("render-checklist", "fields", self.cand_fields)

    def step_render_checklist(self) -> str:
        prepared = []
        if getattr(self.args, "overlap_graph", False):
            version = self.render_cache()
            target = self.cache_root / "static-blocks.json"
            with ThreadPoolExecutor(max_workers=1) as worker:
                task = worker.submit(self.node, "static-blocks", "block-graph.js", "--root", self.root,
                                     "--pages", self.pages_json, "--inventory", self.inv, "--flow", self.flow,
                                     "--run", self.rec, "--prepare", target)
                self.render_data()
                task.result()
            if self.render_cache() == version:
                prepared = ["--prepared", target]
            else:
                say("    source changed during rendering; rebuilding the static graph")
        else:
            self.render_data()
        # clicks: level by level along the block graph. Each level clicks the buttons inside the blocks that the
        # previous level brought on screen; the result of each level confirms or leaves open the predicted edges.
        for name in self.click_names(include_partial=True):
            shutil.rmtree(self.runs / name, ignore_errors=True)
        for f in self.cand_clicks.parent.glob("clicks*.json"):
            f.unlink()
        self.blocks.unlink(missing_ok=True)
        last = None
        for level in range(1, int(self.args.click_depth) + 1):
            name = "clicks" if level == 1 else f"clicks{level}"
            cand = self.cand_clicks if level == 1 else self.cand_clicks.with_name(f"clicks{level}.json")
            argv = ["--root", self.root, "--pages", self.pages_json, "--inventory", self.inv, "--baseline", self.runs / "endpoints" / "report.json",
                    "--state", self.blocks, "--out", cand, "--max", self.args.max_clicks, "--depth", self.args.click_depth, "--flow", self.flow, "--run", self.rec,
                    "--data", f"{self.runs / 'endpoints' / 'report.json'},{self.runs / 'fields' / 'report.json'}", "--data-candidates", self.cand_fields]
            if getattr(self.args, "retry_confirm_row", False):
                argv.append("--retry-confirm-row")
            self.node("render-checklist", "block-graph.js", *argv, *(["--report", last] if last else prepared))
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
                  "--reports", ",".join(str(r) for r in self.reports(["endpoints", "fields", *self.click_names()])), "--out", self.targets, "--blocks", self.blocks)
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
        from scripts import proposal_audit
        primary = read_json(self.cand_llm) if self.cand_llm.exists() else {}
        report_path = self.runs / "llm" / "report.json"
        if any(primary.values()):
            if self.args.force or not report_path.exists():
                self.explore("render-proposals", "llm", self.cand_llm)
        elif not self.cand_supp.exists():
            return "no proposals to render"

        report_paths = [report_path] if report_path.exists() else []
        ledger = proposal_audit.audit_many(self.targets, [self.cand_llm], [self.skipped], report_paths)
        budget = int(getattr(self.args, "propose_supplement_budget", 0) or 0)
        remaining: dict[str, list[str]] = {}
        low_pages = set()
        targets_doc = read_json(self.targets) if self.targets.exists() else {}
        for route, rows in targets_doc.items():
            targets = [row["target"] for row in rows.get("targets", []) if row.get("target")]
            hits = {row["target"] for row in ledger["targets"] if row.get("route") == route and row.get("targetReached")}
            missed = [target for target in targets if target not in hits]
            if targets and (len(hits) / len(targets) < 0.7 or not primary.get(route)):
                low_pages.add(route)
                remaining[route] = missed

        allowed_targets: dict[str, set[str]] = {}
        if budget and low_pages:
            cursor = {route: 0 for route in remaining}
            while sum(len(values) for values in allowed_targets.values()) < budget:
                progressed = False
                for route in sorted(remaining):
                    index = cursor[route]
                    if index >= len(remaining[route]):
                        continue
                    allowed_targets.setdefault(route, set()).add(remaining[route][index])
                    cursor[route] += 1
                    progressed = True
                    if sum(len(values) for values in allowed_targets.values()) >= budget:
                        break
                if not progressed:
                    break

        supplement_meta = None
        if allowed_targets and not getattr(self.args, "skip_llm", False):
            if not self.cand_supp.exists():
                self.prompt_supp.write_text(self.supplement_prompt(allowed_targets, ledger["targets"]), encoding="utf-8")

                def supplement_done() -> bool:
                    try:
                        return isinstance(read_json(self.cand_supp), dict)
                    except Exception:  # noqa: BLE001
                        return False

                self.llm("propose-supplement", self.prompt_supp, supplement_done, str(self.cand_supp))
            extra = read_json(self.cand_supp) if self.cand_supp.exists() else {}
            filtered, supplement_meta = proposal_audit.prepare_supplement(
                primary, extra, allowed_targets, max_candidates=max(budget * 2, budget))
            supplement_meta.update(pages=sorted(low_pages), budget=budget,
                                   targets={route: sorted(targets) for route, targets in allowed_targets.items()})
            write_json(self.out / "4-propose" / "supplement-filtered.json", filtered)
            write_json(self.out / "4-propose" / "supplement-decision.json", supplement_meta)
            supp_report = self.runs / "llm-supplement" / "report.json"
            if any(filtered.values()):
                if self.args.force or not supp_report.exists():
                    filtered_path = self.out / "4-propose" / "supplement-filtered.json"
                    self.explore("render-proposals", "llm-supplement", filtered_path)
                report_paths = [path for path in (report_path, supp_report) if path.exists()]

        ledger = proposal_audit.audit_many(
            self.targets, [self.cand_llm, self.out / "4-propose" / "supplement-filtered.json"],
            [self.skipped, self.skipped_supp], report_paths)
        write_json(self.out / "4-propose" / "proposal-ledger.json", ledger)
        cands = [x for path in report_paths for p in read_json(path) for x in p["candidates"]]
        reached = sum(1 for x in cands if x.get("targetReached"))
        m = ledger["metrics"]
        return (f"{len(cands)} proposals run, {reached} reached their target; "
                f"executed {m['propose_executed']}/{m['propose_candidates']}, "
                f"new states {m['propose_new_states']}, content hits {m['propose_content_hits']}; "
                + self.count_states(self.proposal_names()))

    def step_checks(self) -> str:
        self.checks.mkdir(parents=True, exist_ok=True)
        for name in ("endpoints", "fields", *self.click_names(), *self.proposal_names()):
            if (self.runs / name).is_dir():
                self.node("checks", "relations.js", "--run", self.runs / name, "--out", self.runs / name / "relations.json")
        self.node("checks", "relations.js", "--run", self.runs, "--out", self.checks / "relations.json")
        problems = []
        for name in ("endpoints", "fields", *self.click_names(), *self.proposal_names()):
            for rep in sorted((self.runs / name).glob("*/report.json")) if (self.runs / name).is_dir() else []:
                page = read_json(rep)
                for s in page["states"]:
                    for pr in s.get("problems") or []:
                        problems.append({"route": page["route"], "run": name, "state": s["id"], "cause": (s.get("from") or [""])[0],
                                         "check": pr["check"], "level": pr["level"], "detail": pr["detail"],
                                         "screenshot": str(rep.parent / f"{s['id']}.png"), "frozenPage": str(rep.parent / f"{s['id']}.html")})
                # an error thrown by a candidate whose page looks like a state seen before (see explore.js)
                for c in page["candidates"]:
                    sid = "baseline" if c["outcome"] == "same-as-baseline" else c["outcome"].split(":", 1)[-1]
                    for pr in c.get("problems") or []:
                        problems.append({"route": page["route"], "run": name, "state": sid, "cause": c["id"],
                                         "check": pr["check"], "level": pr["level"], "detail": pr["detail"],
                                         "screenshot": str(rep.parent / f"{sid}.png"), "frozenPage": str(rep.parent / f"{sid}.html")})
        write_json(self.checks / "page-problems.json", problems)
        # the injected request failure restated by the request library is kept in the file but not counted as a finding
        counted = [p for p in problems if p["check"] != "request-error-uncaught"]
        distinct = {(p["route"], p["check"], p["detail"][:70]) for p in counted}
        rel = read_json(self.checks / "relations.json")
        return f"page checks: {len(distinct)} distinct findings in {len(counted)} states ({len(problems) - len(counted)} uncaught request errors set apart); relation checks: {sum(len(p['findings']) for p in rel['pages'])} findings"

    def step_depth(self) -> str:
        if self.args.depth_mode == "transitions":
            from scripts import state_sequences
            # Keep completed reports and any partial run after a deadline.
            # A new run must never use stale screenshots or a prior report.
            folder = self.out / "transitions"
            attempt = 1
            while folder.exists() and not state_sequences.awaiting_answer(folder):
                attempt += 1
                folder = self.out / f"transitions-{attempt}"
            opts = argparse.Namespace(from_run=self.out, out=folder, stage="run", jobs=self.args.jobs,
                                      llm_paths=0 if self.args.skip_llm else self.args.llm_paths,
                                      llm_cmd=None if self.args.skip_llm else self.args.llm_cmd,
                                      limit=self.args.depth_limit, depth_seconds=self.args.depth_seconds)
            try:
                if state_sequences.run(opts, pipeline=self) == state_sequences.WAITING:
                    raise Stop("整页路径规划待交接，完成后可继续当前运行。", WAITING)
            except (KeyError, ValueError, OSError, TypeError, subprocess.SubprocessError) as exc:
                raise Stop(f"depth: {exc}") from exc
            self.depth_folder = folder.name
            stats = read_json(folder / "results.json")
            evidence = stats["evidence"]
            # Broad packets are cache-friendly, but a completed depth run is
            # new review evidence. Force the next review step to rebuild its
            # manifest and include the new depth packets.
            self.state.get("done", {}).pop("review", None)
            return (f"{evidence['selected']}/{stats['planned']} 组入选，{evidence['completed']} 组完成操作，"
                    f"{evidence['reviewable']} 组可复核，归并为 {len(stats['reviewGroups'])} 组待复核线索"
                    if evidence["selected"] else "未找到有请求证据的单页对照，未执行多步验证")
        say("    使用功能图模式 (--depth-mode functions)")
        from scripts import function_pipeline
        opts = argparse.Namespace(from_run=self.out, route=None, stage="run", strategy="rules",
                                  plans=None, model=None, jobs=self.args.jobs, limit=self.args.depth_limit,
                                  risk_first=True, depth_seconds=self.args.depth_seconds,
                                  no_prefix_reuse=getattr(self.args, "no_prefix_reuse", False),
                                  ground_missing=self.args.ground_missing, ground_batch_size=self.args.ground_batch_size,
                                  replay=self.args.replay)
        try:
            function_pipeline.run(self, opts)
        except (KeyError, ValueError, OSError, TypeError) as exc:
            raise Stop(f"depth: {exc}") from exc
        result = read_json(self.out / "functional/results.json")
        return f"{len(result['results'])} scenarios, {result['counts'].get('candidate', 0)} to review"

    def review_inputs(self):
        from scripts.review_reuse import digest
        names = [n for n in ("endpoints", "fields", *self.click_names(), *self.proposal_names()) if (self.runs / n / "report.json").exists()]
        chosen = self.choose_states(names, int(self.args.review_limit))
        cands = [c for c in (self.cand_fields, *sorted(self.cand_clicks.parent.glob("clicks*.json")), self.cand_llm,
                             self.out / "4-propose" / "supplement-filtered.json", self.cand_supp) if c.exists()]
        depth = self.depth_review_folder()
        context = digest([getattr(self.args, "review_cache_key", None), self.args.llm_cmd, self.review_prompt(),
                          self.args.review_jobs, self.args.review_batch_size],
                         [SKILL/"references/ux-rules.md", SKILL/"scripts/review_queue.py",
                          *([SKILL/"scripts/review_comparison.py"] if getattr(self.args, "compare_review", False) else [])])
        inputs = [self.inv, *cands, TOOLS/"states-to-review.js", TOOLS/"relations.js",
                  TOOLS/"commit-evidence.js", TOOLS/"request-activity.js", TOOLS/"task-impact.js", SKILL/"scripts/review_method.py"]
        extensions = ("png",) if getattr(self.args,"review_images_only",False) else ("png","html")
        for name in names:
            inputs.extend(sorted((self.runs/name).glob("*/report.json")))
            inputs.append(self.runs/name/"relations.json")
            for ext in extensions:
                inputs.extend(sorted((self.runs/name).glob("*/baseline."+ext)))
        for key in chosen:
            inputs.extend(self.runs/(key+"."+ext) for ext in extensions)
        if depth:
            inputs.extend(p for p in (depth / "results.json", depth / "graph.json", depth / "render/report.json",
                                      depth / "llm/render/report.json") if p.is_file())
            inputs.extend(sorted((depth / "render").glob("*/*.png")))
            inputs.extend(sorted((depth / "llm/render").glob("*/*.png")))
        return names, chosen, cands, context, digest([context,chosen], inputs)

    def depth_review_folder(self) -> Path | None:
        depth = (getattr(self, "state", {}) or {}).get("done", {}).get("depth", {})
        name = depth.get("folder")
        if depth.get("options", {}).get("depth_mode") != "transitions" or not name:
            return None
        folder = self.out / name
        return folder if (folder / "results.json").is_file() and (folder / "graph.json").is_file() else None

    def step_review(self) -> str:
        if self.args.skip_llm:
            return "LLM step skipped (--skip-llm)"
        from scripts.review_reuse import restore
        compare = getattr(self.args, "compare_review", False)
        names, chosen, cands, context, source = self.review_inputs()
        self.review_source = source
        select = self.review / "select.txt"
        packets = self.review / "preview" / "run" / "transition-packets"
        manifest = self.review / "input-digest.json"
        if packets.is_dir() and (not select.exists() or select.read_text(encoding="utf-8").splitlines() != chosen
                                 or not manifest.exists() or read_json(manifest) != source):
            previous = self.review.with_name(f"7-review-previous-{time.time_ns()}")
            self.review.rename(previous)
            say(f"    review inputs changed, prior results kept at {previous}")
        if not packets.is_dir():
            self.review.mkdir(parents=True, exist_ok=True)
            select.write_text("\n".join(chosen) + "\n", encoding="utf-8")
            depth = self.depth_review_folder()
            self.node("review", "states-to-review.js", "--runs", ",".join(str(self.runs / n) for n in names), "--out", self.review,
                      *(["--candidates", ",".join(map(str,cands))] if cands else []), "--inventory", self.inv, "--select", select,
                      *(["--depth", str(depth)] if depth else []),
                      *(["--images-only"] if getattr(self.args,"review_images_only",False) else []))
            write_json(manifest, source)
            if getattr(self.args, "review_cache_key", None):
                write_json(packets.parent / "reuse-context.json", context)
                previous = sorted(self.review.parent.glob("7-review-previous-*"), reverse=True)
                reused = restore(self.review, previous, context, 1 if self.args.legacy else self.args.review_batch_size,
                                 not self.args.legacy, not (self.args.legacy or self.args.review_all_rules), compare=compare)
                write_json(self.review / "reuse.json", {"packets": reused})
                say(f"    reused {reused} packets from identical review batches")
        (self.review / "prompt.md").write_text(self.review_prompt(), encoding="utf-8")
        ledger = self.review / "preview" / "run" / "transition-review-ledger.json"

        def pending() -> list[str]:
            return sorted(e["transitionId"] for e in read_json(ledger).get("entries", []) if e.get("status") == "pending")

        # Freeze assignments after cache restoration. A failed worker's pending
        # batches can still be picked up by the single reviewer below.
        assignments = []
        if self.args.llm_cmd and self.args.review_jobs > 1 and not self.args.legacy and pending():
            from scripts.review_queue import schedule
            entries = {e["transitionId"]: e for e in read_json(ledger)["entries"]}
            assignments = schedule(entries, packets, self.args.review_batch_size, self.args.review_jobs, compare=compare)
        workers = len(assignments)
        if workers > 1:
            write_json(ledger.parent / "review-schedule.json",
                       dict(size=self.args.review_batch_size, workers=assignments, compare=compare))
            say(f"    {sum(map(len, assignments))} 个待审批次，启动 {workers} 个并发走查任务")
            prompts = []
            for i in range(workers):
                prompts.append(self.review / f"prompt.{i}.md")
                prompts[-1].write_text(self.review_prompt(f"{i}/{workers}"), encoding="utf-8")
                (self.review / "preview" / "run" / "results-draft" / f"w{i}").mkdir(parents=True, exist_ok=True)
            with ThreadPoolExecutor(workers) as pool:
                list(pool.map(lambda i: self.run_llm("review", prompts[i], f"w{i}"), range(workers)))
        self.llm("review", self.review / "prompt.md", lambda: not pending(), f"a submitted result for every packet ({len(pending())} pending)")
        findings = self.review / "preview" / "run" / "ai-findings.json"
        observed = read_json(findings).get("findings", []) if findings.exists() else []
        n = len(observed)
        if compare:
            from scripts.review_comparison import summarize
            from scripts.review_table import review_hints
            entries = read_json(ledger)["entries"]
            groups = summarize(entries, observed)
            hints = [] if getattr(self.args, "review_images_only", False) else list(review_hints(packets.parent, entries))
            write_json(packets.parent / "comparison-findings.json", {"groups": groups, "reviewHints": hints})
            say(f"    {n} findings in {len(groups)} comparison groups")
        return f"{len(list(packets.glob('*.json')))} packets reviewed, {n} findings"

    def step_summary(self) -> str:
        sdir = self.out / "summary"
        sdir.mkdir(exist_ok=True)
        proposal_names = self.proposal_names()
        stages = [("normal page + endpoint checklist", ["endpoints"]), ("+ field checklist", ["endpoints", "fields"]),
                  ("+ click paths (block graph)", ["endpoints", "fields", *self.click_names()]),
                  ("+ LLM proposals", ["endpoints", "fields", *self.click_names(), *proposal_names])]
        rows = []
        last = None
        for i, (label, names) in enumerate(stages):
            if not all((self.runs / n / "report.json").exists() for n in names):
                continue
            last = self.coverage(names, sdir / f"coverage.{i}.json")
            rows.append({"stage": label, "shown": sum(len(p["seen"]) for p in last.values()), "total": sum(p["total"] for p in last.values())})
        states = {n: self.state_count(n) for n in ("endpoints", "fields", *self.click_names(), *proposal_names) if (self.runs / n).is_dir()}
        problems = read_json(self.checks / "page-problems.json") if (self.checks / "page-problems.json").exists() else []
        rel = read_json(self.checks / "relations.json") if (self.checks / "relations.json").exists() else {"pages": [], "count": {}}
        findings = self.review / "preview" / "run" / "ai-findings.json"
        issues = read_json(findings).get("findings", []) if findings.exists() else None
        summary = {
            "project": self.cfg.get("name") or self.root.name, "pages": list(self.pages),
            "contentBlocks": rows, "statesPerRun": states, "statesTotal": sum(states.values()),
            "stillHidden": {r: [t["target"] for t in p["targets"]] for r, p in (last or {}).items()},
            "pageCheckFindings": len({(p["route"], p["check"], p["detail"][:70]) for p in problems if p["check"] != "request-error-uncaught"}),
            "uncaughtRequestErrors": len({(p["route"], p["detail"][:70]) for p in problems if p["check"] == "request-error-uncaught"}),
            "relationCheckFindings": rel.get("count", {}),
            "reviewFindings": len(issues) if issues is not None else None,
            "reviewObservations": sum(f.get("observationCount", 1) for f in issues) if issues is not None else None,
            "reviewAffectedTransitions": len({f["transitionId"] for f in issues}) if issues is not None else None,
        }
        comparison = findings.with_name("comparison-findings.json")
        if getattr(self.args, "compare_review", False) and comparison.exists():
            reviewed = read_json(comparison)
            groups = reviewed["groups"]
            summary["reviewComparisonGroups"] = len(groups)
            summary["reviewContrastGroups"] = sum(bool(g.get("contrasts")) for g in groups)
            summary["reviewTableHints"] = len(reviewed.get("reviewHints", []))
        depth = self.state["done"].get("depth")
        if depth and depth.get("options", {}).get("depth_mode") == "transitions":
            folder = depth["folder"]
            result = read_json(self.out / folder / "results.json")
            evidence = result["evidence"]
            summary["depth"] = dict(mode="transitions", folder=folder, counts=result["counts"],
                                    planner=result.get("planner"),
                                    supplemental=result.get("supplemental", 0), strategies=result.get("strategies", {}),
                                    blockedFindings=result.get("blockedFindings", 0),
                                    evidence=evidence, edges=result["edges"], planned=result["planned"],
                                    replays=result["replays"], reviewGroups=len(result["reviewGroups"]),
                                    timeSkipped=result["counts"].get("skipped", 0),
                                    budgetSkipped=result["planned"] - evidence["selected"])
        elif depth:
            result = read_json(self.out / "functional/results.json")
            budget = read_json(self.out / "functional/budget.json")
            summary["depth"] = dict(mode="functions", counts=result["counts"], scenarios=len(result["results"]),
                                    reviewGroups=len(result["reviewGroups"]) if "reviewGroups" in result else None,
                                    functions=len(result["functions"]), relations=len(result["relationsTested"]),
                                    blocked=len(budget["blocked"]),
                                    skipped=len(result["skipped"]),
                                    timeSkipped=sum(s["reason"] == "time budget" for s in result["skipped"]),
                                    budgetSkipped=sum(s["reason"] == "budget" for s in result["skipped"]))
            if "uxChecks" in result:
                ux = result["uxChecks"]
                summary["depth"].update(uxSteps=len(ux["observations"]), uxPromoted=len(ux["promoted"]))
            replay_path = self.out / "functional/reproduction.json"
            if replay_path.is_file():
                reproduction = read_json(replay_path)
                summary["depth"].update(replayRounds=reproduction["rounds"], stableGroups=reproduction["stableGroups"])
        selection = self.review / "select.txt"
        ledger = self.review / "preview/run/transition-review-ledger.json"
        if selection.exists() and ledger.exists():
            selected = selection.read_text(encoding="utf-8").splitlines()
            missing = [key for key in selected if not (self.runs / (key + ".png")).is_file()]
            statuses = [e["status"] for e in read_json(ledger)["entries"]]
            summary["walkthrough"] = dict(selected=len(selected), missingScreenshots=missing,
                                          packets=len(statuses), pending=statuses.count("pending"),
                                          needsRuntimeCheck=statuses.count("needs-runtime-check"))
        from scripts.quality_metrics import collect as collect_quality
        depth_folder = self.depth_review_folder()
        quality = collect_quality(self.out, self.state, self.review,
                                  self.out / "4-propose" / "proposal-ledger.json", depth_folder)
        summary["metrics"] = quality
        write_json(sdir / "quality-metrics.json", quality)
        if (self.review / "preview" / "run").is_dir():
            write_json(self.review / "preview" / "run" / "review-root-causes.json",
                       {"schemaVersion": 1, "groups": quality["review_root_causes"]})
        write_json(self.out / "summary.json", summary)
        lines = [f"# Summary: {summary['project']}", "", f"Pages: {', '.join(self.pages)}", "", "## Content blocks shown", "", "| After | Shown | Of |", "|---|---|---|"]
        lines += [f"| {r['stage']} | {r['shown']} | {r['total']} |" for r in rows]
        lines += ["", "## States (distinct pages, the normal page not counted)", "", "| Run | States |", "|---|---|"]
        lines += [f"| {k} | {v} |" for k, v in states.items()] + [f"| total | {summary['statesTotal']} |"]
        lines += ["", "## Findings", "", f"- Page checks: {summary['pageCheckFindings']} distinct (6-checks/page-problems.json); set apart: {summary['uncaughtRequestErrors']} uncaught request errors that only restate the injected failure",
                  f"- Relation checks: {json.dumps(summary['relationCheckFindings'], ensure_ascii=False)} (6-checks/relations.json)",
                  f"- Rule walkthrough: {summary['reviewFindings'] if summary['reviewFindings'] is not None else 'not run'} (7-review/preview/run/ai-findings.json)"]
        if issues is not None:
            lines.append(f"- Review observations before grouping: {summary['reviewObservations']} across "
                         f"{summary['reviewAffectedTransitions']} affected transitions")
        if "reviewComparisonGroups" in summary:
            lines.append(f"- Findings after state comparison: {summary['reviewComparisonGroups']} groups, "
                         f"{summary['reviewContrastGroups']} with explicit contrast references "
                         "(7-review/preview/run/comparison-findings.json)")
            if summary["reviewTableHints"]:
                lines.append(f"- 表格局部留白待核查 {summary['reviewTableHints']} 个状态，单列在 reviewHints 中")
        if "walkthrough" in summary:
            w = summary["walkthrough"]
            lines.append(f"- 选中 {w['selected']} 个非基线状态。含正常页面共 {w['packets']} 个走查包，"
                         f"{w['pending']} 个未走查，{w['needsRuntimeCheck']} 个需运行时复核。")
            if w["missingScreenshots"]:
                lines.append("- 缺少截图，未作视觉判定的状态包括 " + "、".join(w["missingScreenshots"]))
        q = summary["metrics"]
        lines += ["", "## 质量、时间与稳定性", "",
                  f"- 提案：{q['propose_candidates']} 个候选，执行 {q['propose_executed']}，动作错误 {q['propose_action_errors']}，"
                  f"新增状态 {q['propose_new_states']}（产出率 {q['propose_state_yield']:.1%}），真实内容块命中 {q['propose_content_hits']}。",
                  f"- 深度：计划 {q['depth_planned']}，入选 {q['depth_selected']}，回放 {q['depth_replays']}，完成 {q['depth_completed']}，"
                  f"可复核 {q['depth_reviewable']}，模型已审 {q['depth_reviewed_by_llm']}，证据不足分布 "
                  f"{json.dumps(q['depth_inconclusive_by_reason'], ensure_ascii=False, sort_keys=True)}。",
                  f"- 审查：原始 finding {q['review_findings_raw']}，issueKey {q['review_issue_keys']}，"
                  f"根因组 {q['review_root_cause_count']}，批次数 {q['review_batch_count']}，含对照批次 {q['review_batches_with_compare']}。",
                  f"- 时间：整轮跨度 {q['wall_seconds']}s，自动累计 {q['auto_seconds']}s，模型审查 {q['review_seconds']}s，"
                  f"模型调用 {q['model_calls']}，审查批次 {q['model_review_batches']}。",
                  f"- 稳定性：待审 {q['pending']}，缺截图 {q['missing_screenshots']}，需运行时复核 {q['needs_runtime_check']}。"]
        if summary.get("depth", {}).get("mode") == "transitions":
            d = summary["depth"]
            ev, counts = d["evidence"], d["counts"]
            lines += ["", "## 单页多步对照", "",
                      f"根据 {d['edges']} 条实测点击边和 {d['supplemental']} 个源码补充入口生成 {d['planned']} 组对照，入选 {ev['selected']} 组。"
                      f"数量限制排除 {d['budgetSkipped']} 组，时间预算跳过 {d['timeSkipped']} 组。"
                      f"实际回放 {d['replays']} 条路径。"]
            if ev["selected"]:
                lines += [f"完成操作和时序验证 {ev['completed']} 组，控件受限 {counts.get('guarded', 0)} 组，"
                          f"合计可复核 {ev['reviewable']} 组，证据不足 {counts.get('inconclusive', 0)} 组。",
                          f"待复核 {counts.get('candidate', 0)} 组，按现象归并后为 {d['reviewGroups']} 组线索。"]
                if d["blockedFindings"]:
                    lines.append(f"其中 {d['blockedFindings']} 组在失败后仍受限，计入待复核，未计入完成操作。")
            else:
                lines += ["没有满足条件的对照，本页未进行多步验证。"]
            lines += [f"[对照结果与截图]({d['folder']}/REPORT.md) · [点击图]({d['folder']}/graph.json)"]
            if d.get("planner"):
                p = d["planner"]
                lines.append(f"整页规划 {p['status']}，补充 {p['accepted']} 组，"
                             f"其中 {p['counts'].get('candidate', 0)} 组待复核。"
                             f"[规划记录]({d['folder']}/llm/planning.json)")
        elif "depth" in summary:
            d = summary["depth"]
            grouped = f"归为 {d['reviewGroups']} 组待复核线索，" if d["reviewGroups"] is not None else ""
            lines += ["", "## 深度探索", "",
                      f"执行 {d['scenarios']} 个场景，待复核 {d['counts'].get('candidate', 0)} 个，{grouped}"
                      f"证据不足 {d['counts'].get('inconclusive', 0)} 个。"
                      f"有 {d['blocked']} 个假设缺少执行条件，因数量和时间预算分别跳过 {d['budgetSkipped']}、{d['timeSkipped']} 个。",
                      "[逐步断言与截图](functional/FUNCTIONS.md) · [筛选依据](functional/budget.json)"]
            if "uxSteps" in d:
                lines += [f"[通用 UX 检查](functional/ux-checks.json)在 {d['uxSteps']} 个步骤观察到异常，"
                          f"其中 {d['uxPromoted']} 条场景由通过转为待复核，已计入上述统计。"]
            if d.get("replayRounds"):
                lines += [f"额外复现 {d['replayRounds']} 轮，有 {d['stableGroups']} 组线索在每轮均有相同路径和断言失败。"
                          " [复现记录](functional/reproduction.json)"]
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
        So does a state that shows the same screen as a chosen one (a failed and an empty "who is logged in" both
        leave a blank page).
        """
        from scripts.review_selection import prioritize

        states, queues = {}, []
        for n in names:
            for rep in sorted((self.runs / n).glob("*/report.json")):
                items = []
                report = read_json(rep)
                candidates = {c["id"]: c for c in report.get("candidates", []) if c.get("id")}
                for state in report["states"]:
                    if state["id"] == "baseline":
                        continue
                    key = f"{n}/{rep.parent.name}/{state['id']}"
                    candidate = candidates.get((state.get("from") or [None])[0])
                    if candidate:
                        state["writeObserved"] = bool(candidate.get("mockedWrites"))
                        state["skippedActions"] = candidate.get("skippedActions")
                    states[key] = state
                    items.append(key)
                if items:
                    queues.append(items)
        # Preserve the full-review order, including duplicates at the end.
        chosen, used, shown, late = [], set(), set(), []
        while queues:
            pending = []
            for q in queues:
                while q:
                    key = q.pop(0)
                    state = states[key]
                    cause = tuple(sorted(state.get("from") or []))
                    screen = state.get("hash")
                    if (cause and cause in used) or (screen and screen in shown):
                        late.append(key)
                        continue
                    chosen.append(key)
                    used.add(cause)
                    shown.add(screen)
                    break
                if q:
                    pending.append(q)
            queues = pending
        return prioritize(chosen + late, states, limit)

    # ---- prompts -------------------------------------------------------------------------------

    def supplement_prompt(self, allowed_targets: dict[str, set[str]], ledger_rows: list[dict]) -> str:
        seed_lines = []
        for rep in sorted((self.runs / "endpoints").glob("*/report.json")):
            seed_lines.append(f"- {read_json(rep)['route']}: {rep.parent / 'seeds.json'}")
        selected = [
            {"route": route, "target": target}
            for route, targets in sorted(allowed_targets.items()) for target in sorted(targets)
        ]
        previous = [row for row in ledger_rows if row.get("target") in allowed_targets.get(row.get("route"), set())]
        return f"""Task: targeted second proposal round for pages whose first model proposals had a low content-hit rate. This round has a hard budget of {len(selected)} targets and one extra model call. Propose only alternative ways to show these remaining targets. Do not repeat an execution already present in the first candidates file.

Pages (route -> source file): {self.pages_json}
Target definitions and source context (read only the selected targets): {self.targets}
Recorded normal API responses: {chr(10).join(seed_lines)}
First-round candidates (do not duplicate their endpoint changes or action sequences): {self.cand_llm}
First-round target outcomes and failure reasons: {self.out / '4-propose' / 'proposal-ledger.json'}
Candidate format and safety constraints: {SKILL / 'references' / 'candidate-format.md'}
Selected targets: {json.dumps(selected, ensure_ascii=False)}
Previous outcomes: {json.dumps(previous, ensure_ascii=False)}

Rules:
- Process every selected target. Give it at most one genuinely different candidate, or an explicit entry in the skipped file explaining why no untried safe action can show it.
- Never submit two candidates with the same endpoint change and action sequence, even if their target labels differ. Same-name controls require a unique visible container with \"within\"; \"or\" is allowed only when the primary selector has no visible match and its fallback is also unique.
- Keep each candidate to the shortest executable step sequence. Validate each step against the current state; do not combine independent assumptions.
- Do not invent successful responses. Use recorded responses where available; an interaction-only write may use \"respond\" with a copied project envelope as described in the format file.
- Write candidate JSON (route -> list, every route may be empty) to: {self.cand_supp}
- Write skips JSON (route -> list of {{\"target\": \"uN\", \"reason\": \"one line\"}}) to: {self.skipped_supp}
- Final reply: target count, candidate count, skipped count. Nothing else.
"""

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
- Work target by target in explicit batches of at most 12 targets. Sort targets so that candidates likely to reveal several content blocks or an unseen enclosing container come first, followed by per-row targets, then the rest. Every batch must be completed; never silently drop a target because the list is long.
- Give every target one final disposition: at least one candidate, or an explicit entry in the skipped file with a concrete precondition/dead-code/route reason. A target that appears in neither file is a failed proposal run.
- Keep candidates small and testable. Do not combine several independent hypotheses into one long action sequence; split them and stop a sequence at the first action that cannot be proved visible in the current state. Give same-text row actions a visible container with \"within\" (for example row 1 or the current dialog) so another row/button cannot be clicked accidentally.
- Work target by target, using only that target's packet plus the recorded responses. You MUST NOT open, list or search any file of the project repository, and must not read any file other than those named in this prompt.
- At most 2 candidates per target (a second one only when you are unsure which of two mechanisms applies). If a target cannot be shown by any response change or interaction (dead code, needs another route, needs a role the session does not have), do not invent a candidate; record it in the skipped file with a one-line reason.
- A request that is not in the recorded responses (sent only after a click: save, delete, open a detail) is no reason to skip: answer it yourself with "respond" (see the output format), copying the response envelope from a recorded response. A network failure is "abort", a file input is filled with the "upload" action.
- Selectors must identify one visible control in the current state. Prefer a container-scoped selector (e.g. ".el-table__body tr:nth-child(1) button:has-text('Edit')") or an action with \"within\": \"<unique visible container>\". An optional \"or\" text fallback is allowed only when the primary selector has no visible match and the fallback uniquely matches one visible control; never use it to choose between same-name buttons.
- Do not run the app, a browser, npm, node, or any build/test command. Do not modify any file except your two output files.
- Write the candidates as valid JSON (object: route -> list of candidates; every route listed above must be a key, with an empty list when you have no candidate) to: {self.cand_llm}
- Write the targets you skipped as valid JSON (object: route -> list of {{"target": "<unit id>", "reason": "<one line>"}}) to: {self.skipped}
- Final reply: per page, number of targets, number of candidates, number skipped. Nothing else.
"""

    def review_prompt(self, shard: str = "") -> str:
        r = self.review
        draft = r / 'preview' / 'run' / 'results-draft' / (f"w{shard.split('/')[0]}" if shard else "")
        part = f" --shard {shard} --scheduled" if shard else ""
        compare = getattr(self.args, "compare_review", False)
        if compare:
            part += " --compare"
        size = 1 if self.args.legacy else self.args.review_batch_size
        queue = f"python3 {shlex.quote(str(SKILL / 'scripts' / 'review_queue.py'))}"
        root = shlex.quote(str(r))
        if size > 1 or shard:
            compact = " --compact" if getattr(self.args, "compact_review", False) else ""
            fetch = f"Get the next page batch with `{queue} next-batch --root {root} --size {size}{part}{compact}`."
            if compact:
                fetch += (" Apply sharedPacketFields to every packet if present. Apply each instructionGroups entry"
                          " only to its listed transitionIds. Keep all packet-specific instructions and evidence separate.")
            inspect = "Open each distinct image in the top-level imagesToInspect once. Compare each state independently with the shared normal image. Never transfer a finding or observation between packets."
            if compare:
                from scripts.review_comparison import INSTRUCTIONS
                inspect = INSTRUCTIONS
            output = "a JSON array containing exactly one result per packet in this batch"
            submit = f"{queue} submit-batch <result-file> --root {root} --size {size}{part}"
        else:
            fetch = f"List pending packets with `{queue} list --root {root}`. Read one with `{queue} show <TR-id> --root {root}`."
            inspect = "Open every image in the packet's imagesToInspect."
            output = "one JSON result for this packet"
            submit = f"{queue} submit <result-file> --root {root}"
        grouping = ""
        answers = "\"ruleResults\": one entry per rule in the packet's reviewRules"
        # Four answers in five say that a rule is satisfied or does not apply. Writing them costs most of the review
        # and adds nothing to its result, so only the rules that are not satisfied get an answer.
        if not (self.args.legacy or self.args.review_all_rules):
            submit += " --findings-only"
            answers = ('"ruleResults": one entry for each rule that is NOT satisfied (status finding, insufficient-evidence or needs-runtime-check); '
                       'leave out the rules that pass or do not apply, and ignore any packet instruction that asks for an answer per rule')
        if not self.args.legacy:
            submit += " --require-issue-key"
            grouping = """
   Give every finding an "issueKey" string naming its specific trigger and user-visible failure.
   Within one transition use the SAME key for consequences of one failure, across all affected rules.
   Describe the whole issue in the first observation, then add supporting observations under the same key.
   Example: a failed load redirects to an unrelated error page. Its misleading copy, lost navigation and absent recovery share one key.
   Use distinct keys for independent defects even in the same form or rule, and for different triggering conditions.
   Do not use a rule ID, transition ID or generic page name alone as the key. Keep all evidence."""
        if compare:
            grouping = grouping.replace("and for different triggering conditions", "and for different user-visible outcomes")
        evidence_instruction = ("Use only packet evidence, rules and these screenshots. Do not read HTML or other files."
                                if getattr(self.args,"review_images_only",False) else
                                "Read frozenPages for text or structure when needed.")
        return f"""Task: UX rule walkthrough of rendered page states. A packet contains either two breadth screenshots (normal page and one constructed state) or a stepwise depth comparison (control arm and probe arm). Judge each packet against the UX rules and submit one result per packet. You only read files and submit results; you do not run the app or a browser.

Review root: {r}
Rules (read first, all of it): {SKILL / 'references' / 'ux-rules.md'}
Rule list as data: {r / 'preview' / 'run' / 'ux-rules.json'}

Repeat until the queue is empty.
1. {fetch} Stop when the queue returns no output.
2. {inspect} Image paths are relative to {r / 'preview'}. Inspect the pixels. {evidence_instruction}
3. Follow each packet's instructions. Breadth packets record one reaction in cause; depth packets record both arms in depthEvidence with per-step screenshots, request timelines, action errors, guard reasons and visible differences. Every depth finding MUST include depthTrace with the packet's exact controlId, probeId, endpoint and operationPath, plus the inspected screenshot paths. Trace evidence to those step screenshots and issueKey. Never turn an inconclusive or unmatched request into a finding.
4. Write {output} in {draft}. Include these fields in each result
   "transitionId", "verdict" (pass | finding | insufficient-evidence | needs-runtime-check),
   "imagesInspected" (exactly the packet's imagesToInspect),
   {answers}: {{"ruleId", "status" (pass | finding | not-applicable | insufficient-evidence | needs-runtime-check), "observation", "reason" (required when not-applicable), "evidence": [...]}},
   "findings": [{{"ruleId", "severity" (blocker | critical | major | minor | trivial), "confidence" (proven | candidate), "title", "impact", "recommendation", "evidence": ["pages/<file>.png", ...]}}]
   Within a packet, use each ruleId at most once in ruleResults. Combine its observations and evidence there. Keep independent problems as separate entries in findings even when they share a ruleId.
   A finding with confidence "proven" must cite one of the inspected screenshots.{grouping}
5. Submit with `{submit}`.
   A rejected result prints REJECT lines; fix the file and submit again.

Rules of conduct:
- Report only problems of the product. A value that the cause itself set (for example a very long text) is test input; how the page copes with it is what counts.
- The pages run on replayed recordings: a write does not change what later requests return. Do not report that.
- Do not modify any file outside {draft} except through the specified queue command.
- Report only the number of packets submitted and the number of findings.
"""

    # ---- driver --------------------------------------------------------------------------------

    def run(self) -> int:
        # Complete API bodies are private, short-lived and never written to the report tree.
        with tempfile.TemporaryDirectory(prefix="walkthrough-", dir=self.temp_dir) as cache:
            self.cache_root = Path(cache)
            return self.run_steps()

    def run_steps(self) -> int:
        first = NAMES.index(self.args.from_step) if self.args.from_step else 0
        last = NAMES.index(self.args.to_step) if self.args.to_step else len(NAMES) - 1
        self.preflight()
        for i, (name, num, text) in enumerate(STEPS):
            if i < first or i > last:
                continue
            done = self.state["done"]
            if name == "depth" and not (self.args.depth_limit or getattr(self.args, "depth_all", False)):
                if done.pop("depth", None) is not None:
                    done.pop("summary", None)
                    write_json(self.state_path, self.state)
                continue
            options = {key: getattr(self.args, key) for key in STEP_OPTIONS.get(name, ())
                       if hasattr(self.args, key)}
            if name == "depth" and options.get("depth_mode") == "transitions":
                options["transition_version"] = 3
                if self.args.llm_paths and not self.args.skip_llm:
                    provider = hashlib.sha256(self.args.llm_cmd.encode()).hexdigest() if self.args.llm_cmd else "handoff"
                    options["graph_planner"] = [self.args.llm_paths, provider]
            if name == "propose" and not getattr(self.args, "skip_llm", False) and "--skip-llm" in done.get(name, {}).get("result", ""):
                done.pop(name)
            if done.get(name, {}).get("options", {}) != options:
                done.pop(name, None)
            if name == "review" and hasattr(self.args, "review_limit") and not self.args.skip_llm:
                previous = self.state["done"].get("review", {})
                # Runs predating the saved limit sampled 12 states. Rebuild them for full review.
                if (int(self.args.review_limit) != previous.get("limit", 12)
                        or previous.get("result") == "LLM step skipped (--skip-llm)"
                        or (previous and hasattr(self, "runs") and previous.get("source") != self.review_inputs()[-1])):
                    self.state["done"].pop(name, None)
            label = f"[step {num}] {name}" if num != "-" else f"[{name}]"
            if name in self.state["done"] and not self.args.force and not (self.args.from_step and i >= first):
                say(f"{label}: done earlier ({self.state['done'][name]['result']})")
                continue
            say(f"{label}: {text}")
            for stale in NAMES[i:]:
                if name == "depth" and stale == "review":
                    continue  # existing broad review packets do not depend on the optional depth run
                self.state["done"].pop(stale, None)  # this step runs again: its old result and all later ones no longer hold
            write_json(self.state_path, self.state)
            started = time.time()
            try:
                result = getattr(self, "step_" + name.replace("-", "_"))()
            except Stop as stop:
                say(f"  STOPPED: {stop}")
                return stop.code
            self.state["done"][name] = {"result": result, "seconds": round(time.time() - started), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
            if options:
                self.state["done"][name]["options"] = options
            if name == "depth" and options.get("depth_mode") == "transitions" and hasattr(self, "depth_folder"):
                self.state["done"][name]["folder"] = self.depth_folder
            if name == "review" and hasattr(self.args, "review_limit"):
                self.state["done"][name]["limit"] = int(self.args.review_limit)
                if not self.args.skip_llm and getattr(self, "review_source", None):
                    self.state["done"][name]["source"] = self.review_source
            write_json(self.state_path, self.state)
            say(f"  -> {result}")
        return 0


def page_folder(route: str) -> str:
    # Keep related routes distinct even if they differ only in punctuation or case.
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", route).strip("-")[:64] or "page"
    return f"{slug}-{hashlib.sha256(route.encode()).hexdigest()[:12]}"


def run_pages(args, command, routes) -> int:
    """Run the selected routes sequentially. Each child has its own watchdog and checkpoints."""
    from scripts import page_budget
    out = Path(args.out).resolve()
    if (out / "state.json").exists():
        raise Stop("Single-run output exists. Use a new --out for per-page runs.")
    index = out / "pages.json"
    folders = {route: page_folder(route) for route in routes}
    if index.exists() and read_json(index) != folders:
        raise Stop("Page selection changed. Use a separate --out for each selection.")
    write_json(index, folders)
    codes = {}
    for route, folder in folders.items():
        dest = out / folder
        say(f"[page] {route} → {dest}")
        codes[route] = page_budget.supervise([*command, f"--page={route}", f"--out={dest}"],
                                             dest, args.page_seconds)
        write_json(out / "page-results.json", codes)
        if codes[route] == WAITING:
            return WAITING
    return next((code for code in codes.values() if code), 0)


def cmd_status(args) -> int:
    out = Path(args.out).resolve()
    if (out / "pages.json").exists():
        for route in read_json(out / "pages.json"):
            say(f"[page] {route}")
            show_steps(out / page_folder(route) / "state.json")
        return 0
    return show_steps(out / "state.json")


def show_steps(path: Path) -> int:
    done = read_json(path)["done"] if path.exists() else {}
    for name, num, text in STEPS:
        if name == "depth" and name not in done:
            continue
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
    run.add_argument("--llm-cmd", help="优先使用指定的代理命令，其次读取 WEBDETECTOR_LLM_CMD，未配置时按提示交接文件")
    run.add_argument("--skip-llm", action="store_true", help="跳过模型补充状态、整页路径规划和模型走查")
    run.add_argument("--page", help="只测试配置中的一条路由，使用独立输出目录")
    run.add_argument("--risk-driven", action=argparse.BooleanOptionalAction, default=None, help="默认启用风险排序、轻量探索、表单证据和早停，每页上限 600 秒")
    run.add_argument("--page-seconds", type=int, help="默认每页 600 秒（含模型），风险模式按页单独计时")
    run.add_argument("--risk-stop", action=argparse.BooleanOptionalAction, default=None, help="按风险排序，两个同字段取值均无可见效果后跳过中间取值")
    run.add_argument("--recheck-baseline", action=argparse.BooleanOptionalAction, default=None,
                     help="正常页有 HTTP 错误时先重新录制，校验通过后复用稳定性探测与截图")
    run.add_argument("--retry-confirm-row", action=argparse.BooleanOptionalAction, default=None, help="首行操作产生提示且未出现确认框时，尝试第二行，拦截写入")
    run.add_argument("--reuse-probe-login", action=argparse.BooleanOptionalAction, default=None, help="单页探测复用本次稳定录制的登录态，若普通页校验失败则重新登录")
    run.add_argument("--action-followups", action=argparse.BooleanOptionalAction, default=None, help="按点击步骤注入后续请求异常，优先验证末步操作")
    run.add_argument("--parallel-watch", action=argparse.BooleanOptionalAction, default=None, help="录制时并行观察正常页变化并校验静态页面")
    run.add_argument("--overlap-screening", action=argparse.BooleanOptionalAction, default=None, help="筛查长字段期间在共享并发限制内提前执行独立空值检查")
    run.add_argument("--depth-step-evidence", action=argparse.BooleanOptionalAction, default=None, help="在整页流程的多步测试中沿用独立功能测试的逐步证据模式")
    run.add_argument("--bounded-screening", action=argparse.BooleanOptionalAction, default=None, help="字段组合互相干扰且分组较小时，逐个执行所有未确认字段")
    run.add_argument("--share-timeouts", action=argparse.BooleanOptionalAction, default=None, help="同一请求先记录等待，再在原页推进到超时，保留两份证据")
    run.add_argument("--reuse-assets", action=argparse.BooleanOptionalAction, default=None, help="在本次运行的各渲染阶段复用同一版本的静态脚本、样式和字体")
    run.add_argument("--reuse-baseline", action=argparse.BooleanOptionalAction, default=None,
                     help="源代码已标记并通过校验时，复用同一次命令的正常页录制")
    run.add_argument("--overlap-graph", action=argparse.BooleanOptionalAction, default=None,
                     help="渲染接口与字段时并行构建静态块图，风险模式默认开启")
    run.add_argument("--stop-repeated-errors", action=argparse.BooleanOptionalAction, default=None,
                     help="持续重复请求并两次看到同一组错误提示时提前采证，风险模式默认开启")
    run.add_argument("--light-explore", action=argparse.BooleanOptionalAction, default=None, help="启用轻量探索并采集请求频次")
    run.add_argument("--request-activity", action=argparse.BooleanOptionalAction, default=None, help="对照变异前后同一接口的请求频次和白屏证据")
    run.add_argument("--commit-evidence", action=argparse.BooleanOptionalAction, default=None, help="记录表单确认前后证据并为新增请求推断模拟标识")
    run.add_argument("--risk-order", action=argparse.BooleanOptionalAction, default=None, help="优先执行影响任务完成的候选，保留原始状态归并顺序")
    run.add_argument("--review-images-only", action="store_true", help="走查输入仅含审查包、规则和截图，不复制冻结 HTML")
    run.add_argument("--review-cache-key", help="同一输出目录内复用完全相同的审查批次，指定模型版本和推理参数作为标识")
    run.add_argument("--review-limit", type=int, default=0, metavar="N",
                     help="走查最多选取 N 个非正常状态，默认 0 表示全部，正常页另计")
    run.add_argument("--node-modules", help="folder with playwright-core, @vue/compiler-sfc, @babel/parser")
    run.add_argument("--jobs", type=int, default=8, help="global limit for concurrent page opens (default 8)")
    run.add_argument("--depth-mode", choices=("transitions", "functions"),
                     help="默认从单页点击状态图生成对照，functions 使用原功能图方案")
    depth = run.add_mutually_exclusive_group()
    depth.add_argument("--depth-limit", type=int, default=0, help="单页多步对照组上限，功能图模式按场景计，0 不限")
    depth.add_argument("--depth-all", action="store_true", default=None, help="执行全部可用对照（默认）")
    depth.add_argument("--no-depth", "--no-depth-all", dest="depth_all", action="store_false", default=None,
                       help="关闭多步测试，仅执行广度流程")
    run.add_argument("--depth-seconds", type=int, help="深度渲染的软时间预算，到期不启动新组")
    run.add_argument("--legacy", action="store_true", help="use the original rendering, probe and single-packet review")
    run.add_argument("--review-jobs", type=int, default=4, help="自动走查并发任务上限，同一页面可分批并发，默认 4，1 为串行")
    run.add_argument("--review-all-rules", action="store_true", help="the reviewer writes an answer for every rule, also the satisfied ones (slower, as before)")
    run.add_argument("--compare-review", action=argparse.BooleanOptionalAction, default=None,
                     help="批量走查默认启用 V4，先逐包检查再比较同组状态。用 --no-compare-review 关闭对比")
    run.add_argument("--compact-review", action=argparse.BooleanOptionalAction, default=None, help="同页批次共用重复说明，默认每批最多 6 个包")
    run.add_argument("--review-batch-size", type=int, help="同一页面每次走查的包数，紧凑模式默认 6，普通模式默认 4，1 表示逐包审查")
    run.add_argument("--max-fields", type=int, default=0, help="每接口基础字段变体上限，默认 0 不限")
    run.add_argument("--max-clicks", type=int, default=0, help="每页每层点击路径上限，默认 0 不限")
    run.add_argument("--max-probe-clicks", type=int, default=0, help="每页字段探测的点击入口上限，默认 0 不限")
    run.add_argument("--propose-supplement-budget", type=int, default=8,
                     help="首轮内容块命中率低时，第二轮定向补提最多覆盖多少个未命中目标（默认 8，0 关闭）")
    run.add_argument("--click-depth", type=int, default=4, help="点击图最大层数（默认 4）")
    run.add_argument("--verify-links", action="store_true", help="also check on the page the links that the static analysis is certain of (slower; default: trust them)")
    run.add_argument("--reload-wait", help="seconds to wait after marking the source, for the dev server to reload (default 8)")
    st = sub.add_parser("status", help="show which steps are done")
    st.add_argument("--out", required=True)
    rs = sub.add_parser("restore", help="remove the data-u marks from the project source")
    rs.add_argument("--config", required=True)
    from scripts import function_pipeline
    from scripts import state_sequences
    state_sequences.add_command(sub)
    state_sequences.add_planner_flags(run)
    function_pipeline.add_command(sub)
    function_pipeline.add_depth_flags(run)
    args = ap.parse_args()
    if args.command in ("run", "transitions") and not getattr(args, "path_plans", None):
        if getattr(args, "skip_llm", False):
            args.llm_cmd = None
        elif args.llm_cmd is None:
            args.llm_cmd = os.environ.get("WEBDETECTOR_LLM_CMD", "").strip() or None
    if getattr(args, "llm_paths", 0) < 0:
        ap.error("--llm-paths 必须为非负整数")
    if args.command == "functions":
        if args.risk_first is None:
            args.risk_first = args.strategy == "rules"
        if args.probe_guard_release is None:
            args.probe_guard_release = args.risk_first
    if args.command == "run":
        if args.risk_driven is None:
            args.risk_driven = not args.legacy
        function_options = args.ground_missing or args.replay or args.no_prefix_reuse or args.probe_guard_release
        if args.depth_mode is None:
            args.depth_mode = "functions" if function_options or not args.risk_driven else "transitions"
        if args.depth_mode == "transitions" and function_options:
            ap.error("--ground-missing、--replay、--no-prefix-reuse 和 --probe-guard-release 仅用于 --depth-mode functions")
        if args.depth_mode == "transitions" and args.action_followups is None:
            args.action_followups = True
        # Dependent optimizations must not silently turn an explicitly disabled feature back on.
        if args.request_activity is False:
            if args.light_explore or args.risk_stop:
                ap.error("--light-explore and --risk-stop require request activity")
            args.light_explore = args.risk_stop = False
        if args.risk_order is False:
            if args.risk_stop:
                ap.error("--risk-stop requires risk ordering")
            args.risk_stop = False
        if args.light_explore is False:
            if args.stop_repeated_errors:
                ap.error("--stop-repeated-errors requires light exploration")
            args.stop_repeated_errors = False
        elif args.stop_repeated_errors:
            args.light_explore = True
        for option in RISK_DEFAULTS:
            if getattr(args, option) is None:
                setattr(args, option, args.risk_driven)
        if args.risk_stop:
            args.risk_order = True
        if args.risk_stop or args.light_explore:
            args.request_activity = True
        if args.risk_driven and args.page_seconds is None:
            args.page_seconds = 600
        if args.compact_review is None:
            args.compact_review = not args.legacy
        if args.review_batch_size is None:
            args.review_batch_size = 6 if args.compact_review and not args.legacy else 4
        if args.compare_review is None:
            args.compare_review = not args.legacy and not args.skip_llm and args.review_batch_size >= 2
        elif args.compare_review and (args.legacy or args.review_batch_size < 2):
            ap.error("--compare-review requires --review-batch-size >= 2 and cannot be used with --legacy")
        if min(args.jobs, args.review_batch_size, args.review_jobs, args.click_depth) < 1:
            ap.error("--jobs, --review-jobs, --review-batch-size and --click-depth must be positive")
        if min(args.max_fields, args.max_clicks, args.max_probe_clicks, args.review_limit,
               args.propose_supplement_budget) < 0:
            ap.error("--max-fields、--max-clicks、--max-probe-clicks、--review-limit 和 --propose-supplement-budget 必须为非负整数")
        if args.depth_all is None:
            args.depth_all = not args.legacy and args.depth_limit == 0
        if args.replay < 0 or args.ground_batch_size < 1:
            ap.error("复现次数必须非负，补全批量必须为正")
        if args.skip_llm and args.ground_missing:
            ap.error("--ground-missing 与 --skip-llm 互斥")
        if args.depth_limit < 0 or (not args.depth_limit and not args.depth_all and
                (args.ground_missing or args.replay or args.depth_seconds is not None or "depth" in (args.from_step, args.to_step))):
            ap.error("深度探索需要正整数 --depth-limit 或 --depth-all")
        if args.depth_seconds is not None and args.depth_seconds < 1:
            ap.error("--depth-seconds 必须大于零")
        if args.depth_mode == "transitions" and args.depth_seconds and args.depth_seconds > 600:
            ap.error("状态图对照的 --depth-seconds 不能超过 600")
    try:
        if args.command == "status":
            return cmd_status(args)
        if args.command == "restore":
            return cmd_restore(args)
        if args.command == "transitions":
            try:
                return state_sequences.run(args)
            except (KeyError, ValueError, OSError, TypeError, subprocess.SubprocessError) as exc:
                raise Stop(f"transitions: {exc}") from exc
        if args.command == "functions":
            try:
                pipeline = Pipeline(args)
                with tempfile.TemporaryDirectory(prefix="functions-", dir=pipeline.temp_dir) as cache:
                    pipeline.cache_root = Path(cache)
                    return function_pipeline.run(pipeline)
            except (KeyError, ValueError, OSError, TypeError) as exc:
                raise Stop(f"functions: {exc}") from exc
        if (Path(args.out) / "pages.json").exists() and (args.page or not args.risk_driven):
            raise Stop("Per-page output exists. Use a separate --out for a single run.")
        if args.page_seconds is not None:
            if not 1 <= args.page_seconds <= 600:
                ap.error("--page-seconds 应在 1 至 600 秒之间")
            from scripts import page_budget
            if not page_budget.guarded():
                command = [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]]
                if args.risk_driven and not args.page:
                    routes = read_json(Path(args.config)).get("pages")
                    if isinstance(routes, dict) and len(routes) > 1:
                        if not all(routes):
                            raise Stop("Page routes must be non-empty.")
                        return run_pages(args, command, routes)
                if (Path(args.out) / "pages.json").exists():
                    raise Stop("Page selection changed. Use a separate --out for each selection.")
                code = page_budget.supervise(command, Path(args.out).resolve(), args.page_seconds)
                if code == 124:
                    say("测试超过时限，未完成的步骤不计为通过。请查看 budget.json 和 state.json。")
                return code
        return Pipeline(args).run()
    except Stop as stop:
        say(f"ERROR: {stop}")
        return stop.code


if __name__ == "__main__":
    sys.exit(main())

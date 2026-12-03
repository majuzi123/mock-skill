"""Shared deterministic helpers for the H5 interaction review pipeline.

All JSON produced by these helpers is byte-stable for the same input:
- keys sorted, UTF-8, 2-space indent, trailing newline
- arrays sorted by ID codepoint where the schema defines an ID
- no timestamps, absolute paths, or random values
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCHEMA_VERSION = 1


def load_json(path: str | os.PathLike) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: str | os.PathLike, data: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True)
    p.write_text(text + "\n", encoding="utf-8")


def write_text(path: str | os.PathLike, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def read_text(path: str | os.PathLike) -> str:
    return Path(path).read_text(encoding="utf-8")


def sort_by_id(items: Iterable[Mapping[str, Any]], key: str = "id") -> list[dict]:
    return sorted((dict(item) for item in items), key=lambda item: str(item.get(key, "")))


def canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_value(obj: Any) -> str:
    return sha256_text(canonical(obj))


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def rel(path: str | os.PathLike, root: str | os.PathLike) -> str:
    """Return a project-root relative POSIX path."""
    return Path(os.path.relpath(str(path), str(root))).as_posix()


def is_safe_relpath(value: str) -> bool:
    if not isinstance(value, str) or not value or value.startswith("/"):
        return False
    parts = value.replace("\\", "/").split("/")
    return ".." not in parts and "" not in parts[:-1]


def compute_page_keys(page_ids: Sequence[str]) -> dict[str, str]:
    """Port of the page-key algorithm in references/scope.md."""
    parsed = [
        {"id": pid, "parts": [p for p in pid.split("/") if p]}
        for pid in sorted(set(page_ids))
    ]

    while parsed and all(len(p["parts"]) > 1 for p in parsed):
        heads = {p["parts"][0] for p in parsed}
        if len(heads) != 1:
            break
        for p in parsed:
            p["parts"].pop(0)

    for p in parsed:
        if len(p["parts"]) >= 2 and p["parts"][-1] == p["parts"][-2]:
            p["parts"].pop()

    generic = {"index", "page", "view", "main"}
    depth = {}
    for p in parsed:
        parts = p["parts"]
        depth[p["id"]] = 2 if len(parts) > 1 and parts[-1] in generic else 1

    changed = True
    while changed:
        changed = False
        groups: dict[str, list] = {}
        for p in parsed:
            key = "-".join(p["parts"][-depth[p["id"]]:])
            groups.setdefault(key, []).append(p)
        for group in groups.values():
            if len(group) > 1:
                for p in group:
                    if depth[p["id"]] < len(p["parts"]):
                        depth[p["id"]] += 1
                        changed = True

    result = {}
    for p in parsed:
        key = "-".join(p["parts"][-depth[p["id"]]:])
        key = re.sub(r"[^A-Za-z0-9._-]", "-", key)
        result[p["id"]] = key
    return result


def png_name(page_key: str, scene_id: str, lang: str | None = None, default_lang: str | None = None) -> str:
    if lang and default_lang and lang != default_lang:
        return f"i18n/{page_key}--{scene_id}.png"
    return f"{page_key}--{scene_id}.png"


def ensure_dirs(root: str | os.PathLike, names: Iterable[str]) -> None:
    for name in names:
        Path(root, name).mkdir(parents=True, exist_ok=True)


def stage_order() -> list[str]:
    return ["S0", "S1", "S2", "S3", "S3b", "S4", "S5", "S6", "S6b", "S7", "S8", "S8.5", "S9"]


def stage_dependencies() -> dict[str, list[str]]:
    return {
        "S0": [],
        "S1": ["S0"],
        "S2": ["S1"],
        "S3": ["S2"],
        "S3b": ["S3"],
        "S4": ["S3", "S3b"],
        "S5": ["S4"],
        "S6": ["S5"],
        "S6b": ["S6"],
        "S7": ["S6", "S6b"],
        "S8": ["S7"],
        "S8.5": ["S8"],
        "S9": ["S8.5"],
    }


def load_ledger(root: str | os.PathLike) -> dict:
    path = Path(root, "preview/run/stage-ledger.json")
    if not path.exists():
        return {"schemaVersion": SCHEMA_VERSION, "currentStage": None, "stages": []}
    return load_json(path)


def ledger_set(ledger: dict, stage: str, status: str, artifacts: Sequence[str] | None = None) -> dict:
    stages = [s for s in ledger.get("stages", []) if s.get("stage") != stage]
    stages.append({"stage": stage, "status": status, "artifacts": list(artifacts or [])})
    order = {name: i for i, name in enumerate(stage_order())}
    stages.sort(key=lambda s: order.get(s.get("stage"), 999))
    ledger["stages"] = stages
    ledger["currentStage"] = stage if status in ("in_progress", "passed", "failed") else ledger.get("currentStage")
    return ledger


def stage_status(ledger: dict, stage: str) -> str | None:
    for item in ledger.get("stages", []):
        if item.get("stage") == stage:
            return item.get("status")
    return None


def require_root(root: str | os.PathLike) -> Path:
    p = Path(root).resolve()
    if not p.is_dir():
        raise SystemExit(f"project root not found: {p}")
    return p


def load_transition_results(root: str | os.PathLike) -> dict[str, dict]:
    """Return {transitionId: submitted result} from preview/run/transition-results."""
    base = Path(root, "preview/run/transition-results")
    out: dict[str, dict] = {}
    if not base.is_dir():
        return out
    for path in sorted(base.glob("*.json")):
        try:
            data = load_json(path)
        except json.JSONDecodeError:
            continue
        tid = data.get("transitionId") or path.stem
        out[tid] = data
    return out

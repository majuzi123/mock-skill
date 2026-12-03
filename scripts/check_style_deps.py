#!/usr/bin/env python3
"""S8: detect component-library dependencies whose CSS entry is never imported."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import require_root, write_json  # noqa: E402

# package -> (display name, css tokens that count as importing its stylesheet)
LIBRARIES = {
    "element-plus": ("Element Plus", ("element-plus/", "theme-chalk")),
    "ant-design-vue": ("Ant Design Vue", ("ant-design-vue/dist/", "antd/dist/")),
    "vant": ("Vant", ("vant/lib/", "vant/es/")),
    "naive-ui": ("Naive UI", ("naive-ui/es/", "naive-ui/lib/")),
    "arco-design": ("Arco Design", ("@arco-design/web-vue/dist/",)),
    "@arco-design/web-vue": ("Arco Design", ("@arco-design/web-vue/dist/",)),
    "tdesign-vue": ("TDesign Vue", ("tdesign-vue/es/",)),
    "tdesign-vue-next": ("TDesign Vue Next", ("tdesign-vue-next/es/",)),
    "vant-weapp": ("Vant Weapp", ("vant-weapp/",)),
    "nutui": ("NutUI", ("nutui/",)),
}
SOURCE_EXTS = {".js", ".ts", ".jsx", ".tsx", ".vue", ".mjs", ".cjs"}
STYLE_EXT = (".css", ".scss", ".less", ".styl")


def read_deps(root: Path) -> dict[str, str]:
    path = root / "package.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    deps: dict[str, str] = {}
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        for name, version in (data.get(key) or {}).items():
            deps[name] = version
    return deps


def iter_sources(root: Path) -> list[Path]:
    base = root / "src"
    if not base.exists():
        return []
    out = []
    for path in base.rglob("*"):
        if path.is_file() and path.suffix in SOURCE_EXTS:
            out.append(path)
    return sorted(out)


def style_imports(root: Path) -> list[dict]:
    rows = []
    patterns = [re.compile(r"""import\s+['"]([^'"]+\.(?:css|scss|less|styl|sass))['"]"""),
                re.compile(r"""@import\s+['"]([^'"]+)['"]""")]
    for path in iter_sources(root):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in patterns:
            for match in pattern.finditer(text):
                rows.append({"file": path.relative_to(root).as_posix(), "specifier": match.group(1)})
    return sorted(rows, key=lambda r: (r["file"], r["specifier"]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--strict", action="store_true", help="exit 1 when a library CSS import is missing")
    args = ap.parse_args()
    root = require_root(args.root)
    deps = read_deps(root)
    imports = style_imports(root)
    libraries = []
    missing = []
    for package, (display, tokens) in LIBRARIES.items():
        if package not in deps:
            continue
        matched = sorted({row["file"] for row in imports if any(token in row["specifier"] for token in tokens)})
        entry = {"package": package, "name": display, "version": deps[package],
                 "cssImported": bool(matched), "importedBy": matched}
        libraries.append(entry)
        if not matched:
            missing.append(package)

    report = {
        "schemaVersion": 1,
        "ok": not missing,
        "libraries": sorted(libraries, key=lambda x: x["package"]),
        "styleImports": imports,
        "missingCss": sorted(missing),
        "note": "N/A when a project injects styles through a build plugin; verify manually.",
    }
    write_json(root / "preview/run/style-deps.json", report)
    for package in missing:
        print(f"WARN {package} has no detected stylesheet import", file=sys.stderr)
    print(f"style-deps libraries={len(libraries)} missingCss={len(missing)}")
    return 0 if (not args.strict or not missing) else 1


if __name__ == "__main__":
    raise SystemExit(main())

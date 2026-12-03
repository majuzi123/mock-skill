#!/usr/bin/env python3
"""S8.5: draw deterministic rectangles on a screenshot for issue evidence."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _lib import require_root, write_json  # noqa: E402


def parse_box(raw: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(f"invalid box {raw!r}; expected x,y,w,h")
    try:
        x, y, w, h = (int(p) for p in parts)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid box {raw!r}: {exc}") from exc
    if w <= 0 or h <= 0:
        raise argparse.ArgumentTypeError(f"invalid box {raw!r}; w/h must be positive")
    return x, y, w, h


def resolve(root: Path, value: str) -> Path:
    for candidate in (Path(value), root / value, root / "preview" / value, root / "preview/pages" / value):
        if candidate.is_file():
            return candidate
    raise SystemExit(f"image not found: {value}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--box", action="append", type=parse_box, required=True, help="x,y,w,h (repeatable)")
    ap.add_argument("--output", default=None)
    ap.add_argument("--color", default="#e02020")
    args = ap.parse_args()
    root = require_root(args.root)
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(f"Pillow required: {exc}") from exc

    source = resolve(root, args.image)
    output = Path(args.output) if args.output else root / "preview/run/annotated" / source.name
    if not output.is_absolute():
        output = root / output
    output.parent.mkdir(parents=True, exist_ok=True)

    image = Image.open(source).convert("RGB")
    draw = ImageDraw.Draw(image)
    width = max(2, min(image.size) // 200)
    for x, y, w, h in args.box:
        draw.rectangle([x, y, x + w, y + h], outline=args.color, width=width)
    image.save(output)

    meta = {
        "schemaVersion": 1,
        "source": source.relative_to(root).as_posix() if source.is_relative_to(root) else source.name,
        "output": output.relative_to(root).as_posix() if output.is_relative_to(root) else output.name,
        "boxes": [list(box) for box in args.box],
        "color": args.color,
        "size": list(image.size),
    }
    write_json(output.with_suffix(".json"), meta)
    print(f"annotated {meta['output']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Local cross-check of partial text loss in frozen table snapshots."""
from html.parser import HTMLParser


class _Tables(HTMLParser):
    """Read simple data rows only. Skip nested tables and merged cells."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self.depth = 0
        self.row = self.cell = None
        self.invalid = False

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.depth += 1
            if self.depth == 1:
                self.tables.append([])
                self.invalid = False
            else:
                self.invalid = True
        if self.depth != 1:
            return
        if tag == 'tr':
            self.row = []
        elif tag == 'td' and self.row is not None:
            self.cell = []
            if any(k in ('colspan', 'rowspan') and v != '1' for k, v in attrs):
                self.invalid = True
        elif self.cell is not None and tag in ('img', 'svg', 'input', 'select', 'canvas', 'button'):
            self.cell.append(None)

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == 'table' and self.depth:
            self.depth -= 1
            if not self.depth:
                if self.invalid:
                    self.tables[-1] = []
                self.row = self.cell = None
        elif self.depth == 1:
            if tag == 'td' and self.cell is not None:
                value = None if None in self.cell else ' '.join(''.join(self.cell).split())
                self.row.append(value)
                self.cell = None
            elif tag == 'tr':
                if self.row:
                    self.tables[-1].append(self.row)
                self.row = self.cell = None


def partial_gaps(before, after):
    """Require unchanged row context and a previously populated column with remaining values."""
    if len(before) != len(after):
        return
    for index, (old, new) in enumerate(zip(before, after), 1):
        if not old or len(old) != len(new) or len({len(row) for row in old + new}) != 1:
            continue
        for col in range(len(old[0])):
            if not all(row[col] for row in old):
                continue
            if not any(a[col] == b[col] for a, b in zip(old, new)):
                continue
            gaps = [i for i, (a, b) in enumerate(zip(old, new), 1)
                    if b[col] == '' and any(b) and a[:col] == b[:col] and a[col+1:] == b[col+1:]]
            if gaps:
                yield dict(table=index, column=col + 1, rows=gaps)


def review_hints(run, entries):
    """Only export locations and screenshot references. Never export HTML or cell text."""
    from .review_comparison import family
    from .review_queue import load_json

    preview = run.parent.resolve()
    baselines = {}

    def read(name, baseline=False):
        path = (preview / name).resolve()
        if path.suffix != '.html' or not path.is_relative_to(preview) or not path.is_file():
            return []
        if path in baselines:
            return baselines[path]
        parser = _Tables()
        parser.feed(path.read_text(encoding='utf-8', errors='replace'))
        parser.close()
        if baseline:
            baselines[path] = parser.tables
        return parser.tables

    for entry in entries:
        if entry.get('status') != 'pass' or not entry.get('comparedTogether') or entry.get('findings'):
            continue
        tid = entry['transitionId']
        packet = load_json(run / 'transition-packets' / (tid + '.json'))
        pages = packet.get('frozenPages') or []
        key = family(packet)
        if not key or key[0] != 'field' or len(pages) != 2:
            continue
        baseline = read(pages[0], baseline=True)
        if not any(baseline):
            continue
        gaps = list(partial_gaps(baseline, read(pages[1])))
        if gaps:
            yield dict(kind='partial-table-text-loss', transitionId=tid, cells=gaps,
                       evidence=packet['imagesToInspect'])

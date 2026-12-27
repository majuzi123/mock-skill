"""Opt-in reuse of a validated batch from this output directory only."""
import hashlib
import json
from pathlib import Path

from . import review_queue as queue


def digest(parts, paths=()):
    h = hashlib.sha256()

    def feed(blob):
        h.update(len(blob).to_bytes(8, 'big'))
        h.update(blob)

    feed(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode())
    for path in paths:
        feed(str(path).encode())
        feed(path.read_bytes() if path.is_file() else b'')
        feed(b'file' if path.is_file() else b'missing')
    return h.hexdigest()


def batches(run, size):
    directory = run / 'transition-packets'
    groups = {}
    for path in sorted(directory.glob('TR-*.json')):
        packet = queue.load_json(path)
        groups.setdefault(queue.group_key(packet), []).append(packet)
    for group in groups.values():
        for start in range(0, len(group), size):
            yield group[start:start+size]


def signature(run, packets, context):
    paths = [run / 'ux-rules.json']
    for packet in packets:
        for key in ('imagesToInspect', 'frozenPages'):
            for name in packet.get(key, []):
                path = (run.parent / name).resolve()
                if not path.is_relative_to(run.parent.resolve()) or not path.is_file():
                    return None
                paths.append(path)
    # Directory names of archived reviews change. Compare relative paths and exact bytes.
    h = hashlib.sha256(digest([context, packets]).encode())
    for path in dict.fromkeys(paths):
        if not path.is_file():
            return None
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def restore(root, previous, context, size, require_issue_key, findings_only):
    run = root / 'preview/run'
    ledger_path = run / 'transition-review-ledger.json'
    ledger = queue.load_json(ledger_path)
    entries = {e['transitionId']:e for e in ledger['entries']}
    saved = 0
    for packets in batches(run, size):
        ids = [p['transitionId'] for p in packets]
        if any(entries[tid]['status'] != 'pending' for tid in ids):
            continue
        fingerprint = signature(run, packets, context)
        if not fingerprint:
            continue
        for archive in previous:
            old = archive / 'preview/run'
            record = old / 'review-batches' / (ids[0] + '.json')
            if not record.is_file():
                continue
            try:
                receipt = queue.load_json(record)
                if receipt['ids'] != ids or receipt['signature'] != fingerprint:
                    continue
                results = [queue.load_json(old / 'transition-results' / (tid+'.json')) for tid in ids]
                if receipt['results'] != digest(results):
                    continue
                if any(r['transitionId'] != tid or queue.validate(p,r,require_issue_key=require_issue_key,
                           findings_only=findings_only) for tid,p,r in zip(ids,packets,results)):
                    continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            queue.accept(run, ledger_path, ledger, entries, packets, results)
            saved += len(ids)
            break
    return saved

"""Opt-in reuse of a validated batch from this output directory only."""
import hashlib
import json
from pathlib import Path

from . import review_comparison, review_queue as queue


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


def batches(run, size, *, compare=False):
    directory = run / 'transition-packets'
    ids = (p.stem for p in directory.glob('TR-*.json'))
    for batch in queue.batch_ids(ids, directory, size, compare=compare):
        yield [queue.load_json(directory / f"{tid}.json") for tid in batch]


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


def restore(root, previous, context, size, require_issue_key, findings_only, *, compare=False):
    run = root / 'preview/run'
    ledger_path = run / 'transition-review-ledger.json'
    ledger = queue.load_json(ledger_path)
    entries = {e['transitionId']:e for e in ledger['entries']}
    saved = 0
    for packets in batches(run, size, compare=compare):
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
                if receipt.get('compare', False) != compare or receipt['ids'] != ids or receipt['signature'] != fingerprint:
                    continue
                results = [queue.load_json(old / 'transition-results' / (tid+'.json')) for tid in ids]
                if receipt['results'] != digest(results):
                    continue
                peers = review_comparison.peers(packets) if compare else {}
                if any(r['transitionId'] != tid or queue.validate(
                        p, r, require_issue_key=require_issue_key, findings_only=findings_only,
                        compare=compare, peers=peers.get(tid, ())) for tid, p, r in zip(ids, packets, results)):
                    continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            queue.accept(run, ledger_path, ledger, entries, packets, results, compare=compare)
            saved += len(ids)
            break
    return saved

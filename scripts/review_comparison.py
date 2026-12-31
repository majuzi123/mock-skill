"""Plan same-page comparisons without changing the set of review packets."""
from collections import defaultdict
import re


INSTRUCTIONS = """Inspect each distinct screenshot once. Use two passes, then submit once.
Pass 1 — Check each packet independently against normal, including ungrouped forms, dialogs and
the reference. Check whether the task remains usable. During waiting look for blank content,
imperceptible progress or premature empty feedback. Distinguish an overlay from a final result.
Pass 2 — Within each comparisonGroups entry contrast pending, empty success, failure and recovery.
Check individual values as well as whole regions. Preserve local issues. A shared appearance alone
is insufficient. alsoReachedBy lists alternative causes of one image. If a finding depends on a
contrast, include "contrastWith" in it listing other transitionIds in its group. State the difference.
Use ONE finding per user problem per affected packet. Combine a failure, misleading copy, lost
controls and missing recovery in ONE entry with its primary rule. Keep supporting rules in ruleResults.
Reuse the EXACT same short, specific issueKey across states for the same impact and remedy. Separate
independent fixes such as access guidance versus retry. Exclude speculative consequences. Describe
visible affordances without claiming untested actions or duration. Cite only the packet's own images,
including its changed image for proven findings. Keep each field brief and avoid repeating text."""


def family(packet):
    """A matching endpoint alone is insufficient for actions and field mutations."""
    cause = packet.get('cause') or {}
    endpoint = cause.get('endpoint')
    observed = cause.get('observedDifference') or {}
    if not endpoint or observed.get('actionErrors') or len(packet.get('imagesToInspect', [])) < 2:
        return None
    actions = cause.get('actions') or []
    if actions:
        request = observed.get('requestAtAction') or {}
        if request.get('applied') is not True or not request.get('step'):
            return None
        return ('action', endpoint, tuple(actions), request['step'])
    summary = cause.get('summary', '')
    if summary.startswith(('The request ', 'The list ')):
        return ('request', endpoint)
    if summary.startswith('In the response of '):
        fields = re.findall(r'`([^`]+)`', summary)
        if len(fields) == 1:
            return ('field', endpoint, fields[0])
    return None


def pack(packets, size):
    """Keep families together while giving multi-image depth packets small batches."""
    by_id = {packet['transitionId']: packet for packet in packets}

    def capacity(packet):
        if not packet.get('depthEvidence'):
            return size
        images = len(packet.get('imagesToInspect') or [])
        checkpoints = max(
            len((packet.get('depthEvidence') or {}).get(arm, {}).get('checkpoints') or [])
            for arm in ('control', 'probe')
        )
        return min(size, 1 if images > 6 or checkpoints > 4 else 2)

    groups = defaultdict(list)
    for packet in packets:
        tid = packet['transitionId']
        groups[family(packet) or ('single', tid)].append(tid)
    chunks = []
    for ids in sorted(groups.values(), key=len, reverse=True):
        limit = min(by_id[tid].get('_packCapacity', capacity(by_id[tid])) for tid in ids)
        chunks.extend(ids[index:index + limit] for index in range(0, len(ids), limit))
    bins = []
    limits = []
    for chunk in sorted(chunks, key=len, reverse=True):
        need = len(chunk)
        fits = [index for index, row in enumerate(bins)
                if len(row) + need <= min(limits[index], *(capacity(by_id[tid]) for tid in chunk))]
        if fits:
            index = max(fits, key=lambda item: len(bins[item]))
            bins[index].extend(chunk)
            limits[index] = min(limits[index], *(capacity(by_id[tid]) for tid in chunk))
        else:
            bins.append(list(chunk))
            limits.append(min(capacity(by_id[tid]) for tid in chunk))
    return bins


def comparisons(packets):
    by_family = defaultdict(list)
    for packet in packets:
        key = family(packet)
        page = packet.get('transition', {}).get('pageId')
        if key and page:
            by_family[page, packet['imagesToInspect'][0], key].append(packet['transitionId'])
    return [dict(kind=key[0], endpoint=key[1], transitionIds=ids)
            for (_, _, key), ids in by_family.items() if len(ids) > 1]


def peers(packets):
    """Only states actually presented together can be contrast references."""
    return {tid: set(group['transitionIds']) - {tid}
            for group in comparisons(packets) for tid in group['transitionIds']}


def summarize(entries, findings):
    """A secondary view. Never rewrite original findings, verdicts or evidence."""
    by_id = {e['transitionId']: e for e in entries}
    groups = defaultdict(list)
    for finding in findings:
        tid = finding['transitionId']
        entry = by_id.get(tid, {})
        compared = entry.get('comparedTogether', [])
        key = finding.get('issueKey', '').strip()
        cited = {s.split('#', 1)[0] for s in finding['evidence']}
        if tid in compared and key and entry.get('changedImage') in cited:
            groups[tuple(compared), key].append(finding)
        else:
            groups[finding['id']].append(finding)
    output = []
    for rows in groups.values():
        item = dict(title=' / '.join(dict.fromkeys(r['title'] or '' for r in rows)),
                    issueKey=rows[0].get('issueKey'),
                    transitionIds=[r['transitionId'] for r in rows],
                    findingIds=[r['id'] for r in rows],
                    evidence=list(dict.fromkeys(e for r in rows for e in r['evidence'])))
        # A reference state can be healthy. Keep it out of the affected-state list.
        contrasts = []
        for row in rows:
            tid = row['transitionId']
            for other in row.get('contrastWith', []):
                target = by_id.get(other, {})
                if (other != tid and other in by_id.get(tid, {}).get('comparedTogether', [])
                        and tid in target.get('comparedTogether', []) and target.get('changedImage')):
                    contrasts.append(dict(findingId=row['id'], transitionId=other, image=target['changedImage']))
        if contrasts:
            item['contrasts'] = contrasts
        output.append(item)
    return output

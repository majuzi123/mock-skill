from copy import deepcopy

import pytest

from scripts import review_comparison as comparison
from scripts import review_queue as queue
from scripts import review_reuse as reuse


def packet(i, endpoint='GET /items', page='items', baseline='normal', **cause):
    return dict(transitionId=f'TR-{i:04}', transition=dict(pageId=page),
                imagesToInspect=[f'pages/{baseline}.png', f'pages/{i}.png'],
                reviewRules=['UX-01'],
                cause=dict({'summary': 'The request fails.', 'endpoint': endpoint}, **cause))


def result(p):
    return dict(transitionId=p['transitionId'], imagesInspected=p['imagesToInspect'],
                verdict='finding', ruleResults=[dict(ruleId='UX-01', status='finding', observation='loading')],
                findings=[dict(issueKey='stuck', ruleId='UX-01', severity='major', title='stuck',
                               confidence='proven', evidence=[p['imagesToInspect'][-1] + '#table'])])


def test_only_same_operation_step_or_field_can_be_compared():
    def action(i, name='save', step=2, applied=True, errors=None):
        return packet(i, actions=['edit', name], observedDifference=dict(
            requestAtAction=dict(applied=applied, step=step), actionErrors=errors))

    packets = [packet(1), packet(2, summary='The list `items` is empty.'), packet(3, 'POST /items'),
               action(4), action(5), action(6, step=1), action(7, applied=False),
               action(8, name='cancel'), action(9, errors=['not found']),
               packet(10, summary='In the response of GET /items, `name` is missing.'),
               packet(11, summary='In the response of GET /items, `name` is null.'),
               packet(12, summary='In the response of GET /items, `code` is null.'),
               packet(13, summary='unknown'), packet(14, endpoint=None)]
    original = deepcopy(packets)
    for compact in [True, False]:
        assert 'comparisonGroups' not in queue.present_batch(packets, compact)
        view = queue.present_batch(packets, compact, compare=True)
        assert [(g['kind'], g['transitionIds']) for g in view['comparisonGroups']] == [
            ('request', ['TR-0001', 'TR-0002']), ('action', ['TR-0004', 'TR-0005']),
            ('field', ['TR-0010', 'TR-0011'])]
    assert packets == original
    with pytest.raises(ValueError):
        queue.present_batch([packet(1), packet(2, baseline='other')], compare=True)


def test_stable_plan_preserves_budget_and_resumes_without_regrouping(tmp_path):
    folder = tmp_path / 'transition-packets'
    entries = {}
    for p in [packet(1), packet(2, 'GET /x'), packet(3), packet(4, 'GET /x'),
              packet(5, page='other'), packet(6, baseline='other')]:
        tid = p['transitionId']
        queue.write_json(folder / f'{tid}.json', p)
        entries[tid] = dict(status='pending')
    default = queue.batch_ids(entries, folder, 2)
    compared = queue.batch_ids(reversed(entries), folder, 2, compare=True)
    assert len(compared) == len(default) == 4
    assert default[0] == ['TR-0001', 'TR-0002']
    assert compared == [['TR-0001', 'TR-0003'], ['TR-0002', 'TR-0004'], ['TR-0005'], ['TR-0006']]
    workers = queue.schedule(entries, folder, 2, 2, compare=True)
    queue.write_json(tmp_path / 'review-schedule.json', dict(workers=workers, size=2, compare=True))
    entries['TR-0001']['status'] = 'pass'
    assert queue.next_batch(entries, folder, 2, (0, 2), scheduled=True, compare=True) == [packet(3)]
    with pytest.raises(SystemExit):
        queue.next_batch(entries, folder, 2, (0, 2), scheduled=True)
    large = comparison.pack([packet(i) for i in range(13)], 6)
    assert list(map(len, large)) == [6, 6, 1]


def test_comparison_evidence_cannot_be_transferred():
    p = packet(1)
    r = result(p)
    assert not queue.validate(p, r, compare=True)
    r['ruleResults'][0]['evidence'] = ['pages/2.png#label']
    assert queue.validate(p, r, compare=True)
    del r['ruleResults'][0]['evidence']
    r['findings'][0]['evidence'] = ['pages/normal.png']
    assert not queue.validate(p, r)
    assert queue.validate(p, r, compare=True)
    r['findings'][0]['evidence'] = ['pages/1.png', 'pages/2.png']
    assert queue.validate(p, r, compare=True)


def test_comparison_view_and_cache_preserve_actual_review_groups(tmp_path):
    packets = [packet(1), packet(2), packet(3, 'GET /other'), packet(4, 'GET /other'), packet(5, None)]
    results = [result(p) for p in packets]
    results[3]['findings'][0]['issueKey'] = 'access-denied'
    results[0]['findings'][0]['contrastWith'] = ['TR-0002']

    def setup(root):
        run = root / 'preview/run'
        ledger_path = run / 'transition-review-ledger.json'
        entries = {p['transitionId']: dict(transitionId=p['transitionId'], status='pending') for p in packets}
        ledger = dict(entries=list(entries.values()))
        queue.write_json(ledger_path, ledger)
        queue.write_json(run / 'reuse-context.json', 'context')
        queue.write_json(run / 'ux-rules.json', {})
        for p in packets:
            queue.write_json(run / 'transition-packets' / (p['transitionId'] + '.json'), p)
            for image in p['imagesToInspect']:
                queue.write_json(run.parent / image, {})
        return run, ledger_path, ledger, entries

    old, current = tmp_path / 'old', tmp_path / 'new'
    queue.accept(*setup(old), packets, results, compare=True)
    run, ledger_path, _, _ = setup(current)
    assert reuse.restore(current, [old], 'context', 6, True, True) == 0
    assert reuse.restore(current, [old], 'context', 6, True, True, compare=True) == 5
    entries = queue.load_json(ledger_path)['entries']
    raw = queue.load_json(run / 'ai-findings.json')['findings']
    groups = comparison.summarize(entries, raw)
    assert len(raw) == 5 and len(groups) == 4
    assert groups[0]['transitionIds'] == ['TR-0001', 'TR-0002']
    assert groups[0]['evidence'] == ['pages/1.png#table', 'pages/2.png#table']
    assert groups[0]['contrasts'][0]['transitionId'] == 'TR-0002'
    assert len(comparison.summarize([], raw)) == 5


def test_pipeline_comparison_handoff_and_summary(tmp_path):
    from types import SimpleNamespace
    from main import Pipeline

    pipe = Pipeline.__new__(Pipeline)
    pipe.args = SimpleNamespace(skip_llm=False, compare_review=True, llm_cmd=None, legacy=False,
                                review_batch_size=6, review_all_rules=False)
    pipe.cfg, pipe.pages, pipe.state = {}, ['/items'], {'done': {}}
    pipe.root = pipe.out = tmp_path
    pipe.skipped = tmp_path / 'skipped.json'
    pipe.runs, pipe.checks, pipe.review = tmp_path / 'runs', tmp_path / 'checks', tmp_path / '7-review'
    pipe.click_names = lambda: []
    pipe.review_inputs = lambda: ([], ['state'], [], 'context', 'source')
    run = pipe.review / 'preview/run'
    packets = [packet(1), packet(2)]
    for p in packets:
        queue.write_json(run / 'transition-packets' / (p['transitionId'] + '.json'), p)
    (pipe.review / 'select.txt').write_text('state\n')
    queue.write_json(pipe.review / 'input-digest.json', 'source')
    queue.accept(run, run / 'transition-review-ledger.json', {}, {}, packets,
                 [result(p) for p in packets], compare=True)
    pipe.step_review()
    pipe.step_summary()
    summary = queue.load_json(pipe.out / 'summary.json')
    assert summary['reviewFindings'] == 2
    assert summary['reviewComparisonGroups'] == 1
    assert summary['reviewContrastGroups'] == 0
    assert summary['walkthrough']['pending'] == 0
    assert len(queue.load_json(run / 'comparison-findings.json')['groups']) == 1


def test_contrast_only_references_other_states_in_same_presented_group():
    packets = [packet(1), packet(2), packet(3, 'POST /items'),
               packet(4, page='other'), packet(5, baseline='other')]
    peers = comparison.peers(packets)
    assert peers == {'TR-0001': {'TR-0002'}, 'TR-0002': {'TR-0001'}}
    p = packets[0]
    r = result(p)
    for refs in [['TR-0001'], ['TR-0002', 'TR-0003'], ['TR-0004'], ['TR-0005'],
                 ['TR-0099'], 'TR-0002', [None], None]:
        r['findings'][0]['contrastWith'] = refs
        assert queue.validate(p, r, compare=True, peers=peers['TR-0001'])
    r['findings'][0]['contrastWith'] = ['TR-0002']
    assert not queue.validate(p, r, compare=True, peers=peers['TR-0001'])
    assert queue.validate(p, r, compare=True)  # Original peer absent on partial resume.


def test_contrast_preserves_reference_without_flagging_it(tmp_path):
    packets = [packet(i) for i in range(1, 4)]
    results = [result(p) for p in packets]
    for row in results[1:]:
        row.update(verdict='pass', findings=[], ruleResults=[])
    findings = results[0]['findings']
    findings.append(dict(findings[0], contrastWith=['TR-0002', 'TR-0003']))
    findings.append(dict(findings[0], contrastWith=['TR-0002']))
    run = tmp_path / 'preview/run'
    ledger = {}
    queue.accept(run, run / 'transition-review-ledger.json', ledger, {}, packets, results, compare=True)
    raw = queue.load_json(run / 'ai-findings.json')['findings']
    assert len(raw) == 1 and raw[0]['contrastWith'] == ['TR-0002', 'TR-0003']
    group, = comparison.summarize(ledger['entries'], raw)
    assert group['transitionIds'] == ['TR-0001']
    assert group['evidence'] == ['pages/1.png#table']
    assert group['contrasts'] == [
        dict(findingId=raw[0]['id'], transitionId='TR-0002', image='pages/2.png'),
        dict(findingId=raw[0]['id'], transitionId='TR-0003', image='pages/3.png')]


def test_partial_table_loss_needs_unchanged_context():
    from scripts.review_table import partial_gaps
    old = [['A', 'type1'], ['B', 'type2'], ['C', 'type3']]
    changed = [['A', 'type1'], ['B', ''], ['C', '']]
    assert list(partial_gaps([old], [changed])) == [dict(table=1, column=2, rows=[2, 3])]
    assert not list(partial_gaps([old], [[['A', ''], ['B', ''], ['C', '']]]))
    assert not list(partial_gaps([old], [[changed[0], changed[2], changed[1]]]))
    assert not list(partial_gaps([old], [changed[:2]]))
    assert not list(partial_gaps([old], [[changed[0], ['B', None], old[2]]]))


def test_table_hints_only_for_comparable_passed_fields(tmp_path):
    from scripts.review_table import review_hints
    run = tmp_path / 'preview/run'
    pages = run.parent / 'pages'
    pages.mkdir(parents=True)
    p = packet(1, summary='In the response of GET /items, the list at `data` has 60 rows.')
    p['frozenPages'] = ['pages/normal.html', 'pages/1.html']
    path = run / 'transition-packets/TR-0001.json'
    queue.write_json(path, p)
    html = '<table><tbody><tr><td>A</td><td>item</td></tr><tr><td>B</td><td>{}</td></tr></tbody></table>'
    (pages / 'normal.html').write_text(html.format('<span>type</span>'))
    state = pages / '1.html'
    state.write_text(html.format('<!--empty-->'))
    entry = dict(transitionId='TR-0001', status='pass', comparedTogether=['TR-0001', 'TR-0002'])
    hint, = review_hints(run, [entry])
    assert hint['cells'] == [dict(table=1, column=2, rows=[2])]
    assert hint['evidence'] == p['imagesToInspect']
    assert not list(review_hints(run, [dict(entry, status='finding'), dict(entry, comparedTogether=[])]))
    state.write_text(html.format('<img src="x">'))
    assert not list(review_hints(run, [entry]))
    state.write_text(html.format('').replace('<td>', '<td rowspan="2">', 1))
    assert not list(review_hints(run, [entry]))
    (tmp_path / 'outside.html').write_text(html.format(''))
    p['frozenPages'][1] = '../outside.html'
    queue.write_json(path, p)
    assert not list(review_hints(run, [entry]))

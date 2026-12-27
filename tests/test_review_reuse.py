import json
import subprocess
import sys
from pathlib import Path

from scripts.review_reuse import restore, batches
from scripts.review_queue import write_json, load_json


def prepare(root):
    run = root / 'preview/run'
    write_json(run / 'ux-rules.json', [])
    write_json(run / 'reuse-context.json', 'reviewer-1')
    write_json(run / 'transition-review-ledger.json', {'entries': [
        dict(transitionId=f'TR-000{i}', status='pending') for i in range(1,4)]})
    for i in range(1,4):
        tid = f'TR-000{i}'
        for name in ('base.png', f'{i}.png', f'{i}.html'):
            write_json(root / 'preview/pages' / name, name)
        write_json(run / f'transition-packets/{tid}.json',
                   dict(transitionId=tid, transition={'pageId':'p'}, reviewRules=[],
                        imagesToInspect=['pages/base.png',f'pages/{i}.png'], frozenPages=[f'pages/{i}.html']))
    return run


def test_verified_reuse_and_invalidation(tmp_path, skill_root):
    old = tmp_path / 'previous'
    run = prepare(old)
    for batch in batches(run, 2):
        results = [dict(transitionId=p['transitionId'], imagesInspected=p['imagesToInspect'],
                        ruleResults=[], verdict='pass', findings=[]) for p in batch]
        draft = old / 'results.json'
        write_json(draft, results[::-1])
        subprocess.run([sys.executable, skill_root/'scripts/review_queue.py','submit-batch',draft,
                        '--root',old,'--size','2','--findings-only','--require-issue-key'], check=True)
    for i, (file, mode, n) in enumerate([
        (None,'reviewer-1',3), ('pages/1.png','reviewer-1',1), ('pages/2.html','reviewer-1',1),
        ('pages/base.png','reviewer-1',0), ('run/ux-rules.json','reviewer-1',0), (None,'reviewer-2',0)]):
        new = tmp_path / str(i)
        fresh = prepare(new)
        if file:
            write_json(new / 'preview' / file, ['changed'])
        assert restore(new, [old], mode, 2, True, True) == n
        rows = load_json(fresh / 'transition-review-ledger.json')['entries']
        assert sum(r['status']=='pass' for r in rows) == n
    write_json(run / 'transition-results/TR-0001.json', {})
    fresh = prepare(tmp_path/'bad')
    assert restore(tmp_path/'bad', [old], 'reviewer-1', 2, True, True) == 1


def test_packets_only_include_model_visible_artifacts(tmp_path, skill_root):
    from conftest import tiny_png
    folder = tmp_path/'endpoints/home'
    folder.mkdir(parents=True)
    (folder/'baseline.png').write_bytes(tiny_png())
    (folder/'baseline.html').write_text('private frozen page')
    write_json(folder/'report.json',dict(route='/home', candidates=[], states=[dict(id='baseline', from_=[])]))
    for option in [[],['--images-only']]:
        dest = tmp_path/('images' if option else 'all')
        subprocess.run(['node', skill_root/'tools/states-to-review.js', '--runs',folder.parent,
                        '--out',dest,*option],check=True)
        packet = load_json(next((dest/'preview/run/transition-packets').glob('*.json')))
        assert bool(packet['frozenPages']) == (not option)
        assert bool(list((dest/'preview/pages').glob('*.html'))) == (not option)
        assert len(packet['imagesToInspect']) == 1


def test_pipeline_invalidates_changed_evidence_and_keeps_identical_batch(tmp_path, skill_root):
    from types import SimpleNamespace
    import pytest
    from conftest import tiny_png
    from main import Pipeline, Stop

    (tmp_path/'src').mkdir()
    for route in ('one','two'):
        (tmp_path/'src'/f'{route}.vue').write_text('<template><div/></template>')
    cfg = tmp_path/'config.json'
    write_json(cfg, {'root':'.','base':'http://localhost','pages':{'/one':'src/one.vue','/two':'src/two.vue'}})
    args = SimpleNamespace(command='run',config=cfg,out=tmp_path/'out',node_modules=None,
        legacy=False,skip_llm=False,review_limit=0,review_jobs=1,review_batch_size=4,review_all_rules=False,
        review_images_only=False,review_cache_key='test-1',llm_cmd=None)
    pipe = Pipeline(args)
    write_json(pipe.inv, {'units':[]})
    stages = pipe.runs/'endpoints'
    write_json(stages/'report.json',[])
    for route in ('one','two'):
        slug = stages/route
        write_json(slug/'report.json',dict(route='/'+route, candidates=[], states=[{'id':'baseline'}]))
        (slug/'baseline.png').write_bytes(tiny_png())
        (slug/'baseline.html').write_text('one version')
    with pytest.raises(Stop):
        pipe.step_review()
    work = pipe.review/'preview/run'
    for group in batches(work,4):
        draft = tmp_path/'draft.json'
        write_json(draft,[dict(transitionId=p['transitionId'],verdict='pass',ruleResults=[],findings=[],
            imagesInspected=p['imagesToInspect']) for p in group])
        subprocess.run([sys.executable,skill_root/'scripts/review_queue.py','submit-batch',draft,
                        '--root',pipe.review,'--size','4','--findings-only','--require-issue-key'], check=True)
    pipe.step_review()
    (stages/'one/baseline.html').write_text('changed version')
    with pytest.raises(Stop):
        pipe.step_review()
    assert load_json(pipe.review/'reuse.json') == {'packets':1}
    assert sorted(e['status'] for e in load_json(work/'transition-review-ledger.json')['entries']) == ['pass','pending']
    args.review_images_only = True
    with pytest.raises(Stop):
        pipe.step_review()
    assert load_json(pipe.review/'reuse.json') == {'packets':0}

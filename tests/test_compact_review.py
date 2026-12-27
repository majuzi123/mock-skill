from copy import deepcopy
import sys

import pytest
import main
from scripts.review_queue import present_batch


def packet(i, **changes):
    data = dict(transitionId=str(i), transition={'pageId': 'p'}, reviewRules=['UX-01'],
                imagesToInspect=['base', str(i)], instructions=['read'], cause={'value': i})
    return {**data, **changes}


def test_compact_same_reference_preserves_exceptions():
    packets = [packet(1, requiredOutput=True), packet(2, requiredOutput=1),
               packet(3, requiredOutput=1, instructions=['different'])]
    original = deepcopy(packets)
    view = present_batch(packets, compact=True)
    assert view['imagesToInspect'] == ['base', '1', '2', '3']
    assert view['sharedPacketFields'] == {'reviewRules':['UX-01']}
    assert view['instructionGroups'] == [dict(transitionIds=['1','2'], instructions=['read'])]
    assert view['packets'][2]['instructions'] == ['different']
    assert [p['cause']['value'] for p in view['packets']] == [1,2,3]
    assert packets == original
    assert present_batch(packets)['packets'] == original
    assert present_batch(packets[:1], True) == present_batch(packets[:1])


@pytest.mark.parametrize('other', [packet(2, imagesToInspect=['different','2']),
                                   packet(2, transition={'pageId':'q'})])
def test_compact_rejects_mixed_references(other):
    with pytest.raises(ValueError):
        present_batch([packet(1),other], compact=True)


@pytest.mark.parametrize('flags,size,compact', [
    ([],6,True), (['--no-compact-review'],4,False), (['--compact-review'],6,True),
    (['--compact-review','--review-batch-size','2'],2,True),
    (['--compact-review','--review-batch-size','1'],1,False),
    (['--compact-review','--legacy'],1,False),
])
def test_prompt_and_submission_size(tmp_path, monkeypatch, flags, size, compact):
    monkeypatch.setattr("scripts.page_budget.guarded", lambda: True)
    monkeypatch.setattr(sys,'argv',['main.py','run','--config','cfg','--out',str(tmp_path),*flags])
    def init(self,args):
        self.args = args
        self.review = tmp_path
    monkeypatch.setattr(main.Pipeline,'__init__',init)
    monkeypatch.setattr(main.Pipeline,'run',lambda self:self.review_prompt())
    prompt = main.main()
    assert (' --compact' in prompt) == compact
    assert ('instructionGroups' in prompt) == compact
    if size == 1:
        assert 'next-batch' not in prompt
    else:
        assert prompt.count(f'--size {size}') == 2

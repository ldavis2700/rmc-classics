"""Pure contract tests: no database, .env, network, or server import."""
import importlib.util
from pathlib import Path
import sys
import pytest

spec = importlib.util.spec_from_file_location('score_attempt_identity', Path(__file__).parents[1] / 'score_attempt_identity.py')
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)
KEY = '13f467ed-6c0b-481e-8317-603894d32525'
OTHER = 'bc7abb96-92bc-449f-9d19-d4baf06bb802'

def bind(**overrides):
    args = dict(account_id='fixture-A', request_id=KEY, game_id='chess', won=True, score=1)
    args.update(overrides)
    return m.bind_score_attempt(**args)

@pytest.mark.parametrize('overrides', [dict(game_id='gofish'), dict(won=False), dict(score=2), dict(score=None)])
def test_same_key_cannot_change_payload(overrides):
    assert m.compare_score_attempt(bind(), bind(**overrides)) == 'conflict'

@pytest.mark.parametrize('overrides', [dict(account_id='fixture-B'), dict(request_id=OTHER)])
def test_accounts_and_rounds_are_separate(overrides):
    assert m.compare_score_attempt(bind(), bind(**overrides)) == 'distinct'

@pytest.mark.parametrize('left,right', [(1,1.0), (0,-0.0), (1.25,1.25), (None,None)])
def test_equivalent_float_model_is_stable(left, right):
    assert m.compare_score_attempt(bind(score=left), bind(score=right)) == 'same'

@pytest.mark.parametrize('bad', [True, '1', [], {}, float('nan'), float('inf'), -float('inf'), 10**1000])
def test_invalid_score_is_rejected(bad):
    with pytest.raises(ValueError, match='Invalid score metric'):
        bind(score=bad)

@pytest.mark.parametrize('bad', [None, '', 'x'*36, KEY.upper(), ' '+KEY, KEY+'x', '00000000-0000-0000-0000-000000000000', '13f467ed-6c0b-181e-8317-603894d32525'])
def test_only_canonical_random_uuid_is_accepted(bad):
    with pytest.raises(ValueError, match='Invalid score attempt ID'):
        bind(request_id=bad)

@pytest.mark.parametrize('field,bad', [('account_id',''), ('account_id',' fixture-A'), ('account_id','x'*129), ('account_id',None), ('game_id',''), ('game_id','chess '), ('game_id','x'*65), ('won',1), ('won','true')])
def test_invalid_binding_inputs_are_rejected(field,bad):
    with pytest.raises(ValueError):
        bind(**{field:bad})

def test_account_is_in_digest_and_null_differs_from_zero():
    assert bind().payload_digest != bind(account_id='fixture-B').payload_digest
    assert bind(score=None).payload_digest != bind(score=0).payload_digest
    assert len(bind().payload_digest) == 64

def test_identity_is_immutable_and_comparison_rejects_untyped_records():
    with pytest.raises(AttributeError):
        bind().request_id = OTHER
    with pytest.raises(ValueError):
        m.compare_score_attempt({}, bind())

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


# Synthetic key only. This module does not read .env, provider secrets or the API.
ADMISSION_KEY = bytes(range(32))


def admission(epoch=0, **overrides):
    args = dict(account_id='fixture-A', request_id=KEY, game_id='chess',
                epoch=epoch, signing_key=ADMISSION_KEY)
    args.update(overrides)
    return m.issue_score_admission(**args)


def verify(token, **overrides):
    args = dict(account_id='fixture-A', request_id=KEY, game_id='chess',
                signing_key=ADMISSION_KEY)
    args.update(overrides)
    return m.verify_score_admission(token, **args)


@pytest.mark.parametrize('epoch', [0, 1, 2**63 - 1])
def test_admission_round_trip_returns_original_epoch(epoch):
    assert verify(admission(epoch)) == epoch


@pytest.mark.parametrize('overrides', [dict(account_id='fixture-B'),
    dict(request_id=OTHER), dict(game_id='gofish'), dict(signing_key=b'z'*32)])
def test_admission_cannot_cross_account_round_game_or_key(overrides):
    with pytest.raises(ValueError):
        verify(admission(), **overrides)


def test_client_cannot_refresh_epoch_or_alter_signature():
    token = admission(0)
    signature = token.rsplit('.', 1)[1]
    for forged in ['v1.1.' + signature, token[:-1] + ('0' if token[-1] != '0' else '1')]:
        with pytest.raises(ValueError):
            verify(forged)


@pytest.mark.parametrize('bad', [None, b'v1', '', 'v2.0.'+'0'*64,
    'v1.00.'+'0'*64, 'v1.-1.'+'0'*64, 'v1.1.0.'+'0'*64,
    'v1.9223372036854775808.'+'0'*64, 'v1.0.'+'A'*64,
    'v1.0.'+'0'*63, 'v1.0.'+'0'*65, 'x'*10000])
def test_malformed_admissions_fail_closed(bad):
    with pytest.raises(ValueError):
        verify(bad)


@pytest.mark.parametrize('bad', [True, -1, 1.0, '1', 2**63])
def test_issuance_rejects_noncanonical_or_unstorable_epochs(bad):
    with pytest.raises(ValueError):
        admission(bad)


@pytest.mark.parametrize('bad', [None, 'x'*32, b'x'*31, bytearray(32)])
def test_issuance_and_verification_require_explicit_dedicated_key(bad):
    with pytest.raises(ValueError):
        admission(signing_key=bad)
    with pytest.raises(ValueError):
        verify(admission(), signing_key=bad)


def test_valid_old_admission_stays_expired_after_restart_and_receipt_cleanup():
    spec = importlib.util.spec_from_file_location('admission_recovery_model',
        Path(__file__).parents[2] / 'scripts' / 'model_score_recovery.py')
    model_module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = model_module
    spec.loader.exec_module(model_module)
    model = model_module.EpochRecoveryModel()
    token = admission(0)
    identity = bind()
    verified_epoch = verify(token)
    assert model.commit_admitted(KEY, identity.payload_digest, verified_epoch) == 'committed'
    assert model.commit_admitted(KEY, bind(score=2).payload_digest, verified_epoch) == 'conflict'
    model.materialize((0, KEY))
    model.advance_epoch(1)
    model.collect_expired_materialized_receipts()
    restarted = model_module.EpochRecoveryModel(model.durable)
    # Cryptographic validity does not become authorization in the newer epoch.
    assert verify(token) == 0
    assert restarted.commit_admitted(KEY, identity.payload_digest, verify(token)) == 'expired'
    assert restarted.durable.xp == 5 and not restarted.durable.receipts
    assert len(restarted.durable.events) == 1
    restarted.fence_deletion()
    assert restarted.commit_admitted(KEY, identity.payload_digest, verify(token)) == 'deleted'

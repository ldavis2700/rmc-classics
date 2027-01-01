"""Disposable process-loss probe; no claims about current server integration."""
import importlib.util
import os
from pathlib import Path
import subprocess
import select
import sys
from concurrent.futures import ThreadPoolExecutor
import uuid
import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'probe_score_mongo_recovery.py'
spec = importlib.util.spec_from_file_location('score_mongo_probe', SCRIPT)
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)

@pytest.mark.parametrize('uri,name', [
    ('mongodb://example.com', 'rmc_score_probe_' + 'a'*32),
    (p.URI, 'production'), (p.URI, 'rmc_score_probe_'),
    (p.URI, 'rmc_score_probe_' + 'a'*32 + '/other'),
])
def test_probe_rejects_non_disposable_targets(uri,name):
    with pytest.raises(ValueError):
        p.validate_target(uri,name)

@pytest.fixture
def db():
    uri = os.environ.get('RMC_TEST_MONGO_URL')
    if not uri:
        pytest.skip('Requires disposable CI MongoDB service')
    name = 'rmc_score_probe_' + uuid.uuid4().hex
    p.validate_target(uri,name)
    from pymongo import MongoClient
    client = MongoClient(uri)
    try:
        client.admin.command('ping')
        database = client[name]
        database.accounts.insert_one({'_id':'fixture-A', 'deleting':False, 'xp':0, 'receipts':[]})
        yield database
    finally:
        client.drop_database(name)
        client.close()


def worker(db,phase,strategy='atomic'):
    # A fresh interpreter loses all local state on exit; no credentials forwarded.
    result = subprocess.run([sys.executable, str(SCRIPT), db.name, phase, strategy],
        env={'PATH':os.defpath}, capture_output=True, timeout=20)
    assert result.returncode == (0 if phase == 'complete' else 77), result.stderr.decode()

@pytest.mark.parametrize('phase',['before','after','complete'])
def test_fresh_process_retry_after_interruption_awards_once(db,phase):
    worker(db,phase)
    worker(db,'complete')
    state = db.accounts.find_one({'_id':'fixture-A'})
    assert state['xp'] == 5
    assert state['receipts'] == [{'key':'round-A','digest':'digest-A','award':5}]


def test_separate_write_negative_control_exposes_duplicate_award(db):
    worker(db,'after','naive')
    broken = db.accounts.find_one({'_id':'fixture-A'})
    assert broken['xp'] == 5 and broken['receipts'] == []
    worker(db,'complete','naive')
    assert db.accounts.find_one({'_id':'fixture-A'})['xp'] == 10


def test_concurrent_identical_requests_commit_once_and_conflict_preserves_state(db):
    with ThreadPoolExecutor(max_workers=8) as executor:
        outcomes = list(executor.map(lambda _: p.commit(db.accounts,'fixture-A','round-A','digest-A'), range(16)))
    assert outcomes.count('committed') == 1
    assert outcomes.count('replay') == 15
    before = db.accounts.find_one({'_id':'fixture-A'})
    assert p.commit(db.accounts,'fixture-A','round-A','changed') == 'conflict'
    assert db.accounts.find_one({'_id':'fixture-A'}) == before


def test_deleted_account_is_not_recreated_by_restarted_worker(db):
    worker(db,'after')
    db.accounts.update_one({'_id':'fixture-A'}, {'$set':{'deleting':True}})
    worker(db,'complete')
    assert db.accounts.find_one({'_id':'fixture-A'})['xp'] == 5
    db.accounts.delete_one({'_id':'fixture-A'})
    worker(db,'complete')
    assert db.accounts.count_documents({}) == 0


def event_worker(db, phase, between_read_and_insert=lambda: None, strategy='unsafe_event'):
    child = subprocess.Popen(
        [sys.executable, str(SCRIPT), db.name, phase, strategy],
        env={'PATH': os.defpath}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([child.stdout], [], [], 15)
        assert ready and child.stdout.readline().strip() == 'READY', 'Event worker did not reach barrier'
        between_read_and_insert()
        _, stderr = child.communicate('continue\n', timeout=20)
        assert child.returncode == (77 if phase == 'after' else 0), stderr
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate()


def test_event_identity_deduplicates_replay_without_reawarding_progress(db):
    worker(db, 'complete')
    event_worker(db, 'after')
    event_worker(db, 'complete')
    assert db.events.count_documents({}) == 1
    event = db.events.find_one({})
    assert event['digest'] == 'digest-A' and event['award'] == 5
    assert db.accounts.find_one({'_id': 'fixture-A'})['xp'] == 5


def test_check_then_insert_negative_control_exposes_event_resurrection(db):
    worker(db, 'complete')
    def delete_after_worker_read():
        db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'deleting': True}})
        db.events.delete_many({'account_id': 'fixture-A'})
        db.accounts.delete_one({'_id': 'fixture-A'})
    event_worker(db, 'after', delete_after_worker_read)
    # This assertion detects the known unsafe strategy; it is not acceptance.
    assert db.accounts.count_documents({}) == 0
    assert db.events.count_documents({'account_id': 'fixture-A'}) == 1


def test_embedded_materialization_survives_worker_loss_without_extra_award(db):
    worker(db, 'complete')
    event_worker(db, 'after', strategy='embedded_event')
    event_worker(db, 'complete', strategy='embedded_event')
    account = db.accounts.find_one({'_id': 'fixture-A'})
    assert account['xp'] == 5
    assert account['receipts'] == [{'key': 'round-A', 'digest': 'digest-A', 'award': 5, 'materialized': True}]
    assert db.events.count_documents({}) == 0


@pytest.mark.parametrize('remove_account', [False, True])
def test_embedded_materialization_cannot_pass_deletion_fence(db, remove_account):
    worker(db, 'complete')
    def delete_after_worker_read():
        db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'deleting': True}})
        if remove_account:
            db.accounts.delete_one({'_id': 'fixture-A'})
    event_worker(db, 'after', delete_after_worker_read, strategy='embedded_event')
    assert db.events.count_documents({}) == 0
    account = db.accounts.find_one({'_id': 'fixture-A'})
    if remove_account:
        assert account is None
    else:
        assert account['xp'] == 5
        assert all('materialized' not in receipt for receipt in account['receipts'])


def test_deletion_after_embedded_materialization_removes_all_evidence(db):
    worker(db, 'complete')
    event_worker(db, 'after', strategy='embedded_event')
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'deleting': True}})
    db.accounts.delete_one({'_id': 'fixture-A'})
    worker(db, 'complete')
    assert db.accounts.count_documents({}) == 0
    assert db.events.count_documents({}) == 0



def test_full_receipt_capacity_preserves_replay_conflict_and_progress(db):
    for i in range(4):
        assert p.commit(db.accounts, 'fixture-A', f'round-{i}', f'digest-{i}') == 'committed'
    before = db.accounts.find_one({'_id': 'fixture-A'})
    assert before['xp'] == 20 and len(before['receipts']) == 4
    assert p.commit(db.accounts, 'fixture-A', 'round-4', 'digest-4') == 'capacity'
    assert p.commit(db.accounts, 'fixture-A', 'round-0', 'digest-0') == 'replay'
    assert p.commit(db.accounts, 'fixture-A', 'round-0', 'changed') == 'conflict'
    assert db.accounts.find_one({'_id': 'fixture-A'}) == before


def test_concurrent_distinct_requests_cannot_overfill_receipt_capacity(db):
    with ThreadPoolExecutor(max_workers=8) as executor:
        outcomes = list(executor.map(
            lambda i: p.commit(db.accounts, 'fixture-A', f'round-{i}', f'digest-{i}'),
            range(16)))
    assert outcomes.count('committed') == 4
    assert outcomes.count('capacity') == 12
    before = db.accounts.find_one({'_id': 'fixture-A'})
    assert before['xp'] == 20 and len(before['receipts']) == 4
    assert len({r['key'] for r in before['receipts']}) == 4
    for i, outcome in enumerate(outcomes):
        assert p.commit(db.accounts, 'fixture-A', f'round-{i}', f'digest-{i}') == (
            'replay' if outcome == 'committed' else 'capacity')
    assert db.accounts.find_one({'_id': 'fixture-A'}) == before


def test_receipt_eviction_negative_control_exposes_duplicate_award(db):
    for i in range(4):
        assert p.commit(db.accounts, 'fixture-A', f'round-{i}', f'digest-{i}') == 'committed'
    # Deliberately unsafe retention policy, confined to this disposable fixture.
    # Removing identity evidence makes an old retry look like a new request.
    db.accounts.update_one({'_id': 'fixture-A'}, {'$pop': {'receipts': -1}})
    assert p.commit(db.accounts, 'fixture-A', 'round-0', 'digest-0') == 'committed'
    state = db.accounts.find_one({'_id': 'fixture-A'})
    assert state['xp'] == 25 and len(state['receipts']) == 4
    # This detects an unsafe strategy; it does not approve receipt eviction.


def test_epoch_replay_then_expiry_survives_receipt_removal_and_process_restart(db):
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'acceptance_epoch': 0}})
    event_worker(db, 'after', strategy='epoch')
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round-A', 'digest-A', 0) == 'replay'
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round-A', 'changed', 0) == 'conflict'
    assert p.advance_epoch(db.accounts, 'fixture-A', 0, 1)
    # Deliberately remove receipt evidence in the disposable fixture. This tests
    # rejection without evidence, NOT approval of event/receipt garbage collection.
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'receipts': []}})
    event_worker(db, 'complete', strategy='epoch')
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round-A', 'digest-A', 0) == 'expired'
    state = db.accounts.find_one({'_id': 'fixture-A'})
    assert state['xp'] == 5 and state['receipts'] == [] and state['acceptance_epoch'] == 1


@pytest.mark.parametrize('fence_before_commit', [False, True])
def test_epoch_fence_and_delayed_worker_orderings(db, fence_before_commit):
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'acceptance_epoch': 0}})
    def advance():
        assert p.advance_epoch(db.accounts, 'fixture-A', 0, 1)
    event_worker(db, 'after', advance if fence_before_commit else lambda: None, strategy='epoch')
    if not fence_before_commit:
        advance()
    before = db.accounts.find_one({'_id': 'fixture-A'})
    assert before['xp'] == (0 if fence_before_commit else 5)
    event_worker(db, 'complete', strategy='epoch')
    assert db.accounts.find_one({'_id': 'fixture-A'}) == before


def test_epoch_fence_rejects_rollback_stale_writer_and_deleted_account(db):
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'acceptance_epoch': 0}})
    assert p.advance_epoch(db.accounts, 'fixture-A', 0, 2)
    before = db.accounts.find_one({'_id': 'fixture-A'})
    assert not p.advance_epoch(db.accounts, 'fixture-A', 0, 1)
    with pytest.raises(ValueError):
        p.advance_epoch(db.accounts, 'fixture-A', 2, 1)
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round', 'digest', 3) == 'unissued'
    assert db.accounts.find_one({'_id': 'fixture-A'}) == before
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'deleting': True}})
    assert not p.advance_epoch(db.accounts, 'fixture-A', 2, 3)
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round', 'digest', 2) == 'deleted'
    db.accounts.delete_one({'_id': 'fixture-A'})
    assert not p.advance_epoch(db.accounts, 'fixture-A', 2, 3)
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round', 'digest', 2) == 'deleted'
    assert db.accounts.count_documents({}) == 0


@pytest.mark.parametrize('advance_before_commit', [False, True])
def test_authenticated_admission_composes_with_atomic_epoch_fence(db, advance_before_commit):
    spec = importlib.util.spec_from_file_location('mongo_score_admission',
        Path(__file__).parents[1] / 'score_attempt_identity.py')
    identity = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = identity
    spec.loader.exec_module(identity)
    key = bytes(range(32))  # Disposable test key, never a provider credential.
    round_id = '13f467ed-6c0b-481e-8317-603894d32525'
    token = identity.issue_score_admission('fixture-A', round_id, 'chess', 0, key)
    bound = identity.bind_score_attempt('fixture-A', round_id, 'chess', True, 1)
    verified_epoch = identity.verify_score_admission(token, 'fixture-A', round_id, 'chess', key)
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'acceptance_epoch': 0}})
    if advance_before_commit:
        assert p.advance_epoch(db.accounts, 'fixture-A', 0, 1)
    # The verified value is held across the fence; it is never refreshed from DB.
    assert p.commit_epoch(db.accounts, bound.account_id, bound.request_id,
        bound.payload_digest, verified_epoch) == ('expired' if advance_before_commit else 'committed')
    if not advance_before_commit:
        assert p.advance_epoch(db.accounts, 'fixture-A', 0, 1)
    before = db.accounts.find_one({'_id': 'fixture-A'})
    assert before['xp'] == (0 if advance_before_commit else 5)
    forged = token.replace('v1.0.', 'v1.1.', 1)
    with pytest.raises(ValueError):
        identity.verify_score_admission(forged, 'fixture-A', round_id, 'chess', key)
    assert p.commit_epoch(db.accounts, bound.account_id, bound.request_id,
        bound.payload_digest, identity.verify_score_admission(
            token, 'fixture-A', round_id, 'chess', key)) == 'expired'
    assert db.accounts.find_one({'_id': 'fixture-A'}) == before


@pytest.mark.parametrize('record,epoch,game,status', [
    (None, 0, 'chess', 'missing'),
    ({'round_id':'round-A','game':'chess','epoch':0}, 1, 'chess', 'expired'),
    ({'round_id':'round-A','game':'chess','epoch':1}, 0, 'chess', 'unissued'),
    ({'round_id':'round-A','game':'chess','epoch':0}, 0, 'gofish', 'conflict'),
])
def test_round_recovery_never_mints_missing_or_refreshes_old_admission(db,record,epoch,game,status):
    db.accounts.update_one({'_id':'fixture-A'}, {'$set':{
        'acceptance_epoch':epoch, 'round_admissions':[] if record is None else [record]}})
    before = db.accounts.find_one({'_id':'fixture-A'})
    def forbidden_signer(*args):
        pytest.fail('Rejected admission must never be signed')
    assert p.recover_round_admission(db.accounts,'fixture-A','round-A',game,forbidden_signer) == {'status':status}
    assert db.accounts.find_one({'_id':'fixture-A'}) == before


def test_round_recovery_is_stable_and_delayed_signing_cannot_pass_deletion(db):
    record = {'round_id':'round-A','game':'chess','epoch':0}
    db.accounts.update_one({'_id':'fixture-A'}, {'$set':{
        'acceptance_epoch':0, 'round_admissions':[record]}})
    before = db.accounts.find_one({'_id':'fixture-A'})
    calls = []
    def signer(*args):
        calls.append(args)
        return 'synthetic-token'
    for _ in range(2):
        assert p.recover_round_admission(db.accounts,'fixture-A','round-A','chess',signer) == {
            'status':'ready','token':'synthetic-token'}
    assert calls == [('fixture-A','round-A','chess',0)] * 2
    assert db.accounts.find_one({'_id':'fixture-A'}) == before
    def deletion_during_sign(*args):
        db.accounts.update_one({'_id':'fixture-A'}, {'$set':{'deleting':True}})
        return signer(*args)
    assert p.recover_round_admission(db.accounts,'fixture-A','round-A','chess',deletion_during_sign)['status'] == 'ready'
    # A token prepared from a valid snapshot does not authorize a later write.
    assert p.commit_epoch(db.accounts,'fixture-A','round-A','digest-A',calls[-1][3]) == 'deleted'
    assert p.recover_round_admission(db.accounts,'fixture-A','round-A','chess',signer) == {'status':'deleted'}
    db.accounts.delete_one({'_id':'fixture-A'})
    assert p.recover_round_admission(db.accounts,'fixture-A','round-A','chess',signer) == {'status':'deleted'}
    assert db.accounts.count_documents({}) == 0


@pytest.mark.parametrize('patch,status', [
    ({}, 'missing'),
    ({'acceptance_epoch':True}, 'uninitialized'),
    ({'acceptance_epoch':-1}, 'uninitialized'),
    ({'round_admissions':{}}, 'invalid'),
    ({'round_admissions':[None]}, 'invalid'),
    ({'round_admissions':[{'round_id':'round-A','game':'chess','epoch':True}]}, 'invalid'),
    ({'round_admissions':[{'round_id':'round-A','game':'chess','epoch':0}]*2}, 'invalid'),
])
def test_invalid_round_snapshots_fail_closed_without_signing(patch,status):
    class ReadOnlyCollection:
        def find_one(self, query):
            assert query == {'_id':'fixture-A','deleting':False}
            return {'acceptance_epoch':0, **patch}
    def forbidden_signer(*args):
        pytest.fail('Invalid or missing record must never be signed')
    assert p.recover_round_admission(ReadOnlyCollection(),'fixture-A','round-A','chess',forbidden_signer) == {'status':status}


def test_round_recovery_preserves_original_fields_and_does_not_retry_signer():
    class ReadOnlyCollection:
        def find_one(self, query):
            return {'acceptance_epoch':7, 'round_admissions':[
                {'round_id':'round-A','game':'chess','epoch':7}]}
    calls = []
    def signer(*args):
        calls.append(args)
        return 'fixture-token'
    assert p.recover_round_admission(ReadOnlyCollection(),'fixture-A','round-A','chess',signer) == {
        'status':'ready','token':'fixture-token'}
    assert calls == [('fixture-A','round-A','chess',7)]
    def failed_signer(*args):
        calls.append(args)
        raise RuntimeError('isolated signing failure')
    with pytest.raises(RuntimeError, match='isolated signing failure'):
        p.recover_round_admission(ReadOnlyCollection(),'fixture-A','round-A','chess',failed_signer)
    assert len(calls) == 2


def test_concurrent_authorization_retries_recover_one_server_generated_round(db):
    db.accounts.update_one({'_id':'fixture-A'}, {'$set':{'acceptance_epoch':0,'round_admissions':[]}})
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: p.persist_authorized_round(
            db.accounts,'fixture-A','authorization-A','chess',0), range(16)))
    assert sum(o['status'] == 'created' for o in outcomes) == 1
    assert sum(o['status'] == 'recovered' for o in outcomes) == 15
    record = outcomes[0]['record']
    assert all(o['record'] == record for o in outcomes)
    assert uuid.UUID(record['round_id']).version == 4
    state = db.accounts.find_one({'_id':'fixture-A'})
    assert state['round_admissions'] == [record] and state['xp'] == 0
    # Reconnect with a fresh client after losing the first reply.
    from pymongo import MongoClient
    with MongoClient(p.URI) as client:
        assert p.persist_authorized_round(client[db.name].accounts,
            'fixture-A','authorization-A','chess',0) == {'status':'recovered','record':record}


def test_authorization_cannot_change_game_or_refresh_expired_round(db):
    db.accounts.update_one({'_id':'fixture-A'}, {'$set':{'acceptance_epoch':0,'round_admissions':[]}})
    original = p.persist_authorized_round(db.accounts,'fixture-A','authorization-A','chess',0)['record']
    assert p.persist_authorized_round(db.accounts,'fixture-A','authorization-A','gofish',0) == {'status':'conflict'}
    assert p.advance_epoch(db.accounts,'fixture-A',0,1)
    for requested_epoch in (0,1):
        assert p.persist_authorized_round(db.accounts,'fixture-A','authorization-A','chess',requested_epoch) == {'status':'expired'}
    state = db.accounts.find_one({'_id':'fixture-A'})
    assert state['round_admissions'] == [original] and state['xp'] == 0


def test_authorization_capacity_does_not_evict_and_deletion_does_not_recreate(db):
    db.accounts.update_one({'_id':'fixture-A'}, {'$set':{'acceptance_epoch':0,'round_admissions':[]}})
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda i:p.persist_authorized_round(
            db.accounts,'fixture-A',f'authorization-{i}','chess',0),range(16)))
    assert sum(o['status']=='created' for o in outcomes) == 4
    assert sum(o['status']=='capacity' for o in outcomes) == 12
    before = db.accounts.find_one({'_id':'fixture-A'})
    first = before['round_admissions'][0]
    assert p.persist_authorized_round(db.accounts,'fixture-A',first['authorization_id'],'chess',0)['record'] == first
    assert db.accounts.find_one({'_id':'fixture-A'}) == before
    db.accounts.update_one({'_id':'fixture-A'},{'$set':{'deleting':True}})
    assert p.persist_authorized_round(db.accounts,'fixture-A','new','chess',0) == {'status':'deleted'}
    db.accounts.delete_one({'_id':'fixture-A'})
    assert p.persist_authorized_round(db.accounts,'fixture-A','new','chess',0) == {'status':'deleted'}
    assert db.accounts.count_documents({}) == 0


@pytest.mark.parametrize('field,value', [('account',None),('account',''),
    ('authorization_id','x'*129),('authorization_id',' auth'),('game',{}),
    ('game','x'*65),('expected_epoch',True),('expected_epoch',-1),('expected_epoch',2**63)])
def test_invalid_round_authorization_never_touches_database(field,value):
    args = dict(collection=object(),account='fixture-A',authorization_id='auth',game='chess',expected_epoch=0)
    args[field] = value
    with pytest.raises(ValueError):
        p.persist_authorized_round(**args)


@pytest.mark.parametrize('snapshot,status', [
    (None,'deleted'), ({},'uninitialized'),
    ({'acceptance_epoch':0,'round_admissions':[None]},'invalid'),
    ({'acceptance_epoch':0,'round_admissions':[{'authorization_id':'auth','epoch':True}]},'invalid'),
    ({'acceptance_epoch':1,'round_admissions':[{'authorization_id':'auth','game':'chess','epoch':0}]},'expired'),
    ({'acceptance_epoch':0,'round_admissions':[{'authorization_id':'auth','game':'gofish','epoch':0}]},'conflict'),
])
def test_unsuccessful_issuance_never_relabels_original_record(snapshot,status):
    from types import SimpleNamespace
    from copy import deepcopy
    before = deepcopy(snapshot)
    class UnmatchedCollection:
        def update_one(self, query, update):
            assert query['deleting'] is False and query['acceptance_epoch'] == 0
            assert query['round_admissions']['$not']['$elemMatch'] == {'authorization_id':'auth'}
            assert set(update) == {'$push'}  # No progress award or epoch update.
            return SimpleNamespace(matched_count=0)
        def find_one(self, query):
            return snapshot
    assert p.persist_authorized_round(UnmatchedCollection(),'fixture-A','auth','chess',0) == {'status':status}
    assert snapshot == before


def test_ambiguous_write_recovery_returns_original_round_without_retrying_internally():
    from copy import deepcopy
    from types import SimpleNamespace
    class LostAcknowledgementCollection:
        def __init__(self):
            self.calls = 0
            self.state = {'acceptance_epoch':0,'round_admissions':[]}
        def update_one(self, query, update):
            self.calls += 1
            if self.calls == 1:
                self.state['round_admissions'].append(deepcopy(update['$push']['round_admissions']))
                raise ConnectionError('Synthetic lost acknowledgement after persistence')
            return SimpleNamespace(matched_count=0)
        def find_one(self, query):
            return deepcopy(self.state)
    collection = LostAcknowledgementCollection()
    with pytest.raises(ConnectionError):
        p.persist_authorized_round(collection,'fixture-A','auth','chess',0)
    assert collection.calls == 1
    original = deepcopy(collection.state['round_admissions'][0])
    assert p.persist_authorized_round(collection,'fixture-A','auth','chess',0) == {
        'status':'recovered','record':original}
    assert collection.state['round_admissions'] == [original]


@pytest.mark.parametrize('new_round_before_cleanup', [False, True])
def test_old_retries_racing_expiry_cleanup_preserve_new_epoch_receipt(db, new_round_before_cleanup):
    """Disposable receipt-only probe; not an approved event retention policy."""
    from threading import Barrier
    db.accounts.update_one({'_id': 'fixture-A'}, {'$set': {'acceptance_epoch': 0}})
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round-A', 'digest-A', 0) == 'committed'
    db.accounts.insert_one({'_id': 'fixture-B', 'deleting': False, 'acceptance_epoch': 0,
                            'xp': 83, 'receipts': [{'key': 'unrelated', 'epoch': 0}]})
    unrelated = db.accounts.find_one({'_id': 'fixture-B'})
    barrier = Barrier(17, timeout=15)

    def retry_old():
        barrier.wait()
        return p.commit_epoch(db.accounts, 'fixture-A', 'round-A', 'digest-A', 0)

    def expire_and_collect():
        barrier.wait()
        assert p.advance_epoch(db.accounts, 'fixture-A', 0, 1)
        def new_round():
            assert p.commit_epoch(db.accounts, 'fixture-A', 'round-B', 'digest-B', 1) == 'committed'
        if new_round_before_cleanup:
            new_round()
        # Deliberately remove old receipts only inside this disposable fixture.
        # The durable fence is already acknowledged; the epoch predicate must
        # not remove a concurrently accepted newer receipt.
        result = db.accounts.update_one(
            {'_id': 'fixture-A', 'deleting': False, 'acceptance_epoch': 1},
            {'$pull': {'receipts': {'epoch': {'$lt': 1}}}})
        assert result.matched_count == 1
        if not new_round_before_cleanup:
            new_round()

    with ThreadPoolExecutor(max_workers=17) as pool:
        retries = [pool.submit(retry_old) for _ in range(16)]
        cleanup = pool.submit(expire_and_collect)
        outcomes = [future.result(timeout=25) for future in retries]
        cleanup.result(timeout=25)
    assert set(outcomes) <= {'replay', 'expired'}
    state = db.accounts.find_one({'_id': 'fixture-A'})
    assert state['xp'] == 10 and state['acceptance_epoch'] == 1
    assert state['receipts'] == [{'key': 'round-B', 'digest': 'digest-B', 'award': 5, 'epoch': 1}]
    assert db.accounts.find_one({'_id': 'fixture-B'}) == unrelated
    # Reconnect through a fresh process with the old fixed admission after GC.
    event_worker(db, 'complete', strategy='epoch')
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round-B', 'digest-B', 1) == 'replay'
    assert p.commit_epoch(db.accounts, 'fixture-A', 'round-B', 'changed', 1) == 'conflict'
    assert db.accounts.find_one({'_id': 'fixture-A'}) == state
    assert db.accounts.find_one({'_id': 'fixture-B'}) == unrelated

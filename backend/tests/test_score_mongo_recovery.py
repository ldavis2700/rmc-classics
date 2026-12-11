"""Disposable process-loss probe; no claims about current server integration."""
import importlib.util
import os
from pathlib import Path
import subprocess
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

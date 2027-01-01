"""Authenticated deletion and score writes against CI's disposable MongoDB.

Reuses the HTTP acceptance scenarios without substituting in-memory storage.
Never reads .env or accepts a remote database URI.
"""
import importlib.util
import os
import re
from pymongo import MongoClient
from pathlib import Path
import uuid

import dotenv
import motor.motor_asyncio
import pytest

from test_battle_capacity_http import test_capacity_keeps_identity_and_returns_public_code

from test_password_boundary_http import (
    test_durable_room_binding_collision_and_retry,
    test_durable_room_resolution_requires_current_membership,
    test_durable_room_binding_rejects_noncanonical_identity,
    test_durable_room_binding_concurrent_allocators,
    test_finalization_terminal_decision_controls_awards,
    test_outcome_decision_orders_concurrency_and_unknown_ack,
    test_outcome_decision_rejects_unproven_results,
    test_battle_finalization_rechecks_admission_after_history_read,
    test_durable_admission_remembers_block_after_late_insert,
    test_battle_safety_token_private_retry_stable_and_deleted,
    test_durable_admission_safety_corruption_fails_closed,
    test_durable_move_checks_safety_binding_independently_of_cleanup,
    test_http_block_cancels_durable_battles_before_unblock,
    test_durable_battle_block_fences_admission_and_moves,
    test_battle_http_revision_rejects_stale_or_invalid_moves,
    test_durable_battle_finalization_recovers_partial_awards,
    test_durable_battle_finalization_rejects_unproven_outcomes,
    test_durable_battle_moves_reconstruct_outcome_and_retry,
    test_durable_battle_move_interruption_and_races,
    test_admission_cancellation_fences_inflight_start,
    test_admission_cancellation_recovers_without_releasing_capacity,
    test_admission_http_deletion_retry_and_late_insert_cleanup,
    test_admission_cleanup_resumes_interruption_and_late_insert,
    test_admission_cleanup_checkpoint_conflict_and_corruption,
    test_battle_admission_resumes_partial_capacity_without_new_identity,
    test_battle_admission_recovers_lost_acknowledgment,
    test_battle_admission_deletion_cancels_and_redacts,
    test_battle_admission_concurrent_identity_conflict,
    test_reward_reservation_preserves_capacity_through_award,
    test_reward_reservation_concurrent_admission_is_bounded,
    test_reward_reservation_interruption_is_safe,
    test_reward_reservation_rejects_corrupt_slot,
    test_battle_http_read_requires_membership,
    test_battle_http_rejects_noninteger_columns_without_mutation,
    test_battle_award_preserves_concurrent_account_change,
    test_battle_reward_conflicts_are_bounded,
    test_battle_identity_collision_never_overwrites_room,
    test_battle_rematch_has_distinct_private_completion_identity,
    test_completion_command_executes_one_real_helper_batch,
    test_completion_cleanup_reconciles_without_original_request,
    test_completion_cleanup_failed_batch_retries_without_cursor_advance,
    test_completion_cleanup_new_pass_catches_late_insert_behind_cursor,
    test_completion_cleanup_rejects_invalid_bounds_before_io,
    test_completion_cleanup_empty_and_corrupt_records_are_explicit,
    test_completion_cleanup_preserves_concurrent_participant_changes,
    test_completion_checkpoint_recovers_interrupted_batch,
    test_completion_checkpoint_rejects_stale_writer_after_full_pass,
    test_completion_checkpoint_corruption_does_not_advance,
    test_battle_completion_record_racing_http_deletion_redacts_identity,
    test_battle_completion_cleanup_failure_keeps_http_deletion_retryable,
    test_staged_battle_completion_persists_outcome_and_recovers,
    test_staged_battle_completion_recovers_partial_award_from_storage,
    test_staged_battle_completion_recovery_fails_closed,
    test_staged_battle_reward_receipt_replay_and_identity_conflict,
    test_staged_battle_reward_fails_closed_without_mutation,
    test_staged_battle_reward_deletion_at_write,
    test_staged_battle_reward_two_writers_are_atomic,
    test_staged_battle_reward_unknown_ack_recovers_original_receipt,
    test_staged_battle_reward_preserves_real_http_score_in_both_orders,
    test_staged_battle_reward_bounds_confirmed_conflicts,
    test_staged_battle_reward_rejects_invalid_identity_before_io,
    test_staged_battle_reward_capacity_is_guarded_under_race,
    test_staged_battle_reward_partial_participant_retry_preserves_first_award,
    test_staged_battle_reward_recomputes_changed_badges_and_streak,
    test_iap_purchase_requires_transaction_identity,
    test_iap_distinct_provider_and_store_identity,
    test_iap_webhook_provider_failure_is_retryable_without_writes,
    test_iap_webhook_provider_wait_preserves_deletion_boundary,
    test_block_retry_retains_moderation_audit,
    test_block_retry_recovers_uncertain_writes,
    test_unblock_cancels_inflight_audited_attempt,
    test_score_racing_purchase_preserves_credit,
    test_score_racing_score_claims_daily_reward_and_freeze_once,
    test_score_conflict_retry_is_bounded_without_score_side_effects,
    test_deletion_recovery_state_survives_login_and_refresh,
    test_login_rechecks_account_after_initial_lookup,
    test_session_profile_does_not_return_deleted_account,
    test_moderator_deletion_cleanup_retries_after_audit_failure,
    test_pending_deletion_operator_cannot_access_moderation,
    test_moderator_deletion_pseudonymizes_resolution,
    test_block_write_racing_deletion_cannot_restore_reference,
    test_safety_audit_insert_racing_deletion_preserves_pseudonymous_evidence,
    test_account_deletion_removes_affected_tables_and_preserves_other_players,
    test_account_deletion_cleans_relationships_and_pseudonymizes_audit_records,
    test_deletion_racing_score_never_leaves_personal_event,
    test_deletion_cleanup_can_retry_after_failure_and_blocks_scores,
    test_table_write_racing_deletion_leaves_no_player_reference,
    test_pending_deletion_cannot_create_or_join_table,
    test_friend_writes_racing_deletion_do_not_restore_references,
    test_friend_add_rejects_pending_deletion_without_writes,
    test_friend_add_respects_blocks_before_and_during_writes,
    test_authenticated_friend_retry_after_uncertain_write,
    test_staged_block_audit_materialization_recovers_without_duplicates,
    test_staged_block_audit_rejects_invalid_payload_before_write,
    test_staged_block_audit_rejects_identity_conflict_without_changes,
    test_staged_block_audit_deletion_during_materialization,
)


def drop_disposable_database(uri, db_name):
    """Own cleanup connection: ASGI shutdown may already close the app client."""
    if uri != "mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000":
        raise RuntimeError("Cleanup requires the exact disposable loopback URI")
    if not isinstance(db_name, str) or not re.fullmatch(r"rmc_deletion_test_[0-9a-f]{32}", db_name):
        raise RuntimeError("Cleanup requires a generated test database name")
    with MongoClient(uri, serverSelectionTimeoutMS=5000) as cleanup:
        cleanup.drop_database(db_name)


@pytest.fixture
def server(monkeypatch):
    uri = os.environ.get("RMC_TEST_MONGO_URL")
    if not uri:
        pytest.skip("Requires the disposable CI MongoDB service")
    if uri != "mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000":
        raise RuntimeError("Table deletion tests require the exact disposable loopback MongoDB URI")
    root = Path(__file__).parents[1]
    monkeypatch.syspath_prepend(str(root))
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    db_name = "rmc_deletion_test_" + uuid.uuid4().hex
    mongo = motor.motor_asyncio.AsyncIOMotorClient(uri)
    monkeypatch.setattr(motor.motor_asyncio, "AsyncIOMotorClient", lambda *a, **k: mongo)
    monkeypatch.setenv("MONGO_URL", uri)
    monkeypatch.setenv("DB_NAME", db_name)
    monkeypatch.setenv("JWT_SECRET", "isolated-deletion-test-key-not-a-real-secret")
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    try:
        spec = importlib.util.spec_from_file_location("rmc_deletion_http_" + uuid.uuid4().hex, root / "server.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module
    finally:
        # ASGI shutdown closes the application's client before fixture teardown.
        # A separate bounded connection removes only this generated database.
        try:
            drop_disposable_database(uri, db_name)
        finally:
            mongo.close()



@pytest.mark.parametrize('phase', ['cleanup_committed', 'checkpoint_before', 'checkpoint_committed'])
@pytest.mark.parametrize('journal', ['completion', 'admission'])
def test_completion_cleanup_survives_process_exit(server, phase, journal):
    """Real Mongo survives an exited interpreter; no in-memory substitute."""
    import json
    import subprocess
    import sys

    uri = os.environ['RMC_TEST_MONGO_URL']  # Already restricted by fixture.
    db_name = server.db.name
    db = server.db.client.delegate[db_name]
    cid = str(uuid.uuid4())
    db.users.insert_one({'id': 'survivor', 'xp': 7})
    collection = db['battle_' + ('completions' if journal == 'completion' else 'admissions')]
    collection.insert_one({'_id': cid, 'version': 1,
        'host_id': 'deleted', 'guest_id': 'survivor',
        **({'winner': 'guest'} if journal == 'completion' else {'status': 'admitted'})})
    child = r'''
import asyncio, json, os, re, sys
from motor.motor_asyncio import AsyncIOMotorClient
from battle_completion_recovery import checkpoint_completion_cleanup
from battle_admission import checkpoint_admission_cleanup
uri, name, phase, journal = sys.argv[1:]
assert uri == 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
assert re.fullmatch(r'rmc_deletion_test_[0-9a-f]{32}', name)
async def main():
    client = AsyncIOMotorClient(uri)
    db = client[name]
    class ExitAtWrite:
        def __init__(self, collection): self.collection = collection
        def __getattr__(self, key): return getattr(self.collection, key)
        async def update_one(self, *args, **kwargs):
            if phase != 'checkpoint_before':
                await self.collection.update_one(*args, **kwargs)
            os._exit(73)  # No finally, cached cursor, or graceful shutdown.
    try:
        cleanup = checkpoint_completion_cleanup if journal == 'completion' else checkpoint_admission_cleanup
        collection = db['battle_' + ('completions' if journal == 'completion' else 'admissions')]
        result = await cleanup(
            ExitAtWrite(collection) if phase == 'cleanup_committed' else collection,
            db.users,
            ExitAtWrite(db.cleanup_checkpoints) if phase.startswith('checkpoint_') else db.cleanup_checkpoints,
            limit=1)
        print(json.dumps(result))
    finally:
        client.close()
asyncio.run(main())
'''
    # Deliberately exclude inherited app credentials, .env and provider settings.
    env = {'PATH': os.environ.get('PATH', ''),
           'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
    def invoke(mode):
        return subprocess.run([sys.executable, '-c', child, uri, db_name, mode, journal],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
    interrupted = invoke(phase)
    assert interrupted.returncode == 73, interrupted.stderr
    checkpoint = db.cleanup_checkpoints.find_one({})
    assert checkpoint['revision'] == (1 if phase == 'checkpoint_committed' else 0)
    assert checkpoint['cursor'] is None
    doc = collection.find_one({'_id': cid})
    assert doc['host_id'] is None  # Committed cleanup survives abrupt exit.
    assert doc['guest_id'] == 'survivor'
    if journal == 'admission':
        assert doc['status'] == 'cancelled'
    resumed = invoke('resume')
    assert resumed.returncode == 0, resumed.stderr
    result = json.loads(resumed.stdout)
    assert result['status'] == 'checkpointed' and result['pass_complete']
    assert db.cleanup_checkpoints.find_one({})['revision'] == checkpoint['revision'] + 1
    assert collection.find_one({'_id': cid}) == doc
    assert db.users.find_one({'id': 'survivor'})['xp'] == 7
    assert db.users.count_documents({}) == 1


@pytest.mark.parametrize('phase', ['decision_committed', 'outcome_committed', 'host_committed', 'guest_committed'])
@pytest.mark.parametrize('delete_host', [False, True])
def test_battle_finalization_survives_process_exit(server, phase, delete_host):
    """Abrupt exit after a real committed write, then recover in fresh processes."""
    import json
    import subprocess
    import sys

    uri, name = os.environ['RMC_TEST_MONGO_URL'], server.db.name
    db = server.db.client.delegate[name]
    cid = str(uuid.uuid4())
    reservation = {'version': 1, 'completion_id': cid, 'status': 'reserved'}
    db.users.insert_many([{'id': uid, 'xp': 0, 'battle_reward_receipts': {cid: reservation}}
                          for uid in ('host', 'guest')])
    db.battle_admissions.insert_one({'_id': cid, 'version': 1, 'host_id': 'host',
                                    'guest_id': 'guest', 'status': 'admitted'})
    history = {'_id': cid, 'version': 1, 'moves': [0, 1, 0, 1, 0, 1, 0]}
    db.battle_game_states.insert_one(history.copy())
    child = r'''
import asyncio, json, os, re, sys
import dotenv
dotenv.load_dotenv = lambda *a, **k: False
from motor.motor_asyncio import AsyncIOMotorClient
from battle_game_state import finalize_battle
from server import calculate_battle_reward, block_user
uri, name, cid, phase = sys.argv[1:]
assert uri == 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
assert re.fullmatch(r'rmc_deletion_test_[0-9a-f]{32}', name)
async def main():
    client = AsyncIOMotorClient(uri)
    db = client[name]
    class Decisions:
        def __getattr__(self, key): return getattr(db.battle_outcome_decisions, key)
        async def insert_one(self, document):
            result = await db.battle_outcome_decisions.insert_one(document)
            if phase == 'decision_committed':
                await block_user('guest', await db.users.find_one({'id': 'host'}))
                os._exit(73)
            return result
    class Outcomes:
        def __getattr__(self, key): return getattr(db.battle_completions, key)
        async def insert_one(self, document):
            result = await db.battle_completions.insert_one(document)
            if phase == 'outcome_committed': os._exit(73)
            return result
    class Users:
        def __getattr__(self, key): return getattr(db.users, key)
        async def update_one(self, query, update, *a, **k):
            result = await db.users.update_one(query, update, *a, **k)
            if 'xp' in update.get('$set', {}) and phase == query.get('id', '') + '_committed':
                os._exit(73)  # No finally or graceful shutdown after committed award.
            return result
    try:
        result = await finalize_battle(db.battle_game_states, db.battle_admissions,
            Outcomes(), Users(), cid, 'guest', calculate_battle_reward, receipt_limit=1, decisions=Decisions())
        print(json.dumps(result))
    finally:
        client.close()
asyncio.run(main())
'''
    # Only disposable synthetic connection/configuration enters the interpreter.
    env = {'PATH': os.environ.get('PATH', ''),
           'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
           'MONGO_URL': uri, 'DB_NAME': name,
           'JWT_SECRET': 'isolated-process-exit-test-not-a-real-secret'}
    def invoke(mode):
        return subprocess.run([sys.executable, '-c', child, uri, name, cid, mode],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
    exited = invoke(phase)
    assert exited.returncode == 73, exited.stderr
    if phase == 'decision_committed':
        assert db.battle_completions.find_one({'_id': cid}) is None
        assert db.battle_outcome_decisions.find_one({'_id': cid})['status'] == 'completed'
    else:
        assert db.battle_completions.find_one({'_id': cid})['winner'] == 'host'
    assert db.users.find_one({'id': 'host'})['xp'] == (0 if phase in ('decision_committed', 'outcome_committed') else 30)
    assert db.users.find_one({'id': 'guest'})['xp'] == (5 if phase == 'guest_committed' else 0)
    if delete_host:
        # Model already-completed deletion between processes. Actual deletion
        # route/races are covered by the imported HTTP acceptance scenarios.
        db.users.delete_one({'id': 'host'})
        db.battle_completions.update_one({'_id': cid}, {'$set': {'host_id': None}})
        db.battle_admissions.update_one({'_id': cid}, {'$set': {'host_id': None, 'status': 'cancelled'}})
    resumed = invoke('resume')
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)['status'] == 'resolved'
    guest = db.users.find_one({'id': 'guest'})
    assert guest['xp'] == 5 and guest['total_plays'] == 1
    assert guest['battle_reward_receipts'][cid]['won'] is False
    host = db.users.find_one({'id': 'host'})
    if delete_host:
        assert host is None
        assert db.battle_completions.find_one({'_id': cid})['host_id'] is None
    else:
        assert host['xp'] == 30 and host['total_plays'] == 1 and host['total_wins'] == 1
        assert host['battle_reward_receipts'][cid]['won'] is True
    replayed = invoke('resume')
    assert replayed.returncode == 0, replayed.stderr
    assert json.loads(replayed.stdout)['status'] == 'resolved'
    assert db.users.find_one({'id': 'host'}) == host
    assert db.users.find_one({'id': 'guest'}) == guest
    assert db.battle_completions.count_documents({}) == 1
    assert db.battle_game_states.find_one({'_id': cid}) == history


@pytest.mark.parametrize('role', ['host', 'guest'])
def test_admission_safety_binding_survives_process_exit(server, role):
    """No finally executes after late insert; a fresh process must fence replay."""
    import json
    import subprocess
    import sys
    uri, name = os.environ['RMC_TEST_MONGO_URL'], server.db.name
    db = server.db.client.delegate[name]
    cid = str(uuid.uuid4())
    db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
    child = r'''
import asyncio, json, os, re, sys
import dotenv
dotenv.load_dotenv = lambda *a, **k: False
import server
from battle_admission import admit_battle
uri, name, cid, role, mode = sys.argv[1:]
assert uri == 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
assert re.fullmatch(r'rmc_deletion_test_[0-9a-f]{32}', name)
async def main():
    db = server.db
    other = 'guest' if role == 'host' else 'host'
    class Admissions:
        def __getattr__(self, key): return getattr(db.battle_admissions, key)
        async def insert_one(self, document):
            await server.block_user(other, await db.users.find_one({'id': role}))
            await server.unblock_user(other, await db.users.find_one({'id': role}))
            await db.battle_admissions.insert_one(document)
            os._exit(73)
    result = await admit_battle(Admissions() if mode == 'crash' else db.battle_admissions,
        db.users, cid, 'host', 'guest', receipt_limit=1)
    print(json.dumps(result))
asyncio.run(main())
'''
    env = {'PATH': os.environ.get('PATH', ''),
           'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
           'MONGO_URL': uri, 'DB_NAME': name,
           'JWT_SECRET': 'isolated-process-exit-test-not-a-real-secret'}
    def invoke(mode):
        return subprocess.run([sys.executable, '-c', child, uri, name, cid, role, mode],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
    crashed = invoke('crash')
    assert crashed.returncode == 73, crashed.stderr
    assert db.battle_admissions.find_one({'_id': cid})['status'] == 'admitting'
    for expected in ('blocked', 'cancelled'):
        resumed = invoke('resume')
        assert resumed.returncode == 0, resumed.stderr
        assert json.loads(resumed.stdout)['status'] == expected
    assert db.battle_admissions.find_one({'_id': cid})['status'] == 'cancelled'
    assert db.users.count_documents({'battle_reward_receipts': {'$exists': True}}) == 0
    assert db.users.count_documents({'xp': 0}) == 2
    assert db.battle_completions.count_documents({}) == 0


@pytest.mark.parametrize('first', ['cancelled', 'completed'])
def test_outcome_decision_survives_process_exit(server, first):
    import json
    import subprocess
    import sys
    uri, name = os.environ['RMC_TEST_MONGO_URL'], server.db.name
    cid = str(uuid.uuid4())
    child = r'''
import asyncio, json, os, re, sys
from motor.motor_asyncio import AsyncIOMotorClient
from battle_outcome_decision import cancel_outcome, commit_outcome
uri, name, cid, status, mode = sys.argv[1:]
assert uri == 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
assert re.fullmatch(r'rmc_deletion_test_[0-9a-f]{32}', name)
async def main():
    client = AsyncIOMotorClient(uri)
    c = client[name].battle_outcome_decisions
    class Interrupted:
        def __getattr__(self, key): return getattr(c, key)
        async def insert_one(self, document):
            await c.insert_one(document)
            os._exit(73)
    selected = Interrupted() if mode == 'crash' else c
    try:
        result = await cancel_outcome(selected, cid) if status == 'cancelled' else await commit_outcome(selected, cid, [0,1,0,1,0,1,0])
        print(json.dumps(result))
    finally:
        client.close()
asyncio.run(main())
'''
    env = {'PATH': os.environ.get('PATH', ''), 'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
    def invoke(status, mode):
        return subprocess.run([sys.executable, '-c', child, uri, name, cid, status, mode],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
    crashed = invoke(first, 'crash')
    assert crashed.returncode == 73, crashed.stderr
    c = server.db.client.delegate[name].battle_outcome_decisions
    saved = c.find_one({'_id': cid})
    for status in ('cancelled', 'completed', first):
        recovered = invoke(status, 'recover')
        assert recovered.returncode == 0, recovered.stderr
        assert json.loads(recovered.stdout)['status'] == first
        assert c.find_one({'_id': cid}) == saved
    assert c.count_documents({}) == 1


@pytest.mark.parametrize('gate', ['active', 'unadmitted', 'cancelled', 'deleted', 'token_changed'])
@pytest.mark.parametrize('reader', ['host', 'guest'])
def test_room_binding_survives_process_exit(server, gate, reader):
    """Commit the code binding, exit without finally, then recover in new processes."""
    import json
    import subprocess
    import sys
    from battle_admission import safety_token_key

    uri, name = os.environ['RMC_TEST_MONGO_URL'], server.db.name
    db = server.db.client.delegate[name]
    cid = 'abcdef00-0000-4000-8000-000000000001'
    code = 'ABCDEF'
    db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
    if gate != 'unadmitted':
        db.battle_admissions.insert_one({'_id': cid, 'version': 1,
            'host_id': 'host', 'guest_id': 'guest', 'status': 'admitted'})
    child = r'''
import asyncio, json, os, re, sys
from motor.motor_asyncio import AsyncIOMotorClient
from battle_room_identity import bind_battle_room, resolve_battle_room
uri, name, cid, reader, mode = sys.argv[1:]
assert uri == 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
assert re.fullmatch(r'rmc_deletion_test_[0-9a-f]{32}', name)
async def main():
    client = AsyncIOMotorClient(uri)
    db = client[name]
    class Interrupted:
        async def insert_one(self, document):
            await db.battle_room_bindings.insert_one(document)
            os._exit(73)  # No return, acknowledgment, finally or graceful shutdown.
    try:
        if mode == 'crash':
            await bind_battle_room(Interrupted(), cid)
            raise AssertionError('Expected abrupt exit')
        bound = await bind_battle_room(db.battle_room_bindings, cid)
        competing = 'abcdef00-0000-4000-8000-000000000002'
        collision = await bind_battle_room(db.battle_room_bindings, competing)
        resolved = await resolve_battle_room(db.battle_room_bindings,
            db.battle_admissions, db.users, bound['room_id'], reader)
        print(json.dumps({'bound': bound, 'collision': collision, 'resolved': resolved}))
    finally:
        client.close()
asyncio.run(main())
'''
    # Exact disposable URI/name guards above; no inherited credentials or .env.
    env = {'PATH': os.environ.get('PATH', ''),
           'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
    def invoke(mode):
        return subprocess.run([sys.executable, '-c', child, uri, name, cid, reader, mode],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
    crashed = invoke('crash')
    assert crashed.returncode == 73, crashed.stderr
    saved = db.battle_room_bindings.find_one({'_id': code})
    assert saved == {'_id': code, 'version': 1, 'completion_id': cid}
    if gate == 'cancelled':
        db.battle_admissions.update_one({'_id': cid}, {'$set': {'status': 'cancelled'}})
    elif gate == 'deleted':
        # Completed deletion fixture; actual deletion route races are covered above.
        db.users.delete_one({'id': 'host'})
        db.battle_admissions.update_one({'_id': cid}, {'$set': {'host_id': None, 'status': 'cancelled'}})
    elif gate == 'token_changed':
        # Represents a block followed by unblock; old admission must stay invalid.
        db.users.update_one({'id': 'host'}, {'$set': {
            'battle_safety_tokens': {safety_token_key('guest'): str(uuid.uuid4())}}})
    users_before = list(db.users.find({}).sort('id', 1))
    for _ in range(2):
        resumed = invoke('resume')
        assert resumed.returncode == 0, resumed.stderr
        result = json.loads(resumed.stdout)
        assert result['bound'] == {'status': 'bound', 'room_id': code, 'replayed': True}
        assert result['collision'] == {'status': 'collision'}
        assert result['resolved'] == ({'status': 'resolved', 'completion_id': cid}
                                      if gate == 'active' else {'status': 'unavailable'})
        assert db.battle_room_bindings.find_one({'_id': code}) == saved
        assert db.battle_room_bindings.count_documents({}) == 1
        assert list(db.users.find({}).sort('id', 1)) == users_before
        assert db.battle_completions.count_documents({}) == 0
        assert db.battle_game_states.count_documents({}) == 0

from test_battle_bound_admission import (
    test_bound_admission_recovers_same_identity,
    test_bound_admission_failures_preserve_identity,
    test_bound_admission_concurrent_start,
)

from test_battle_waiting_room import (
    test_waiting_room_recovery_and_cancellation,
    test_waiting_room_identity_is_not_reassigned,
    test_waiting_cancellation_does_not_retain_deleted_host,
)

from test_password_boundary_http import test_http_deletion_redacts_waiting_room_ownership
from test_battle_waiting_room import test_waiting_cleanup_is_bounded_and_resumes


@pytest.mark.parametrize('phase,gate', [
    ('waiting_insert', 'active'), ('waiting_insert', 'deleted'),
    ('waiting_insert', 'pending'), ('waiting_insert', 'cancelled'),
    ('cancel_insert', 'active'), ('cleanup_update', 'deleted'),
    ('cleanup_update', 'pending'),
])
def test_waiting_room_survives_process_exit(server, phase, gate):
    """No finally after committed ownership/cancellation/redaction; recover twice."""
    import json
    import subprocess
    import sys

    uri, name = os.environ['RMC_TEST_MONGO_URL'], server.db.name
    db = server.db.client.delegate[name]
    cid = 'abcdef00-0000-4000-8000-000000000001'
    db.users.insert_one({'id': 'host', 'xp': 0})
    child = r'''
import asyncio, json, os, re, sys
from motor.motor_asyncio import AsyncIOMotorClient
from battle_room_identity import bind_battle_room
from battle_waiting_room import create_waiting_room, cancel_waiting_room, reconcile_waiting_hosts
uri, name, cid, phase, gate, mode = sys.argv[1:]
assert uri == 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
assert re.fullmatch(r'rmc_deletion_test_[0-9a-f]{32}', name)
async def main():
    client = AsyncIOMotorClient(uri)
    db = client[name]
    rooms = db.battle_waiting_rooms
    class Interrupted:
        def __getattr__(self, key): return getattr(rooms, key)
        async def insert_one(self, document):
            await rooms.insert_one(document)
            os._exit(73)
        async def update_one(self, query, change):
            await rooms.update_one(query, change)
            os._exit(73)
    try:
        if mode == 'crash':
            await bind_battle_room(db.battle_room_bindings, cid)
            if phase == 'waiting_insert':
                await create_waiting_room(db.battle_room_bindings, Interrupted(), db.users, cid, 'host')
            elif phase == 'cancel_insert':
                await cancel_waiting_room(Interrupted(), db.users, cid, 'host')
            else:
                await create_waiting_room(db.battle_room_bindings, rooms, db.users, cid, 'host')
                if gate == 'deleted': await db.users.delete_one({'id': 'host'})
                else: await db.users.update_one({'id': 'host'}, {'$set': {'account_deletion_pending': True}})
                await reconcile_waiting_hosts(Interrupted(), db.users, limit=1)
            raise AssertionError('Expected abrupt exit')
        cleanup = await reconcile_waiting_hosts(rooms, db.users, limit=1)
        replay = await create_waiting_room(db.battle_room_bindings, rooms, db.users, cid, 'host')
        print(json.dumps({'cleanup': cleanup, 'replay': replay}))
    finally:
        client.close()
asyncio.run(main())
'''
    env = {'PATH': os.environ.get('PATH', ''),
           'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
    def invoke(mode):
        return subprocess.run([sys.executable, '-c', child, uri, name, cid, phase, gate, mode],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
    crashed = invoke('crash')
    assert crashed.returncode == 73, crashed.stderr
    saved = db.battle_room_bindings.find_one({'_id': 'ABCDEF'})
    assert saved == {'_id': 'ABCDEF', 'version': 1, 'completion_id': cid}
    room = db.battle_waiting_rooms.find_one({'_id': cid})
    assert room == {'_id': cid, 'version': 1,
        'host_id': None if phase == 'cleanup_update' else 'host',
        'status': 'waiting' if phase == 'waiting_insert' else 'cancelled'}
    if phase == 'waiting_insert':
        if gate == 'deleted': db.users.delete_one({'id': 'host'})
        elif gate == 'pending': db.users.update_one({'id': 'host'}, {'$set': {'account_deletion_pending': True}})
        elif gate == 'cancelled': db.battle_waiting_rooms.update_one({'_id': cid}, {'$set': {'status': 'cancelled'}})
    users_before = list(db.users.find({}))
    for _ in range(2):
        resumed = invoke('resume')
        assert resumed.returncode == 0, resumed.stderr
        result = json.loads(resumed.stdout)
        assert result['cleanup'] == {'checked': 1, 'invalid': 0, 'next_cursor': None, 'pass_complete': True}
        inactive = gate in ('deleted', 'pending')
        expected = 'inactive' if inactive else 'cancelled' if phase == 'cancel_insert' or gate == 'cancelled' else 'waiting'
        assert result['replay'] == ({'status': 'waiting', 'room_id': 'ABCDEF'} if expected == 'waiting' else {'status': expected})
        assert db.battle_waiting_rooms.find_one({'_id': cid}) == {'_id': cid, 'version': 1,
            'host_id': None if inactive else 'host', 'status': 'waiting' if expected == 'waiting' else 'cancelled'}
        assert db.battle_room_bindings.find_one({'_id': 'ABCDEF'}) == saved
        assert db.battle_room_bindings.count_documents({}) == db.battle_waiting_rooms.count_documents({}) == 1
        assert list(db.users.find({})) == users_before
        assert db.battle_admissions.count_documents({}) == db.battle_completions.count_documents({}) == 0

from test_battle_waiting_room import test_waiting_join_selects_one_durable_pair

from test_battle_room_controller import test_room_controller_reconnect_and_move


from test_password_boundary_http import test_recovery_router_authenticated_boundary

from test_password_boundary_http import test_recovery_http_completion_is_private_and_idempotent

from test_password_boundary_http import test_recovery_http_waiting_cancellation_and_claim_recovery


@pytest.mark.parametrize('phase', ['claim', 'admission'])
@pytest.mark.parametrize('gate', ['active', 'blocked', 'pending', 'deleted'])
def test_waiting_claim_recovers_after_process_exit(server, phase, gate):
    """Kill after a committed claim/admission insert; retry in two fresh workers."""
    import json
    import subprocess
    import sys

    uri, name = os.environ['RMC_TEST_MONGO_URL'], server.db.name
    db = server.db.client.delegate[name]
    cid = 'abcdef00-0000-4000-8000-000000000001'
    db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest', 'stranger')])
    child = r'''
import asyncio, json, os, re, sys
from motor.motor_asyncio import AsyncIOMotorClient
from battle_waiting_room import create_waiting_room, join_waiting_room, cancel_waiting_room
uri, name, cid, phase, mode = sys.argv[1:]
assert uri == 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
assert re.fullmatch(r'rmc_deletion_test_[0-9a-f]{32}', name)
async def main():
    client = AsyncIOMotorClient(uri)
    db = client[name]
    class Interrupted:
        def __init__(self, collection): self.collection = collection
        def __getattr__(self, key): return getattr(self.collection, key)
        async def update_one(self, query, change):
            result = await self.collection.update_one(query, change)
            assert result.modified_count == 1
            os._exit(73)
        async def insert_one(self, document):
            await self.collection.insert_one(document)
            os._exit(73)
    try:
        rooms, admissions = db.battle_waiting_rooms, db.battle_admissions
        if mode == 'crash':
            assert (await create_waiting_room(db.battle_room_bindings, rooms, db.users, cid, 'host'))['status'] == 'waiting'
            if phase == 'claim': rooms = Interrupted(rooms)
            else: admissions = Interrupted(admissions)
        result = await join_waiting_room(db.battle_room_bindings, rooms, admissions,
            db.users, 'abcdef', 'guest', receipt_limit=2)
        if mode == 'crash': raise AssertionError('Expected abrupt exit')
        if result['status'] == 'admitted':
            # Pre-guest cancellation cannot reopen or erase a recovered game.
            assert (await cancel_waiting_room(rooms, db.users, cid, 'host'))['status'] == 'claimed'
            replaced = await join_waiting_room(db.battle_room_bindings, rooms, admissions,
                db.users, 'abcdef', 'stranger', receipt_limit=2)
            assert replaced['status'] != 'admitted'
        print(json.dumps(result))
    finally:
        client.close()
asyncio.run(main())
'''
    env = {'PATH': os.environ.get('PATH', ''),
           'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
    def invoke(mode):
        return subprocess.run([sys.executable, '-c', child, uri, name, cid, phase, mode],
            env=env, cwd=Path(__file__).parent, capture_output=True, text=True, timeout=30)
    crashed = invoke('crash')
    assert crashed.returncode == 73, crashed.stderr
    binding = {'_id': 'ABCDEF', 'version': 1, 'completion_id': cid}
    room = {'_id': cid, 'version': 1, 'host_id': 'host', 'status': 'claimed'}
    assert db.battle_room_bindings.find_one({'_id': 'ABCDEF'}) == binding
    assert db.battle_waiting_rooms.find_one({'_id': cid}) == room
    saved = db.battle_admissions.find_one({'_id': cid})
    if phase == 'claim': assert saved is None
    else:
        assert saved['status'] == 'admitting'
        assert saved['host_id'] == 'host' and saved['guest_id'] == 'guest'
    if gate == 'blocked': db.users.update_one({'id': 'host'}, {'$set': {'blocked_user_ids': ['guest']}})
    elif gate == 'pending': db.users.update_one({'id': 'host'}, {'$set': {'account_deletion_pending': True}})
    elif gate == 'deleted': db.users.delete_one({'id': 'host'})
    users_before = list(db.users.find({}).sort('id', 1))
    for attempt in range(2):
        resumed = invoke('resume')
        assert resumed.returncode == 0, resumed.stderr
        result = json.loads(resumed.stdout)
        assert result['status'] == ('admitted' if gate == 'active' else 'unavailable')
        if gate == 'active':
            assert result['room_id'] == 'ABCDEF'
            admission = db.battle_admissions.find_one({'_id': cid})
            assert admission['status'] == 'admitted'
            assert admission['host_id'] == 'host' and admission['guest_id'] == 'guest'
            if attempt == 0:
                saved = admission
                users_before = list(db.users.find({}).sort('id', 1))
        assert db.battle_admissions.find_one({'_id': cid}) == saved
        assert list(db.users.find({}).sort('id', 1)) == users_before
        assert db.battle_room_bindings.find_one({'_id': 'ABCDEF'}) == binding
        assert db.battle_waiting_rooms.find_one({'_id': cid}) == room
        assert db.battle_room_bindings.count_documents({}) == db.battle_waiting_rooms.count_documents({}) == 1
        assert db.battle_completions.count_documents({}) == db.battle_game_states.count_documents({}) == 0
        assert all(user['xp'] == 0 for user in users_before)

from test_password_boundary_http import test_server_owned_game_identity_allocation

from test_password_boundary_http import test_recovery_http_create_retry_and_private_journal

from test_password_boundary_http import test_recovery_http_host_waiting_reconnect

from test_password_boundary_http import test_recovery_http_durable_rematch_consent

from test_password_boundary_http import test_recovery_create_request_retirement_proof

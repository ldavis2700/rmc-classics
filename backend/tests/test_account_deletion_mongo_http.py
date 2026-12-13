"""Authenticated deletion and score writes against CI's disposable MongoDB.

Reuses the HTTP acceptance scenarios without substituting in-memory storage.
Never reads .env or accepts a remote database URI.
"""
import importlib.util
import os
from pathlib import Path
import uuid

import dotenv
import motor.motor_asyncio
import pytest

from test_password_boundary_http import (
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
        # The test's asyncio.run loop has closed. Use the same client's synchronous
        # delegate to remove only this fixture's generated database, then close.
        try:
            mongo.delegate.drop_database(db_name)
        finally:
            mongo.close()


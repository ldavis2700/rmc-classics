"""Fail-closed transaction environment policy; no providers or database."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "rmc_iap_environment", Path(__file__).parents[1] / "iap_environment.py"
)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)


@pytest.mark.parametrize("value", [None, "", "production", "sandbox", " PRODUCTION", "SANDBOX ", True, False, 0, 1, [], {}])
def test_invalid_runtime_or_webhook_marker_never_authorizes(value):
    assert policy.normalize_environment(value) is None
    assert not policy.permits_environment(value, value)
    for environment in ("SANDBOX", "PRODUCTION"):
        assert not policy.permits_environment(value, environment)
        assert not policy.permits_environment(environment, value)
        assert policy.select_subscriber_transaction_ids([
            {"id": "synthetic", "is_sandbox": environment == "SANDBOX"}
        ], value) == []


@pytest.mark.parametrize("runtime,transaction,allowed", [
    ("SANDBOX", "SANDBOX", True), ("PRODUCTION", "PRODUCTION", True),
    ("SANDBOX", "PRODUCTION", False), ("PRODUCTION", "SANDBOX", False),
])
def test_webhook_and_subscriber_decisions_agree(runtime, transaction, allowed):
    marker = transaction == "SANDBOX"
    assert policy.subscriber_environment(marker) == transaction
    assert policy.permits_environment(runtime, transaction) is allowed
    assert policy.select_subscriber_transaction_ids([
        {"id": "synthetic", "is_sandbox": marker}
    ], runtime) == (["synthetic"] if allowed else [])


@pytest.mark.parametrize("marker", [None, "", "true", "false", "SANDBOX", "PRODUCTION", 0, 1, 0.0, 1.0, [], {}])
def test_subscriber_markers_do_not_use_truthiness(marker):
    assert policy.subscriber_environment(marker) is None
    for runtime in ("SANDBOX", "PRODUCTION"):
        assert policy.select_subscriber_transaction_ids([
            {"id": "synthetic", "is_sandbox": marker}
        ], runtime) == []


@pytest.mark.parametrize("runtime,expected", [
    ("SANDBOX", ["sandbox-1", "sandbox-2"]),
    ("PRODUCTION", ["production-1"]),
])
def test_mixed_history_selection_is_ordered_deduplicated_and_read_only(runtime, expected):
    entries = [
        {"id": "sandbox-1", "is_sandbox": True},
        {"id": "production-1", "is_sandbox": False},
        {"id": "sandbox-2", "is_sandbox": True},
        {"id": "sandbox-1", "is_sandbox": True},
        {"id": "missing-marker"}, {"is_sandbox": True},
        {"id": None, "is_sandbox": False}, {"id": 1, "is_sandbox": True},
        {"id": " ", "is_sandbox": False}, None, [], "invalid",
    ]
    original = deepcopy(entries)
    assert policy.select_subscriber_transaction_ids(entries, runtime) == expected
    assert entries == original
    # Repeated selection cannot consume or mark transactions as processed.
    assert policy.select_subscriber_transaction_ids(entries, runtime) == expected


@pytest.mark.parametrize("entries", [None, {}, "invalid", True, 1])
def test_invalid_history_does_not_authorize(entries):
    assert policy.select_subscriber_transaction_ids(entries, "PRODUCTION") == []


def test_rejected_entry_does_not_reserve_matching_transaction_id():
    entries = [
        {"id": "shared-id", "is_sandbox": True},
        {"id": "shared-id"},
        {"id": "shared-id", "is_sandbox": False},
    ]
    assert policy.select_subscriber_transaction_ids(entries, "PRODUCTION") == ["shared-id"]

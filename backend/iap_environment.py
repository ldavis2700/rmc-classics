"""Pure purchase-environment policy, staged for coordinated route integration.

No defaults, environment-variable reads, network calls or transaction claims.
The caller must supply the verified runtime environment for each decision.
This module alone does not enable filtering in the current API routes.
"""


def normalize_environment(value: object) -> str | None:
    """Accept only the exact RevenueCat webhook/runtime environment names."""
    if type(value) is str and value in ("SANDBOX", "PRODUCTION"):
        return value
    return None


def subscriber_environment(is_sandbox: object) -> str | None:
    """REST subscriber markers must be actual booleans, never truthy values."""
    if type(is_sandbox) is not bool:
        return None
    return "SANDBOX" if is_sandbox else "PRODUCTION"


def permits_environment(runtime: object, transaction: object) -> bool:
    """Unknown runtime or transaction markers cannot authorize a purchase."""
    expected = normalize_environment(runtime)
    actual = normalize_environment(transaction)
    return expected is not None and actual is not None and expected == actual


def select_subscriber_transaction_ids(entries: object, runtime: object) -> list[str]:
    """Select matching non-subscription IDs without mutating provider history.

    Selection is transaction-scoped: a customer may have both environments.
    Malformed entries and missing markers are excluded, not claimed/processed.
    Cross-route atomic deduplication remains the fulfillment helper's job.
    """
    if normalize_environment(runtime) is None or not isinstance(entries, list):
        return []
    selected = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        transaction_id = entry.get("id")
        if type(transaction_id) is not str or not transaction_id.strip():
            continue
        if not permits_environment(runtime, subscriber_environment(entry.get("is_sandbox"))):
            continue
        if transaction_id not in seen:
            seen.add(transaction_id)
            selected.append(transaction_id)
    return selected

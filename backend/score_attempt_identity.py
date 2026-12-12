"""Staged score-attempt identity; NOT imported by the live submit route.

This binds a UUID to an authenticated account and a normalized score payload.
It performs no storage, mutation, replay, user authentication or game validation.
The staged admission MAC authenticates account/round/game/epoch claims only.
Atomic receipt/progress persistence and deletion fencing are separate gates.
"""
from dataclasses import dataclass
import hashlib
import json
import math
from uuid import UUID


@dataclass(frozen=True)
class ScoreAttemptIdentity:
    account_id: str
    request_id: str
    payload_digest: str


def bind_score_attempt(account_id, request_id, game_id, won=False, score=None):
    """Bind server-authenticated identity to an already game-validated payload.

    Bounds are input validation, not a deduplication retention policy. Never
    accept account_id from the request body or log returned account identifiers.
    """
    if type(account_id) is not str or not account_id or len(account_id) > 128:
        raise ValueError("Invalid account identity")
    if account_id.strip() != account_id:
        raise ValueError("Invalid account identity")
    if type(request_id) is not str or len(request_id) != 36:
        raise ValueError("Invalid score attempt ID")
    try:
        parsed = UUID(request_id)
    except (ValueError, AttributeError):
        raise ValueError("Invalid score attempt ID") from None
    if parsed.version != 4 or str(parsed) != request_id:
        raise ValueError("Invalid score attempt ID")
    if type(game_id) is not str or not game_id or len(game_id) > 64 or game_id.strip() != game_id:
        raise ValueError("Invalid game identity")
    if type(won) is not bool:
        raise ValueError("Invalid score outcome")
    normalized_score = None
    if score is not None:
        if type(score) not in (int, float):
            raise ValueError("Invalid score metric")
        try:
            number = float(score)
        except OverflowError:
            raise ValueError("Invalid score metric") from None
        if not math.isfinite(number):
            raise ValueError("Invalid score metric")
        # Matches the route's float model: 1 and 1.0 are the same score;
        # absent, zero and false are not interchangeable.
        normalized_score = (0.0 if number == 0 else number).hex()
    canonical = json.dumps(["rmc-score-v1", account_id, game_id, won, normalized_score],
                           ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return ScoreAttemptIdentity(account_id, request_id, digest)


def compare_score_attempt(stored, incoming):
    """Classify identity only. Even 'same' NEVER authorizes a score write.

    A matching identity requires durable commit/event state before any replay.
    Distinct accounts/IDs are separate attempts, never another user's receipt.
    """
    if not isinstance(stored, ScoreAttemptIdentity) or not isinstance(incoming, ScoreAttemptIdentity):
        raise ValueError("Invalid score attempt binding")
    if (stored.account_id, stored.request_id) != (incoming.account_id, incoming.request_id):
        return "distinct"
    return "same" if stored.payload_digest == incoming.payload_digest else "conflict"


def _admission_message(account_id, request_id, game_id, epoch, signing_key):
    """Canonical, purpose-separated claims; no provider keys or env lookup."""
    if type(signing_key) is not bytes or len(signing_key) < 32:
        raise ValueError("Invalid admission signing key")
    if type(epoch) is not int or not 0 <= epoch <= 2**63 - 1:
        raise ValueError("Invalid admission epoch")
    # Reuse account/round/game validation, without claiming an outcome is proven.
    bind_score_attempt(account_id, request_id, game_id)
    return json.dumps(["rmc-score-admission-v1", account_id, request_id, game_id, epoch],
                      ensure_ascii=True, separators=(",", ":")).encode("utf-8")


def issue_score_admission(account_id, request_id, game_id, epoch, signing_key):
    """STAGED ONLY: authenticate a server-authorized round's admission epoch.

    Caller must obtain account from authentication, request ID from a persisted
    server-authorized round, and epoch from durable server state. Never reissue
    an old round at the current epoch. Use a dedicated random secret (>=32 bytes),
    not an auth/IAP/provider key. Issuance policy, key provisioning/rotation and
    any production lifetime remain separate gates. Nothing is logged or stored.
    """
    import hmac
    message = _admission_message(account_id, request_id, game_id, epoch, signing_key)
    signature = hmac.digest(signing_key, message, "sha256").hex()
    return f"v1.{epoch}.{signature}"


def verify_score_admission(token, account_id, request_id, game_id, signing_key):
    """Return the authenticated ORIGINAL epoch, never a caller's current epoch.

    A valid MAC does not prove gameplay, current account status, non-expiry or
    receipt uniqueness. The atomic progress/receipt adapter must compare this
    returned epoch with durable acceptance_epoch and enforce deletion/capacity.
    Same-round payload conflicts still require bind_score_attempt plus storage.
    This helper is not wired into the API and never authorizes a write itself.
    """
    import hmac
    import re
    if type(token) is not str or len(token) > 87:
        raise ValueError("Invalid score admission")
    match = re.fullmatch(r"v1\.(0|[1-9][0-9]{0,18})\.([0-9a-f]{64})", token)
    if match is None:
        raise ValueError("Invalid score admission")
    epoch = int(match[1])
    message = _admission_message(account_id, request_id, game_id, epoch, signing_key)
    expected = hmac.digest(signing_key, message, "sha256").hex()
    if not hmac.compare_digest(match[2], expected):
        raise ValueError("Invalid score admission")
    return epoch

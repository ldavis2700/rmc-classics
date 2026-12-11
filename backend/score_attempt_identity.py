"""Staged score-attempt identity; NOT imported by the live submit route.

This binds a UUID to an authenticated account and a normalized score payload.
It performs no storage, mutation, replay, authentication or game validation.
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

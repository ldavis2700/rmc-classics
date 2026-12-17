"""Staged participant reward writer; not wired into battle routes.

The caller must authorize and durably bind the completion UUID to the account
and outcome. UUID validation here is not game validation or authorization.
Receipts must not be pruned without a separate replay fence. Capacity is an
explicit integration decision; this module neither chooses it nor cleans up.
"""
from copy import deepcopy
from uuid import UUID


_REWARD_FIELDS = {"stats", "total_wins", "total_plays", "xp", "badges"}
_SNAPSHOT_FIELDS = _REWARD_FIELDS | {"streak", "battle_reward_receipts"}


def _valid_receipt(receipt, completion_id):
    return (
        type(receipt) is dict
        and set(receipt) == {"version", "completion_id", "won", "xp_gained"}
        and type(receipt["version"]) is int and receipt["version"] == 1
        and receipt["completion_id"] == completion_id
        and type(receipt["won"]) is bool
        and type(receipt["xp_gained"]) is int and receipt["xp_gained"] >= 0
    )


def _validate_identity(user_id, completion_id, receipt_limit):
    if type(user_id) is not str or not user_id or len(user_id) > 128 or user_id.strip() != user_id:
        raise ValueError("Invalid account identity")
    if type(completion_id) is not str or len(completion_id) != 36:
        raise ValueError("Invalid completion identity")
    try:
        parsed = UUID(completion_id)
    except ValueError:
        raise ValueError("Invalid completion identity") from None
    if parsed.version != 4 or str(parsed) != completion_id:
        raise ValueError("Invalid completion identity")
    if type(receipt_limit) is not int or receipt_limit < 1:
        raise ValueError("Explicit positive receipt capacity required")


def _valid_reservation(value, completion_id):
    return (type(value) is dict and set(value) == {"version", "completion_id", "status"}
            and type(value["version"]) is int and value["version"] == 1
            and value["completion_id"] == completion_id and value["status"] == "reserved")


async def reserve_battle_reward(users, user_id, completion_id, *, receipt_limit):
    """Reserve one durable slot before admission; never award or start a game.

    Caller must bind the same trusted game ID to both participants. This is a
    single-account operation, not atomic two-player admission. Never prune or
    release reservations without a durable cancellation/replay fence. A lost
    acknowledgment propagates; an explicit same-ID retry reads the saved slot.
    """
    _validate_identity(user_id, completion_id, receipt_limit)
    for _ in range(3):
        snapshot = await users.find_one({"id": user_id})
        if snapshot is None or snapshot.get("account_deletion_pending") is True:
            return {"status": "inactive"}
        receipts = snapshot.get("battle_reward_receipts", {})
        if type(receipts) is not dict:
            return {"status": "corrupt_receipts"}
        if completion_id in receipts:
            value = receipts[completion_id]
            if _valid_reservation(value, completion_id):
                return {"status": "reserved", "replayed": True}
            return {"status": "awarded" if _valid_receipt(value, completion_id) else "corrupt_receipts"}
        if len(receipts) >= receipt_limit:
            return {"status": "capacity"}
        query = {"id": user_id, "account_deletion_pending": {"$ne": True},
                 "battle_reward_receipts": ({"$eq": receipts, "$exists": True}
                    if "battle_reward_receipts" in snapshot else {"$exists": False})}
        reservation = {"version": 1, "completion_id": completion_id, "status": "reserved"}
        result = await users.update_one(query, {"$set": {
            "battle_reward_receipts": {**receipts, completion_id: reservation}}}, upsert=False)
        if result.matched_count == 1:
            return {"status": "reserved", "replayed": False}
    return {"status": "contended"}


async def commit_battle_reward(users, user_id, completion_id, won, calculate, *, receipt_limit):
    """Atomically write reward fields and a receipt, or return a no-write status.

    Uses the existing pure reward calculator. Confirmed predicate conflicts
    recompute at most three times. Database exceptions (including unknown write
    acknowledgment) propagate: only a caller recovering the SAME authorized
    completion identity may retry. Replays return the original award receipt,
    not today's profile/balance. No upsert, room mutation, or two-user transaction.
    """
    _validate_identity(user_id, completion_id, receipt_limit)
    if type(won) is not bool:
        raise ValueError("Invalid battle outcome")

    for _ in range(3):
        snapshot = await users.find_one({"id": user_id})
        if snapshot is None or snapshot.get("account_deletion_pending") is True:
            return {"status": "inactive"}
        receipts = snapshot.get("battle_reward_receipts", {})
        if type(receipts) is not dict:
            return {"status": "corrupt_receipts"}
        reserved = _valid_reservation(receipts.get(completion_id), completion_id)
        if completion_id in receipts and not reserved:
            receipt = receipts[completion_id]
            if not _valid_receipt(receipt, completion_id):
                return {"status": "corrupt_receipts"}
            if receipt["won"] != won:
                return {"status": "identity_conflict"}
            return {"status": "replayed", "receipt": deepcopy(receipt)}
        if not reserved and len(receipts) >= receipt_limit:
            return {"status": "capacity"}

        fields = calculate(deepcopy(snapshot), won)
        if set(fields) != _REWARD_FIELDS:
            raise ValueError("Unexpected reward fields")
        receipt = {"version": 1, "completion_id": completion_id, "won": won,
                   "xp_gained": fields["xp"] - int(snapshot.get("xp", 0))}
        if not _valid_receipt(receipt, completion_id):
            raise ValueError("Invalid calculated reward")
        query = {"id": user_id, "account_deletion_pending": {"$ne": True}}
        # Existence is explicit: equality with null alone also matches absence.
        for key in _SNAPSHOT_FIELDS:
            query[key] = ({"$eq": snapshot[key], "$exists": True}
                          if key in snapshot else {"$exists": False})
        updated_receipts = {**receipts, completion_id: receipt}
        result = await users.update_one(query, {"$set": {
            **fields, "battle_reward_receipts": updated_receipts}}, upsert=False)
        if result.matched_count == 1:
            return {"status": "awarded", "receipt": deepcopy(receipt)}
    return {"status": "contended"}

"""Staged durable completion/recovery; not connected to HTTP battle routes.

Only trusted game-finalization code may call record_completion after verifying
an ended game. The caller must persist/reuse one server-issued UUID per game;
UUID syntax is NOT proof of a valid game. No client-supplied outcomes permitted.
Account deletion redacts participant references. Bounded admission/retention
and durable game identity remain required before route integration; no TTL is selected.
"""
from uuid import UUID
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_reward_persistence import commit_battle_reward
else:
    from battle_reward_persistence import commit_battle_reward


def _validate(completion_id, host_id, guest_id, winner, *, allow_redacted=False):
    if type(completion_id) is not str or len(completion_id) != 36:
        raise ValueError('Invalid completion identity')
    try:
        parsed = UUID(completion_id)
    except ValueError:
        raise ValueError('Invalid completion identity') from None
    if parsed.version != 4 or str(parsed) != completion_id:
        raise ValueError('Invalid completion identity')
    for uid in (host_id, guest_id):
        if allow_redacted and uid is None:
            continue
        if type(uid) is not str or not uid or len(uid) > 128 or uid.strip() != uid:
            raise ValueError('Invalid participant identity')
    if host_id is not None and host_id == guest_id:
        raise ValueError('Distinct participants required')
    if winner not in ('host', 'guest', None):
        raise ValueError('Invalid winner')


async def redact_completion_participant(completions, user_id):
    """Remove personal references, preserving the other player's recovery."""
    for role in ('host', 'guest'):
        await completions.update_many({role + '_id': user_id}, {'$set': {role + '_id': None}})


async def _redact_inactive(completions, users, participant_ids):
    inactive = False
    for uid in participant_ids:
        if uid is None:
            continue
        if await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}}) is None:
            inactive = True
            await redact_completion_participant(completions, uid)
    return inactive


async def record_completion(completions, completion_id, host_id, guest_id, winner, *, users, allow_redacted=False):
    """Insert immutable outcome before awards; fence concurrent deletion.

    Unknown acknowledgments propagate after the post-write deletion check.
    Retry the SAME ID. No new identity, upsert, or automatic retry is permitted.
    allow_redacted is only for trusted finalization recovering an already
    committed terminal decision after deletion; it never authorizes gameplay.
    """
    _validate(completion_id, host_id, guest_id, winner, allow_redacted=allow_redacted)
    participants = (host_id, guest_id)
    if await _redact_inactive(completions, users, participants):
        return {'status': 'inactive'}
    document = {'_id': completion_id, 'version': 1,
                'host_id': host_id, 'guest_id': guest_id, 'winner': winner}
    replayed = False
    conflict = False
    try:
        try:
            await completions.insert_one(document.copy())
        except DuplicateKeyError:
            replayed = True
            conflict = await completions.find_one({'_id': completion_id}) != document
    finally:
        # Also executes after an uncertain insert acknowledgment. A failed
        # cleanup propagates. The caller must retry this same completion ID;
        # account deletion may already have completed before a late insert.
        inactive = await _redact_inactive(completions, users, participants)
    if inactive:
        return {'status': 'inactive'}
    if conflict:
        return {'status': 'identity_conflict'}
    return {'status': 'recorded', 'replayed': replayed}


async def recover_completion(completions, users, completion_id, calculate, *, receipt_limit):
    """Recover from stored outcome only, never from a retry request's outcome.

    Participant writes are sequential and individually atomic, not a two-user
    transaction. Exceptions propagate; an explicit caller may retry the same ID.
    Capacity/contention/corruption leave the operation incomplete. No scheduler
    or automatic retry is installed. Deleted users are never recreated.
    """
    # Validate the lookup identity without needing caller-supplied participants.
    _validate(completion_id, 'identity-check-host', 'identity-check-guest', None)
    document = await completions.find_one({'_id': completion_id})
    if document is None:
        return {'status': 'missing'}
    if (set(document) != {'_id', 'version', 'host_id', 'guest_id', 'winner'}
            or type(document.get('version')) is not int or document['version'] != 1):
        return {'status': 'corrupt_completion'}
    try:
        _validate(document['_id'], document['host_id'], document['guest_id'], document['winner'], allow_redacted=True)
    except ValueError:
        return {'status': 'corrupt_completion'}
    results = {}
    for role in ('host', 'guest'):
        if document[role + '_id'] is None:
            results[role] = {'status': 'inactive'}
            continue
        result = await commit_battle_reward(users, document[role + '_id'], completion_id,
            document['winner'] == role, calculate, receipt_limit=receipt_limit)
        results[role] = result
        if result['status'] not in ('awarded', 'replayed', 'inactive'):
            return {'status': 'incomplete', 'participants': results}
    return {'status': 'resolved', 'participants': results}


async def reconcile_completion_cleanup(completions, users, *, limit, after_id=None):
    """Bounded, idempotent privacy reconciliation; never awards or deletes games.

    Caller must retain the previous cursor until this entire batch succeeds.
    Exceptions propagate without returning a next cursor, so retry the batch.
    At end of a pass restart from None: random UUIDs inserted behind a cursor
    must be revisited. No worker, cadence, cursor store or retention policy is
    installed by this helper. Results contain counts/cursor, not participant IDs.
    At most two participant lookups and two single-record writes per batch item;
    the look-ahead record and other records sharing a participant are untouched.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Cleanup batch limit must be between 1 and 100')
    if after_id is not None:
        _validate(after_id, 'cursor-host', 'cursor-guest', None)
    query = {'_id': {'$gt': after_id}} if after_id is not None else {}
    records = await completions.find(query).sort('_id', 1).limit(limit + 1).to_list(length=limit + 1)
    batch = records[:limit]
    checked = invalid = 0
    for document in batch:
        # Reject corruption without using malformed values in user lookups.
        # A corrupt ID cannot become a cursor: fail closed for operator repair.
        _validate(document.get('_id'), 'cursor-host', 'cursor-guest', None)
        if (set(document) != {'_id', 'version', 'host_id', 'guest_id', 'winner'}
                or type(document.get('version')) is not int or document['version'] != 1):
            invalid += 1
            continue
        try:
            _validate(document['_id'], document['host_id'], document['guest_id'],
                      document['winner'], allow_redacted=True)
        except ValueError:
            invalid += 1
            continue
        for role in ('host', 'guest'):
            field = role + '_id'
            uid = document[field]
            if uid is not None and await users.find_one({
                    'id': uid, 'account_deletion_pending': {'$ne': True}}) is None:
                # Scope reconciliation to this batch, unlike full account
                # deletion. Match the observed identity so a concurrent change
                # cannot cause us to redact a different participant.
                await completions.update_one(
                    {'_id': document['_id'], field: uid}, {'$set': {field: None}})
        checked += 1
    return {'checked': checked, 'invalid': invalid,
            'next_cursor': batch[-1]['_id'] if len(records) > limit else None,
            'pass_complete': len(records) <= limit}


async def checkpoint_completion_cleanup(completions, users, checkpoints, *, limit):
    """Run one batch with durable, optimistic checkpoint coordination.

    A caller supplies the app's private Mongo checkpoint collection. No worker
    is launched. Concurrent callers may repeat idempotent cleanup, but only one
    may advance a given revision. A crash or unknown acknowledgment propagates;
    the next invocation reads persisted state rather than a cached cursor.
    No lease, exclusive execution, automatic retry or cadence is implied.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Cleanup batch limit must be between 1 and 100')
    return await _checkpoint_cleanup(completions, users, checkpoints, limit=limit,
        key='battle-completion-privacy-v1', reconcile=reconcile_completion_cleanup,
        checkpoint_name='completion')


async def _checkpoint_cleanup(records, users, checkpoints, *, limit, key, reconcile, checkpoint_name):
    # Shared revision/CAS protocol; each journal owns an independent cursor.
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Cleanup batch limit must be between 1 and 100')
    state = await checkpoints.find_one({'_id': key})
    if state is None:
        try:
            await checkpoints.insert_one({
                '_id': key, 'version': 1, 'revision': 0, 'cursor': None})
        except DuplicateKeyError:
            pass  # The existing primary key arbitrates initialization races.
        state = await checkpoints.find_one({'_id': key})
    if (not isinstance(state, dict)
            or set(state) != {'_id', 'version', 'revision', 'cursor'}
            or type(state['version']) is not int or state['version'] != 1
            or type(state['revision']) is not int or state['revision'] < 0):
        raise ValueError(f'Corrupt {checkpoint_name} cleanup checkpoint')
    result = await reconcile(records, users, limit=limit, after_id=state['cursor'])
    if result['invalid']:
        # Do not silently move past malformed records requiring repair.
        return {'status': 'blocked_corrupt_records', **result}
    saved = await checkpoints.update_one(state, {
        '$set': {'cursor': result['next_cursor']}, '$inc': {'revision': 1}})
    # Revision prevents stale writers even when a full pass resets cursor=None.
    return {'status': 'checkpointed' if saved.matched_count == 1 else 'checkpoint_conflict',
            **result}

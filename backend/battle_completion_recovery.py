"""Staged durable completion/recovery; not connected to HTTP battle routes.

Only trusted game-finalization code may call record_completion after verifying
an ended game. The caller must persist/reuse one server-issued UUID per game;
UUID syntax is NOT proof of a valid game. No client-supplied outcomes permitted.
No TTL/cleanup policy is selected here. Before route integration, completion
records must join account-deletion cleanup and bounded admission/retention.
"""
from uuid import UUID
from pymongo.errors import DuplicateKeyError
from battle_reward_persistence import commit_battle_reward


def _validate(completion_id, host_id, guest_id, winner):
    if type(completion_id) is not str or len(completion_id) != 36:
        raise ValueError('Invalid completion identity')
    try:
        parsed = UUID(completion_id)
    except ValueError:
        raise ValueError('Invalid completion identity') from None
    if parsed.version != 4 or str(parsed) != completion_id:
        raise ValueError('Invalid completion identity')
    for uid in (host_id, guest_id):
        if type(uid) is not str or not uid or len(uid) > 128 or uid.strip() != uid:
            raise ValueError('Invalid participant identity')
    if host_id == guest_id:
        raise ValueError('Distinct participants required')
    if winner not in ('host', 'guest', None):
        raise ValueError('Invalid winner')


async def record_completion(completions, completion_id, host_id, guest_id, winner):
    """Insert immutable outcome before paying anyone; reconcile duplicate IDs.

    Unknown acknowledgments propagate. Retry this SAME ID, never mint a new one.
    MongoDB's built-in unique _id enforces identity without extra indexes.
    """
    _validate(completion_id, host_id, guest_id, winner)
    document = {'_id': completion_id, 'version': 1,
                'host_id': host_id, 'guest_id': guest_id, 'winner': winner}
    try:
        await completions.insert_one(document.copy())
    except DuplicateKeyError:
        existing = await completions.find_one({'_id': completion_id})
        if existing != document:
            return {'status': 'identity_conflict'}
        return {'status': 'recorded', 'replayed': True}
    return {'status': 'recorded', 'replayed': False}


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
        _validate(document['_id'], document['host_id'], document['guest_id'], document['winner'])
    except ValueError:
        return {'status': 'corrupt_completion'}
    results = {}
    for role in ('host', 'guest'):
        result = await commit_battle_reward(users, document[role + '_id'], completion_id,
            document['winner'] == role, calculate, receipt_limit=receipt_limit)
        results[role] = result
        if result['status'] not in ('awarded', 'replayed', 'inactive'):
            return {'status': 'incomplete', 'participants': results}
    return {'status': 'resolved', 'participants': results}

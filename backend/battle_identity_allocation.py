"""Staged private create-request journal; no live route invokes this module.

Store retry ownership in the host account so permanent account deletion removes
it without a new personal-data collection. Never serialize this field to clients.
Capacity is explicit and entries must not be pruned: a retried request must not
allocate a second game. Bind the returned UUID through create_waiting_room; a
room-code collision is not permission to allocate another UUID for this request.
HTTP create/rematch authorization and privacy acceptance remain activation gates.
"""
from uuid import uuid4
if __package__:
    from .battle_reward_persistence import _validate_identity
else:
    from battle_reward_persistence import _validate_identity


async def allocate_battle_identity(users, user_id, request_id, *, allocation_limit):
    """Authenticated host supplied by caller; request UUID is only a retry key.

    The completion UUID is generated on the server, never accepted from JSON.
    Single-account CAS bounds storage and selects one winner under contention.
    Unknown acknowledgments propagate; retry the same request instead of silently
    creating a new one. Returned private UUID is for internal room creation only.
    """
    _validate_identity(user_id, request_id, allocation_limit)
    for _ in range(3):
        snapshot = await users.find_one({'id': user_id})
        if snapshot is None or snapshot.get('account_deletion_pending') is True:
            return {'status': 'inactive'}
        journal = snapshot.get('battle_create_requests', {})
        if type(journal) is not dict:
            return {'status': 'corrupt_allocations'}
        try:
            identities = set()
            for key, entry in journal.items():
                _validate_identity(user_id, key, allocation_limit)
                if (type(entry) is not dict or set(entry) != {'version', 'completion_id'}
                        or type(entry['version']) is not int or entry['version'] != 1):
                    raise ValueError('Invalid allocation')
                _validate_identity(user_id, entry['completion_id'], allocation_limit)
                if entry['completion_id'] in identities:
                    raise ValueError('Duplicate allocation')
                identities.add(entry['completion_id'])
        except (ValueError, TypeError):
            return {'status': 'corrupt_allocations'}
        if request_id in journal:
            return {'status': 'allocated', 'completion_id': journal[request_id]['completion_id'], 'replayed': True}
        if len(journal) >= allocation_limit:
            return {'status': 'capacity'}
        completion_id = str(uuid4())
        if completion_id in identities:
            return {'status': 'identity_collision'}
        query = {'id': user_id, 'account_deletion_pending': {'$ne': True},
                 'battle_create_requests': ({'$eq': journal, '$exists': True}
                    if 'battle_create_requests' in snapshot else {'$exists': False})}
        entry = {'version': 1, 'completion_id': completion_id}
        result = await users.update_one(query,
            {'$set': {'battle_create_requests': {**journal, request_id: entry}}}, upsert=False)
        if result.matched_count == 1:
            return {'status': 'allocated', 'completion_id': completion_id, 'replayed': False}
    return {'status': 'contended'}

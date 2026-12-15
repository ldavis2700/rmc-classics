"""Staged waiting-room ownership, not used by live routes.

Caller supplies an authenticated host and server-owned UUID. Persist this before
inviting or selecting a guest. Bindings and ownership are separate writes; reuse
that UUID after unknown acknowledgment. Never recycle codes or delete tombstones.
Before activation wire account-deletion cleanup/bounded reconciliation, capacity,
guest claiming, rematches and synchronized rollback. No profiles duplicated here.
"""
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_room_identity import bind_battle_room
    from .battle_reward_persistence import _validate_identity
else:
    from battle_room_identity import bind_battle_room
    from battle_reward_persistence import _validate_identity


def _valid(document):
    if not isinstance(document, dict) or set(document) != {'_id', 'version', 'host_id', 'status'}:
        return False
    if type(document['version']) is not int or document['version'] != 1 or document['status'] not in ('waiting', 'cancelled'):
        return False
    try:
        if document['host_id'] is None:
            if document['status'] != 'cancelled':
                return False
            _validate_identity('redacted', document['_id'], 1)
        else:
            _validate_identity(document['host_id'], document['_id'], 1)
        return True
    except ValueError:
        return False


async def redact_waiting_host(rooms, host_id):
    """Deletion hook; retain nonpersonal identity/cancellation fence."""
    await rooms.update_many({'host_id': host_id}, {'$set': {'host_id': None, 'status': 'cancelled'}})


async def create_waiting_room(bindings, rooms, users, completion_id, host_id):
    _validate_identity(host_id, completion_id, 1)
    active = {'id': host_id, 'account_deletion_pending': {'$ne': True}}
    if await users.find_one(active) is None:
        return {'status': 'inactive'}
    bound = await bind_battle_room(bindings, completion_id)
    if bound['status'] != 'bound':
        return bound
    result = {'status': 'inactive'}
    try:
        wanted = {'_id': completion_id, 'version': 1, 'host_id': host_id, 'status': 'waiting'}
        try:
            await rooms.insert_one(wanted.copy())
        except DuplicateKeyError:
            pass
        saved = await rooms.find_one({'_id': completion_id})
        if not _valid(saved):
            result = {'status': 'corrupt_room'}
        elif saved['host_id'] not in (None, host_id):
            result = {'status': 'owner_conflict'}
        elif saved['status'] == 'cancelled':
            result = {'status': 'cancelled'}
        else:
            result = {'status': 'waiting', 'room_id': bound['room_id']}
    finally:
        # Includes late inserts and acknowledgment loss after deletion. Failures
        # propagate; later deletion/reconciliation must also invoke the hook.
        if await users.find_one(active) is None:
            await rooms.update_one({'_id': completion_id, 'host_id': host_id},
                {'$set': {'host_id': None, 'status': 'cancelled'}})
            result = {'status': 'inactive'}
    return result


async def cancel_waiting_room(rooms, users, completion_id, host_id):
    """Authenticated owner's pre-guest cancellation; never reopens a room.

    Tombstone first prevents a waiting insert in flight from winning later.
    This is NOT an active-game cancellation API or guest admission authority.
    """
    _validate_identity(host_id, completion_id, 1)
    active = {'id': host_id, 'account_deletion_pending': {'$ne': True}}
    try:
        wanted = {'_id': completion_id, 'version': 1, 'host_id': host_id if await users.find_one(active) else None, 'status': 'cancelled'}
        try:
            await rooms.insert_one(wanted.copy())
        except DuplicateKeyError:
            pass
        saved = await rooms.find_one({'_id': completion_id})
        if not _valid(saved):
            return {'status': 'corrupt_room'}
        if saved['host_id'] not in (None, host_id):
            return {'status': 'owner_conflict'}
        if saved['status'] == 'waiting':
            await rooms.update_one(saved, {'$set': {'status': 'cancelled'}})
        current = await rooms.find_one({'_id': completion_id})
        return {'status': 'cancelled' if _valid(current) and current['status'] == 'cancelled' else 'conflict'}
    finally:
        if await users.find_one(active) is None:
            await rooms.update_one({'_id': completion_id, 'host_id': host_id},
                {'$set': {'host_id': None, 'status': 'cancelled'}})

"""Staged waiting-room ownership, not used by live gameplay routes.

Caller supplies an authenticated host and server-owned UUID. Persist this before
inviting or selecting a guest. Bindings and ownership are separate writes; reuse
that UUID after unknown acknowledgment. Never recycle codes or delete tombstones.
Account deletion invokes redaction; bounded reconciliation requires explicit execution.
Before activation verify capacity, guest claiming, rematches and synchronized
rollback. No profiles duplicated here.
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
    if type(document['version']) is not int or document['version'] != 1 or document['status'] not in ('waiting', 'claimed', 'cancelled'):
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
        elif saved['status'] in ('claimed', 'cancelled'):
            result = {'status': saved['status']}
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
        if saved['status'] == 'claimed':
            return {'status': 'claimed'}
        if saved['status'] == 'waiting':
            await rooms.update_one(saved, {'$set': {'status': 'cancelled'}})
        current = await rooms.find_one({'_id': completion_id})
        return {'status': 'cancelled' if _valid(current) and current['status'] == 'cancelled' else 'conflict'}
    finally:
        if await users.find_one(active) is None:
            await rooms.update_one({'_id': completion_id, 'host_id': host_id},
                {'$set': {'host_id': None, 'status': 'cancelled'}})


async def reconcile_waiting_hosts(rooms, users, *, limit, after_id=None):
    """One explicitly invoked bounded privacy batch; no scheduler or gameplay.

    Restart at None after each pass to catch late/random UUID insertions. Keep
    cancelled IDs permanently. Invalid records are counted for repair, not erased.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Cleanup batch limit must be between 1 and 100')
    if after_id is not None:
        _validate_identity('cursor', after_id, 1)
    query = {'_id': {'$gt': after_id}} if after_id is not None else {}
    documents = await rooms.find(query).sort('_id', 1).limit(limit + 1).to_list(length=limit + 1)
    batch = documents[:limit]
    checked = invalid = 0
    for document in batch:
        # Reject an unusable cursor instead of returning a batch that cannot resume.
        _validate_identity('cursor', document.get('_id'), 1)
        if not _valid(document):
            invalid += 1
            continue
        host_id = document['host_id']
        if host_id is not None and await users.find_one({'id': host_id, 'account_deletion_pending': {'$ne': True}}) is None:
            await rooms.update_one({'_id': document['_id'], 'host_id': host_id},
                {'$set': {'host_id': None, 'status': 'cancelled'}})
        checked += 1
    return {'checked': checked, 'invalid': invalid,
            'next_cursor': batch[-1]['_id'] if len(documents) > limit else None,
            'pass_complete': len(documents) <= limit}


async def join_waiting_room(bindings, rooms, admissions, users, code, guest_id, *, receipt_limit):
    """Staged authenticated join; no live endpoint invokes this helper.

    Waiting -> claimed arbitrates against pre-guest cancellation. Claimed means
    admission owns the next step, not that a game started. The immutable admission
    pair selects the guest; retries cannot replace it or free partial capacity.
    Use admission cancellation after claiming. Never revert claimed to waiting.
    """
    import re
    if __package__:
        from .battle_room_identity import _valid as valid_binding, admit_bound_battle
    else:
        from battle_room_identity import _valid as valid_binding, admit_bound_battle
    if type(code) is not str or re.fullmatch(r'[0-9A-Fa-f]{6}', code) is None:
        raise ValueError('Invalid room code')
    binding = await bindings.find_one({'_id': code.upper()})
    if not valid_binding(binding) or binding['_id'] != code.upper():
        return {'status': 'unavailable'}
    cid = binding['completion_id']
    _validate_identity(guest_id, cid, receipt_limit)
    room = await rooms.find_one({'_id': cid})
    if not _valid(room) or room['status'] == 'cancelled':
        return {'status': 'unavailable'}
    host_id = room['host_id']
    if host_id == guest_id:
        return {'status': 'unavailable'}
    accounts = [await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}})
                for uid in (host_id, guest_id)]
    if not all(accounts):
        return {'status': 'unavailable'}
    if (guest_id in (accounts[0].get('blocked_user_ids') or [])
            or host_id in (accounts[1].get('blocked_user_ids') or [])):
        return {'status': 'unavailable'}
    if room['status'] == 'waiting':
        await rooms.update_one(room, {'$set': {'status': 'claimed'}})
    current = await rooms.find_one({'_id': cid})
    if current != {**room, 'status': 'claimed'}:
        return {'status': 'unavailable'}
    # Admission independently rechecks accounts, blocks and safety tokens. Its
    # unique UUID selects one pair even when competing guests both reach here.
    return await admit_bound_battle(bindings, admissions, users, cid, host_id,
                                   guest_id, receipt_limit=receipt_limit)



async def read_owned_waiting_room(bindings, rooms, users, code, host_id):
    """Read-only host reconnect status; never grants admission or gameplay.

    Claimed means a guest claim was persisted, not that admission completed.
    Return no account IDs, private completion UUID, or opponent information.
    Recheck account and ownership after reading to fence deletion/cancel races.
    """
    import re
    if __package__:
        from .battle_room_identity import _valid as valid_binding
    else:
        from battle_room_identity import _valid as valid_binding
    if type(code) is not str or re.fullmatch(r'[0-9A-Fa-f]{6}', code) is None:
        raise ValueError('Invalid room code')
    binding = await bindings.find_one({'_id': code.upper()})
    if not valid_binding(binding) or binding['_id'] != code.upper():
        return {'status': 'unavailable'}
    cid = binding['completion_id']
    _validate_identity(host_id, cid, 1)
    room = await rooms.find_one({'_id': cid})
    if not _valid(room) or room['host_id'] != host_id:
        return {'status': 'unavailable'}
    if await users.find_one({'id': host_id, 'account_deletion_pending': {'$ne': True}}) is None:
        return {'status': 'unavailable'}
    if await rooms.find_one({'_id': cid}) != room:
        return {'status': 'unavailable'}
    return {'status': room['status'], 'room_id': code.upper()}

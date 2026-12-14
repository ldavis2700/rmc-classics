"""Staged two-player admission journal; no HTTP route or worker invokes it.

Caller supplies a trusted server-owned game UUID and authorized participants.
No game starts here. Account deletion is wired; bounded reconciliation requires
explicit authorized execution. Before live use, wire cancellation/replay fencing
and durable gameplay/outcomes.
Partial reservations are retained; this module never frees or prunes capacity.
"""
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_reward_persistence import reserve_battle_reward, _validate_identity
    from .battle_completion_recovery import _validate, _checkpoint_cleanup
else:
    from battle_reward_persistence import reserve_battle_reward, _validate_identity
    from battle_completion_recovery import _validate, _checkpoint_cleanup


async def admit_battle(admissions, users, completion_id, host_id, guest_id, *, receipt_limit):
    """Persist identity before reserving slots; explicitly retry the SAME ID.

    Individually atomic writes, not a multi-document transaction. Exceptions,
    including unknown acknowledgment, propagate. Incomplete admission cannot
    authorize gameplay. Admitted is an admission receipt, not a reward receipt.
    """
    for uid in (host_id, guest_id):
        _validate_identity(uid, completion_id, receipt_limit)
    if host_id == guest_id:
        raise ValueError('Distinct participants required')
    identity = {'_id': completion_id, 'version': 1, 'host_id': host_id, 'guest_id': guest_id}
    result = {'status': 'inactive'}
    try:
        active = [await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}})
                  for uid in (host_id, guest_id)]
        if not all(active):
            return result
        if (guest_id in (active[0].get('blocked_user_ids') or [])
                or host_id in (active[1].get('blocked_user_ids') or [])):
            return {'status': 'blocked'}
        document = await admissions.find_one({'_id': completion_id})
        if document is None:
            try:
                await admissions.insert_one({**identity, 'status': 'admitting'})
            except DuplicateKeyError:
                pass
            document = await admissions.find_one({'_id': completion_id})
        if (not isinstance(document, dict) or set(document) != set(identity) | {'status'}
                or type(document.get('version')) is not int or document['version'] != 1
                or document['status'] not in ('admitting', 'admitted', 'cancelled')):
            return {'status': 'corrupt_admission'}
        if document['status'] == 'cancelled':
            return {'status': 'cancelled'}
        if any(document[key] != value for key, value in identity.items()):
            return {'status': 'identity_conflict'}
        for uid in (host_id, guest_id):
            reservation = await reserve_battle_reward(users, uid, completion_id, receipt_limit=receipt_limit)
            if reservation['status'] != 'reserved':
                return {'status': 'incomplete', 'reason': reservation['status']}
        if document['status'] == 'admitting':
            await admissions.update_one(document, {'$set': {'status': 'admitted'}})
        current = await admissions.find_one({'_id': completion_id})
        result = {'status': 'admitted' if current == {**identity, 'status': 'admitted'} else 'incomplete'}
    finally:
        # Covers a late insert after account deletion and unknown insert ack.
        # A failed cleanup propagates; explicit same-ID retry reconciles it.
        # Account deletion and explicit bounded reconciliation cover later cleanup.
        for role, uid in (('host', host_id), ('guest', guest_id)):
            if await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}}) is None:
                await admissions.update_one({'_id': completion_id, role + '_id': uid},
                    {'$set': {role + '_id': None, 'status': 'cancelled'}})
                result = {'status': 'inactive'}
        # A block can commit while reserving capacity or admitting the game.
        # Preserve identities/slots as a replay fence; never silently re-admit.
        current_players = [await users.find_one({'id': uid}) for uid in (host_id, guest_id)]
        if all(current_players) and (
                guest_id in (current_players[0].get('blocked_user_ids') or [])
                or host_id in (current_players[1].get('blocked_user_ids') or [])):
            await admissions.update_one({**identity, 'status': {'$in': ['admitting', 'admitted']}},
                {'$set': {'status': 'cancelled'}})
            result = {'status': 'blocked'}
    return result


async def redact_admission_participant(admissions, user_id):
    """Remove a deleted account reference and permanently cancel its admission.

    Preserve the game identity, other participant and reservations: deleting a
    journal or freeing slots without a replay fence could re-admit an old game.
    """
    for role in ('host', 'guest'):
        await admissions.update_many({role + '_id': user_id},
            {'$set': {role + '_id': None, 'status': 'cancelled'}})


async def reconcile_admission_cleanup(admissions, users, *, limit, after_id=None):
    """One bounded privacy batch, no reservations, awards or gameplay writes.

    Revisit from None after each full pass to catch late random UUID inserts.
    At most two account reads and two single-record writes per selected record.
    Exceptions do not return a cursor; malformed records require repair.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Cleanup batch limit must be between 1 and 100')
    if after_id is not None:
        _validate(after_id, 'cursor-host', 'cursor-guest', None)
    query = {'_id': {'$gt': after_id}} if after_id is not None else {}
    records = await admissions.find(query).sort('_id', 1).limit(limit + 1).to_list(length=limit + 1)
    batch = records[:limit]
    checked = invalid = 0
    for document in batch:
        _validate(document.get('_id'), 'cursor-host', 'cursor-guest', None)
        if (set(document) != {'_id', 'version', 'host_id', 'guest_id', 'status'}
                or type(document.get('version')) is not int or document['version'] != 1
                or document['status'] not in ('admitting', 'admitted', 'cancelled')):
            invalid += 1
            continue
        try:
            _validate(document['_id'], document['host_id'], document['guest_id'], None,
                      allow_redacted=document['status'] == 'cancelled')
        except ValueError:
            invalid += 1
            continue
        for role in ('host', 'guest'):
            field = role + '_id'
            uid = document[field]
            if uid is not None and await users.find_one({
                    'id': uid, 'account_deletion_pending': {'$ne': True}}) is None:
                await admissions.update_one({'_id': document['_id'], field: uid},
                    {'$set': {field: None, 'status': 'cancelled'}})
        checked += 1
    return {'checked': checked, 'invalid': invalid,
            'next_cursor': batch[-1]['_id'] if len(records) > limit else None,
            'pass_complete': len(records) <= limit}


async def checkpoint_admission_cleanup(admissions, users, checkpoints, *, limit):
    """Resume an independent, durable admission privacy cursor; no scheduler."""
    return await _checkpoint_cleanup(admissions, users, checkpoints, limit=limit,
        key='battle-admission-privacy-v1', reconcile=reconcile_admission_cleanup,
        checkpoint_name='admission')


async def cancel_battle_admission(admissions, users, completion_id, host_id, guest_id):
    """Fence a trusted pre-game cancellation, including an insert in flight.

    Not an authorization endpoint. Caller must supply the server-owned identity
    and authorized participants. Never cancel an admitted game: its gameplay or
    outcome may already exist. No reservation is released, even after success;
    an in-flight reserver can still write a slot after cancellation. Retain this
    tombstone indefinitely until a separately proven retention policy exists.
    Unknown acknowledgments propagate; explicitly retry the SAME identity.
    """
    _validate(completion_id, host_id, guest_id, None)
    identity = {'_id': completion_id, 'version': 1, 'host_id': host_id, 'guest_id': guest_id}
    try:
        try:
            await admissions.insert_one({**identity, 'status': 'cancelled'})
        except DuplicateKeyError:
            pass
        for _ in range(3):
            document = await admissions.find_one({'_id': completion_id})
            if (not isinstance(document, dict) or set(document) != set(identity) | {'status'}
                    or type(document.get('version')) is not int or document['version'] != 1
                    or document['status'] not in ('admitting', 'admitted', 'cancelled')):
                return {'status': 'corrupt_admission'}
            for field in ('host_id', 'guest_id'):
                if document[field] != identity[field] and not (
                        document['status'] == 'cancelled' and document[field] is None):
                    return {'status': 'identity_conflict'}
            if document['status'] == 'cancelled':
                return {'status': 'cancelled'}
            if document['status'] == 'admitted':
                return {'status': 'already_admitted'}
            saved = await admissions.update_one(document, {'$set': {'status': 'cancelled'}})
            if saved.matched_count == 1:
                return {'status': 'cancelled'}
        return {'status': 'contended'}
    finally:
        # A tombstone insert may finish after account deletion's own scan.
        # Keep the fence but remove inactive participant references.
        for role, uid in (('host', host_id), ('guest', guest_id)):
            if await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}}) is None:
                await admissions.update_one({'_id': completion_id, role + '_id': uid},
                    {'$set': {role + '_id': None, 'status': 'cancelled'}})

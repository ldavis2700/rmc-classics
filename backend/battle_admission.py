"""Staged two-player admission journal; no HTTP route or worker invokes it.

Caller supplies a trusted server-owned game UUID and authorized participants.
No game starts here. Before live use, wire account deletion and reconciliation
for this journal, cancellation/replay fencing, and durable gameplay/outcomes.
Partial reservations are retained; this module never frees or prunes capacity.
"""
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_reward_persistence import reserve_battle_reward, _validate_identity
else:
    from battle_reward_persistence import reserve_battle_reward, _validate_identity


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
        # Separate deletion/periodic reconciliation must be wired before live use.
        for role, uid in (('host', host_id), ('guest', guest_id)):
            if await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}}) is None:
                await admissions.update_one({'_id': completion_id, role + '_id': uid},
                    {'$set': {role + '_id': None, 'status': 'cancelled'}})
                result = {'status': 'inactive'}
    return result

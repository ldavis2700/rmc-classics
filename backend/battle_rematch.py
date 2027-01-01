"""Staged durable rematch consent; production does not mount the recovery router.

One immutable successor per ended game. Consent stores only game UUIDs and role
booleans; account identity stays in admissions. No new invite or admission until
both authenticated players agree. Retain journals as replay fences; no TTL.
"""
import uuid
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_game_state import _active_identity, replay_moves
    from .battle_room_identity import _valid as valid_binding, room_code, admit_bound_battle
else:
    from battle_game_state import _active_identity, replay_moves
    from battle_room_identity import _valid as valid_binding, room_code, admit_bound_battle


def _valid(document, predecessor):
    if not isinstance(document, dict) or set(document) != {
            '_id', 'version', 'completion_id', 'host_consent', 'guest_consent'}:
        return False
    try:
        room_code(document['completion_id'])
    except (ValueError, TypeError, AttributeError):
        return False
    return (document['_id'] == predecessor and document['completion_id'] != predecessor
            and type(document['version']) is int and document['version'] == 1
            and all(type(document[role + '_consent']) is bool for role in ('host', 'guest')))


async def request_rematch(bindings, rematches, states, admissions, users, code, user_id, *, receipt_limit):
    """Caller supplies authenticated identity; HTTP accepts no identity/outcome.

Unique predecessor _id arbitrates simultaneous proposals. Lost acknowledgments
propagate; retry the same old code. Consent only changes false to true. Capacity
and binding failures retain the same successor, never allocate around a failure.
Outcome settlement is independent: rematch neither awards nor clears old slots.
"""
    binding = await bindings.find_one({'_id': code.upper()})
    if not valid_binding(binding) or binding['_id'] != code.upper():
        return {'status': 'unavailable'}
    cid = binding['completion_id']
    prior = await _active_identity(admissions, users, cid, user_id)
    if prior is None:
        return {'status': 'unavailable'}
    history = await states.find_one({'_id': cid})
    if history is None:
        return {'status': 'not_ended'}
    if (set(history) != {'_id', 'version', 'moves'} or history['_id'] != cid
            or type(history['version']) is not int or history['version'] != 1):
        return {'status': 'corrupt_state'}
    try:
        state = replay_moves(history['moves'])
    except ValueError:
        return {'status': 'corrupt_state'}
    if state['status'] != 'ended':
        return {'status': 'not_ended'}
    if await _active_identity(admissions, users, cid, user_id) != prior:
        return {'status': 'unavailable'}
    role = 'host' if user_id == prior['host_id'] else 'guest'
    document = await rematches.find_one({'_id': cid})
    if document is None:
        proposal = {'_id': cid, 'version': 1, 'completion_id': str(uuid.uuid4()),
                    'host_consent': role == 'host', 'guest_consent': role == 'guest'}
        if not _valid(proposal, cid):
            return {'status': 'identity_conflict'}
        try:
            await rematches.insert_one(proposal)
        except DuplicateKeyError:
            pass
        document = await rematches.find_one({'_id': cid})
    if not _valid(document, cid):
        return {'status': 'corrupt_rematch'}
    await rematches.update_one({'_id': cid, 'version': 1, 'completion_id': document['completion_id']},
                              {'$set': {role + '_consent': True}})
    current = await rematches.find_one({'_id': cid})
    if not _valid(current, cid) or current['completion_id'] != document['completion_id']:
        return {'status': 'corrupt_rematch'}
    if await _active_identity(admissions, users, cid, user_id) != prior:
        return {'status': 'unavailable'}
    if not (current['host_consent'] and current['guest_consent']):
        return {'status': 'waiting'}
    # Preserve existing winner-starts behavior, and swap the safety bindings
    # together with roles. The default admission path still checks current users.
    order = ('guest', 'host') if state['winner'] == 'guest' else ('host', 'guest')
    result = await admit_bound_battle(bindings, admissions, users, current['completion_id'],
        prior[order[0] + '_id'], prior[order[1] + '_id'], receipt_limit=receipt_limit,
        expected_safety_tokens=tuple(prior.get(r + '_safety_token') for r in order))
    if await _active_identity(admissions, users, cid, user_id) != prior:
        return {'status': 'unavailable'}
    return result

"""Staged immutable room-code mapping; no live route invokes this module.

Bind a server-owned UUID before admission; retry that same UUID after unknown
acknowledgment. The six-character code is deliberately derived exactly as in
_new_battle_identity, so a UUID cannot acquire multiple aliases without an index.
Mongo's unique _id arbitrates code collisions. Never overwrite, recycle, prune
or TTL a binding: an old invite must not resolve to a different game.
No participant/profile data is duplicated here. Membership remains in admissions.
Waiting-room ownership, bounded allocation/capacity, rematches and synchronized
rollout/rollback still require integration before this can serve live traffic.
"""
import re
import uuid
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_game_state import _active_identity
else:
    from battle_game_state import _active_identity


def room_code(completion_id):
    if type(completion_id) is not str:
        raise ValueError('Invalid game identity')
    identity = uuid.UUID(completion_id)
    if identity.version != 4 or str(identity) != completion_id:
        raise ValueError('Invalid game identity')
    return identity.hex[:6].upper()


def _valid(document):
    if not isinstance(document, dict) or set(document) != {'_id', 'version', 'completion_id'}:
        return False
    try:
        return (type(document['version']) is int and document['version'] == 1
                and document['_id'] == room_code(document['completion_id']))
    except (ValueError, TypeError, AttributeError):
        return False


async def bind_battle_room(bindings, completion_id):
    """Trusted server allocator only; not a client-selected identity endpoint.

    A collision returns no competing UUID. Unknown write acknowledgment propagates;
    the caller must retry the SAME identity, not allocate again. No game, admission
    or reward is created here. Uses only the collection's built-in unique _id.
    """
    document = {'_id': room_code(completion_id), 'version': 1, 'completion_id': completion_id}
    try:
        await bindings.insert_one(document.copy())
        return {'status': 'bound', 'room_id': document['_id'], 'replayed': False}
    except DuplicateKeyError:
        existing = await bindings.find_one({'_id': document['_id']})
        if not _valid(existing):
            return {'status': 'corrupt_binding'}
        if existing != document:
            return {'status': 'collision'}
        return {'status': 'bound', 'room_id': document['_id'], 'replayed': True}


async def resolve_battle_room(bindings, admissions, users, code, user_id):
    """Internal admitted-member lookup, never a public UUID response.

    The caller supplies the authenticated principal and must revalidate admission
    in every move/finalization operation. This lookup is not a transaction or a
    transferable authorization token. Missing/inactive/nonmember results match.
    """
    if type(code) is not str or re.fullmatch(r'[0-9A-Fa-f]{6}', code) is None:
        raise ValueError('Invalid room code')
    if type(user_id) is not str or not user_id:
        raise ValueError('Authenticated user required')
    document = await bindings.find_one({'_id': code.upper()})
    if not _valid(document) or document['_id'] != code.upper():
        return {'status': 'unavailable'}
    cid = document['completion_id']
    if await _active_identity(admissions, users, cid, user_id) is None:
        return {'status': 'unavailable'}
    return {'status': 'resolved', 'completion_id': cid}


async def admit_bound_battle(bindings, admissions, users, completion_id, host_id, guest_id, *, receipt_limit,
                             expected_safety_tokens=None):
    """Stage a trusted pair only after its room code has a durable unique binding.

    The future create/join controller must authenticate the host/guest, prove
    waiting-room ownership and supply the SAME server UUID on retries. This is
    not a public endpoint and does not choose capacity or allocate identities.
    Binding/admission are separate writes: interruption may retain an unused
    code, but must never start admission under a conflicting code. Never recycle
    that binding or release partial reservations as compensation.
    """
    if __package__:
        from .battle_admission import admit_battle
        from .battle_reward_persistence import _validate_identity
    else:
        from battle_admission import admit_battle
        from battle_reward_persistence import _validate_identity
    for uid in (host_id, guest_id):
        _validate_identity(uid, completion_id, receipt_limit)
    if host_id == guest_id:
        raise ValueError('Distinct participants required')
    accounts = [await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}})
                for uid in (host_id, guest_id)]
    if not all(accounts):
        return {'status': 'inactive'}
    if (guest_id in (accounts[0].get('blocked_user_ids') or [])
            or host_id in (accounts[1].get('blocked_user_ids') or [])):
        return {'status': 'blocked'}
    bound = await bind_battle_room(bindings, completion_id)
    if bound['status'] != 'bound':
        return bound
    # admit_battle independently rechecks account/block/safety state and reserves
    # capacity using this exact UUID. It never trusts the earlier account reads.
    admitted = await admit_battle(admissions, users, completion_id, host_id, guest_id,
                                 receipt_limit=receipt_limit, expected_safety_tokens=expected_safety_tokens)
    if admitted['status'] != 'admitted':
        return admitted
    return {'status': 'admitted', 'room_id': bound['room_id']}


async def read_battle_room(bindings, states, admissions, users, code, user_id):
    """Staged reconnect/read controller; caller supplies authenticated principal.

    Return only public board/role data, never the private UUID or account IDs.
    No state write or reward occurs. Missing history means an admitted empty board;
    malformed history is an explicit error, never silently reset. Membership is
    checked again after the state read to fence deletion/block races.
    """
    if __package__:
        from .battle_game_state import replay_moves
    else:
        from battle_game_state import replay_moves
    resolved = await resolve_battle_room(bindings, admissions, users, code, user_id)
    if resolved['status'] != 'resolved':
        return {'status': 'unavailable'}
    cid = resolved['completion_id']
    journal = await _active_identity(admissions, users, cid, user_id)
    if journal is None:
        return {'status': 'unavailable'}
    document = await states.find_one({'_id': cid})
    if document is None:
        moves = []
    elif (set(document) != {'_id', 'version', 'moves'} or document['_id'] != cid
          or type(document.get('version')) is not int or document['version'] != 1):
        return {'status': 'corrupt_state'}
    else:
        moves = document['moves']
    try:
        state = replay_moves(moves)
    except ValueError:
        return {'status': 'corrupt_state'}
    if await _active_identity(admissions, users, cid, user_id) != journal:
        return {'status': 'unavailable'}
    return {'status': 'available', 'room_id': code.upper(),
            'role': 'host' if user_id == journal['host_id'] else 'guest', 'state': state}


async def move_in_battle_room(bindings, states, admissions, users, code, user_id, expected_revision, col):
    """Staged public-code move controller; never trusts a client UUID or board.

    Persisted move handler independently checks admission/accounts and the exact
    revision. No automatic rebase, automatic retry, outcome or award here.
    """
    if __package__:
        from .battle_game_state import persist_battle_move
    else:
        from battle_game_state import persist_battle_move
    resolved = await resolve_battle_room(bindings, admissions, users, code, user_id)
    if resolved['status'] != 'resolved':
        return {'status': 'unavailable'}
    return await persist_battle_move(states, admissions, users,
        resolved['completion_id'], user_id, expected_revision, col)


"""Staged HTTP adapters; the production server does NOT mount this router.

Activation requires authenticated create/rematch allocation, cancellation and
outcome integration, rendered recovery acceptance, explicit capacity, and a
synchronized backend/frontend rollout with rollback. No environment flag here.
"""
from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field
if __package__:
    from .battle_game_state import finalize_battle
    from .battle_rematch import request_rematch
    from .battle_identity_allocation import allocate_battle_identity, create_request_retirement_status
    from .battle_waiting_room import create_waiting_room, read_owned_waiting_room
    from .battle_room_identity import room_code
    from .battle_room_identity import _valid as valid_binding
    from .battle_waiting_room import join_waiting_room, cancel_waiting_room, _valid as valid_waiting_room
    from .battle_room_identity import read_battle_room, move_in_battle_room
else:
    from battle_game_state import finalize_battle
    from battle_rematch import request_rematch
    from battle_identity_allocation import allocate_battle_identity, create_request_retirement_status
    from battle_waiting_room import create_waiting_room, read_owned_waiting_room
    from battle_room_identity import room_code
    from battle_room_identity import _valid as valid_binding
    from battle_waiting_room import join_waiting_room, cancel_waiting_room, _valid as valid_waiting_room
    from battle_room_identity import read_battle_room, move_in_battle_room


class JoinRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')


class CreateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(strict=True, pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')


class MoveRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(strict=True, ge=0, le=41)
    col: int = Field(strict=True, ge=0, le=6)


def recovery_router(db, require_active_user, *, receipt_limit, allocation_limit, calculate_reward):
    """Explicit dependency injection; principal is never accepted from JSON.

    Pass the application's active-user dependency (including pending-deletion
    rejection). Unknown database acknowledgments propagate; never retry a move
    automatically or substitute process memory. Capacity is a release decision.
    """
    if type(receipt_limit) is not int or receipt_limit < 1:
        raise ValueError('Explicit positive receipt capacity required')
    if type(allocation_limit) is not int or allocation_limit < 1:
        raise ValueError('Explicit positive allocation capacity required')
    if not callable(calculate_reward):
        raise ValueError('Trusted reward calculator required')
    router = APIRouter(prefix='/battle/recovery', tags=['battle-recovery'])

    def response(result, accepted, *, capacity=False):
        status = result['status']
        if status in accepted:
            return result
        if capacity and (status == 'capacity' or
                         (status == 'incomplete' and result.get('reason') == 'capacity')):
            # Retained history, not a temporary rate limit. Do not reveal which
            # participant is full, counts, private IDs, or a fictitious retry time.
            raise HTTPException(409, {'code': 'battle_capacity_exhausted'})
        if status in ('unavailable', 'inactive', 'blocked'):
            raise HTTPException(404, 'Room unavailable')
        if status.startswith('corrupt'):
            raise HTTPException(503, 'Room recovery unavailable')
        raise HTTPException(409, 'Room state changed; refresh before retrying')

    @router.post('/create')
    async def create(body: CreateRequest, user: dict = Depends(require_active_user)):
        allocated = await allocate_battle_identity(db.users, user['id'], body.request_id,
                                                  allocation_limit=allocation_limit)
        response(allocated, ('allocated',), capacity=True)
        cid = allocated['completion_id']
        result = await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms,
                                          db.users, cid, user['id'])
        response(result, ('waiting', 'claimed'))
        # A retry after a guest joined must still return the original public
        # code. Never expose retry journal or completion UUID to a client.
        return {'status': result['status'], 'room_id': room_code(cid)}

    @router.get('/requests/{request_id}')
    async def request_status(request_id: str = Path(pattern=r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
                             user: dict = Depends(require_active_user)):
        result = await create_request_retirement_status(db, user['id'], request_id)
        return response(result, ('retirable', 'pending'))

    @router.post('/{code}/join')
    async def join(body: JoinRequest, code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                   user: dict = Depends(require_active_user)):
        result = await join_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms,
            db.battle_admissions, db.users, code, user['id'], receipt_limit=receipt_limit)
        return response(result, ('admitted',), capacity=True)

    @router.get('/{code}')
    async def read(code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                   user: dict = Depends(require_active_user)):
        result = await read_battle_room(db.battle_room_bindings, db.battle_game_states,
            db.battle_admissions, db.users, code, user['id'])
        return response(result, ('available',))

    @router.get('/{code}/waiting')
    async def waiting_status(code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                             user: dict = Depends(require_active_user)):
        result = await read_owned_waiting_room(db.battle_room_bindings,
            db.battle_waiting_rooms, db.users, code, user['id'])
        return response(result, ('waiting', 'claimed', 'cancelled'))

    @router.post('/{code}/cancel')
    async def cancel(body: JoinRequest, code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                     user: dict = Depends(require_active_user)):
        binding = await db.battle_room_bindings.find_one({'_id': code.upper()})
        if not valid_binding(binding) or binding['_id'] != code.upper():
            raise HTTPException(404, 'Room unavailable')
        room = await db.battle_waiting_rooms.find_one({'_id': binding['completion_id']})
        # A code alone grants no cancellation authority. In particular, a
        # binding without persisted ownership must not let a stranger plant a
        # tombstone while the real host's create operation is in flight.
        if not valid_waiting_room(room) or room['host_id'] != user['id']:
            raise HTTPException(404, 'Room unavailable')
        result = await cancel_waiting_room(db.battle_waiting_rooms, db.users,
                                         binding['completion_id'], user['id'])
        # The helper's CAS arbitrates with join. Claimed/admitted games require
        # a separate outcome-aware cancellation protocol; never revert them.
        response(result, ('cancelled',))
        return {'status': 'cancelled'}

    @router.post('/{code}/moves')
    async def move(body: MoveRequest, code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                   user: dict = Depends(require_active_user)):
        result = await move_in_battle_room(db.battle_room_bindings, db.battle_game_states,
            db.battle_admissions, db.users, code, user['id'], body.revision, body.col)
        return response(result, ('persisted', 'replayed'))
    @router.post('/{code}/rematch')
    async def rematch(body: JoinRequest, code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                      user: dict = Depends(require_active_user)):
        result = await request_rematch(db.battle_room_bindings, db.battle_rematches,
            db.battle_game_states, db.battle_admissions, db.users, code, user['id'],
            receipt_limit=receipt_limit)
        return response(result, ('waiting', 'admitted'), capacity=True)

    @router.post('/{code}/complete')
    async def complete(body: JoinRequest, code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                       user: dict = Depends(require_active_user)):
        binding = await db.battle_room_bindings.find_one({'_id': code.upper()})
        if not valid_binding(binding) or binding['_id'] != code.upper():
            raise HTTPException(404, 'Room unavailable')
        # Do not use the gameplay lookup: an earned outcome can still settle
        # after blocking. Finalization independently proves current caller and
        # stored membership/outcome; it cannot reopen play or create a new award
        # for an inactive game. Never accept client outcomes or reward amounts.
        result = await finalize_battle(db.battle_game_states, db.battle_admissions,
            db.battle_completions, db.users, binding['completion_id'], user['id'],
            calculate_reward, receipt_limit=receipt_limit, decisions=db.battle_outcome_decisions)
        response(result, ('resolved',))
        # Internal participant receipts contain private UUIDs. Clients refresh
        # their own profile for balances; do not serialize settlement internals.
        return {'status': 'resolved'}
    return router


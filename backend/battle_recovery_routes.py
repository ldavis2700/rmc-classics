"""Staged HTTP adapters; the production server does NOT mount this router.

Activation requires authenticated create/rematch allocation, cancellation and
outcome integration, rendered recovery acceptance, explicit capacity, and a
synchronized backend/frontend rollout with rollback. No environment flag here.
"""
from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict, Field
if __package__:
    from .battle_waiting_room import join_waiting_room
    from .battle_room_identity import read_battle_room, move_in_battle_room
else:
    from battle_waiting_room import join_waiting_room
    from battle_room_identity import read_battle_room, move_in_battle_room


class JoinRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')


class MoveRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(strict=True, ge=0, le=41)
    col: int = Field(strict=True, ge=0, le=6)


def recovery_router(db, require_active_user, *, receipt_limit):
    """Explicit dependency injection; principal is never accepted from JSON.

    Pass the application's active-user dependency (including pending-deletion
    rejection). Unknown database acknowledgments propagate; never retry a move
    automatically or substitute process memory. Capacity is a release decision.
    """
    if type(receipt_limit) is not int or receipt_limit < 1:
        raise ValueError('Explicit positive receipt capacity required')
    router = APIRouter(prefix='/battle/recovery', tags=['battle-recovery'])

    def response(result, accepted):
        status = result['status']
        if status in accepted:
            return result
        if status in ('unavailable', 'inactive', 'blocked'):
            raise HTTPException(404, 'Room unavailable')
        if status.startswith('corrupt'):
            raise HTTPException(503, 'Room recovery unavailable')
        raise HTTPException(409, 'Room state changed; refresh before retrying')

    @router.post('/{code}/join')
    async def join(body: JoinRequest, code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                   user: dict = Depends(require_active_user)):
        result = await join_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms,
            db.battle_admissions, db.users, code, user['id'], receipt_limit=receipt_limit)
        return response(result, ('admitted',))

    @router.get('/{code}')
    async def read(code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                   user: dict = Depends(require_active_user)):
        result = await read_battle_room(db.battle_room_bindings, db.battle_game_states,
            db.battle_admissions, db.users, code, user['id'])
        return response(result, ('available',))

    @router.post('/{code}/moves')
    async def move(body: MoveRequest, code: str = Path(pattern=r'^[0-9A-Fa-f]{6}$'),
                   user: dict = Depends(require_active_user)):
        result = await move_in_battle_room(db.battle_room_bindings, db.battle_game_states,
            db.battle_admissions, db.users, code, user['id'], body.revision, body.col)
        return response(result, ('persisted', 'replayed'))
    return router

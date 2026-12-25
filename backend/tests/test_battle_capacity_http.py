"""Capacity errors preserve durable recovery fences and reveal no player data."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from test_battle_bound_admission import server, CID, OTHER

EXPECTED = {'detail': {'code': 'battle_capacity_exhausted'}}


@pytest.mark.parametrize('operation', ['create', 'join', 'rematch'])
def test_capacity_keeps_identity_and_returns_public_code(server, operation):
    from battle_recovery_routes import recovery_router
    from battle_waiting_room import create_waiting_room, join_waiting_room
    from battle_room_identity import move_in_battle_room

    async def run():
        db = server.db
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
        if operation == 'create':
            await db.users.update_one({'id': 'host'}, {'$set': {
                'battle_create_requests': {OTHER: {'version': 1, 'completion_id': CID}}}})
            await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms, db.users, CID, 'host')
            principal = 'host'
            path, body = '/create', {'request_id': CID}
        else:
            await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms, db.users, CID, 'host')
            principal = 'guest'
            if operation == 'join':
                await db.users.update_one({'id': 'guest'}, {'$set': {'battle_reward_receipts': {
                    OTHER: {'version': 1, 'completion_id': OTHER, 'status': 'reserved'}}}})
                path, body = '/ABCDEF/join', {}
            else:
                await join_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms,
                    db.battle_admissions, db.users, 'ABCDEF', 'guest', receipt_limit=1)
                for revision, col in enumerate([0, 1, 0, 1, 0, 1, 0]):
                    result = await move_in_battle_room(db.battle_room_bindings, db.battle_game_states,
                        db.battle_admissions, db.users, 'ABCDEF', 'host' if revision % 2 == 0 else 'guest', revision, col)
                    assert result['status'] == 'persisted'
                from battle_rematch import request_rematch
                assert await request_rematch(db.battle_room_bindings, db.battle_rematches,
                    db.battle_game_states, db.battle_admissions, db.users, 'ABCDEF', 'host', receipt_limit=1) == {'status': 'waiting'}
                path, body = '/ABCDEF/rematch', {}
        app = FastAPI()
        async def active_user(): return {'id': principal}
        app.include_router(recovery_router(db, active_user, receipt_limit=1,
            allocation_limit=1, calculate_reward=lambda *args: None))
        async def snapshot():
            names = ['users', 'battle_room_bindings', 'battle_waiting_rooms',
                     'battle_admissions', 'battle_rematches', 'battle_game_states']
            return {name: deepcopy(await db[name].find({}).to_list(length=100)) for name in names}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fixture') as client:
            first = await client.post('/battle/recovery' + path, json=body)
            assert first.status_code == 409
            assert first.json() == EXPECTED
            assert 'retry-after' not in first.headers
            saved = await snapshot()
            for _ in range(2):
                retry = await client.post('/battle/recovery' + path, json=body)
                assert retry.status_code == 409 and retry.json() == EXPECTED
                assert await snapshot() == saved
            if operation == 'create':
                # Existing requests still replay at capacity, without a new allocation.
                replay = await client.post('/battle/recovery/create', json={'request_id': OTHER})
                assert replay.status_code == 200
                assert replay.json() == {'status': 'waiting', 'room_id': 'ABCDEF'}
                assert await snapshot() == saved
    asyncio.run(run())


@pytest.mark.parametrize('result,code', [
    ({'status': 'contended'}, 409),
    ({'status': 'incomplete', 'reason': 'contended'}, 409),
    ({'status': 'incomplete'}, 409),
    ({'status': 'unavailable', 'reason': 'capacity'}, 404),
    ({'status': 'corrupt_allocations'}, 503),
])
def test_other_failures_are_not_mislabeled_as_capacity(monkeypatch, result, code):
    from backend import battle_recovery_routes as routes
    async def allocate(*args, **kwargs): return result
    monkeypatch.setattr(routes, 'allocate_battle_identity', allocate)
    app = FastAPI()
    async def active_user(): return {'id': 'host'}
    app.include_router(routes.recovery_router(SimpleNamespace(users=None), active_user,
        receipt_limit=1, allocation_limit=1, calculate_reward=lambda *args: None))
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://fixture') as client:
            response = await client.post('/battle/recovery/create', json={'request_id': CID})
            assert response.status_code == code
            assert isinstance(response.json()['detail'], str)
    asyncio.run(run())

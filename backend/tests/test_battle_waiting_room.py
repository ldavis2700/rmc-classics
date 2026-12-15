"""Staged waiting ownership; reuse these cases against disposable Mongo in CI."""
import asyncio
import pytest
from test_battle_bound_admission import server, CID, OTHER

@pytest.mark.parametrize('phase', ['none', 'before', 'after', 'cancel_inflight', 'delete_inflight', 'delete_after'])
def test_waiting_room_recovery_and_cancellation(server, phase):
    from battle_waiting_room import create_waiting_room, cancel_waiting_room, redact_waiting_host
    from pymongo.errors import AutoReconnect
    async def run():
        db = server.db
        rooms = db.battle_waiting_rooms
        await db.users.insert_one({'id': 'host'})
        class Interrupted:
            def __getattr__(self, key): return getattr(rooms, key)
            async def insert_one(self, doc):
                if phase == 'before': raise AutoReconnect('before')
                if phase == 'cancel_inflight':
                    await cancel_waiting_room(rooms, db.users, CID, 'host')
                if phase == 'delete_inflight':
                    await db.users.delete_one({'id': 'host'})
                    await redact_waiting_host(rooms, 'host')
                result = await rooms.insert_one(doc)
                if phase == 'delete_after':
                    await db.users.delete_one({'id': 'host'})
                if phase in ('after', 'delete_after'): raise AutoReconnect('after')
                return result
        async def create(collection):
            return await create_waiting_room(db.battle_room_bindings, collection, db.users, CID, 'host')
        if phase in ('before', 'after', 'delete_after'):
            with pytest.raises(AutoReconnect): await create(Interrupted())
        else:
            first = await create(Interrupted())
            assert first['status'] == ('cancelled' if phase == 'cancel_inflight' else 'inactive' if phase == 'delete_inflight' else 'waiting')
        for _ in range(2):
            result = await create(rooms)
            assert result['status'] == ('inactive' if phase.startswith('delete_') else 'cancelled' if phase == 'cancel_inflight' else 'waiting')
        if phase.startswith('delete_'):
            assert await rooms.find_one({'_id': CID}) == {'_id': CID, 'version': 1, 'host_id': None, 'status': 'cancelled'}
        else:
            assert await cancel_waiting_room(rooms, db.users, CID, 'host') == {'status': 'cancelled'}
            assert (await create(rooms))['status'] == 'cancelled'
        assert await db.battle_room_bindings.count_documents({}) == 1
        assert await rooms.count_documents({}) == 1
        assert await db.battle_admissions.count_documents({}) == 0
    asyncio.run(run())

@pytest.mark.parametrize('gate', ['owner', 'collision', 'corrupt', 'redacted', 'pending'])
def test_waiting_room_identity_is_not_reassigned(server, gate):
    from battle_waiting_room import create_waiting_room, cancel_waiting_room
    from battle_room_identity import bind_battle_room
    async def run():
        db = server.db
        rooms = db.battle_waiting_rooms
        await db.users.insert_one({'id': 'host', 'account_deletion_pending': gate == 'pending'})
        if gate == 'collision': await bind_battle_room(db.battle_room_bindings, OTHER)
        if gate in ('owner', 'corrupt', 'redacted'):
            await rooms.insert_one({'_id': CID, 'version': True if gate == 'corrupt' else 1,
                'host_id': None if gate == 'redacted' else 'other', 'status': 'cancelled' if gate == 'redacted' else 'waiting'})
        before = await rooms.find_one({'_id': CID})
        result = await create_waiting_room(db.battle_room_bindings, rooms, db.users, CID, 'host')
        assert result['status'] == {'owner':'owner_conflict','collision':'collision','corrupt':'corrupt_room','redacted':'cancelled','pending':'inactive'}[gate]
        if gate in ('owner', 'corrupt'):
            assert (await cancel_waiting_room(rooms, db.users, CID, 'host'))['status'] == ('owner_conflict' if gate == 'owner' else 'corrupt_room')
        assert await rooms.find_one({'_id': CID}) == before
    asyncio.run(run())

@pytest.mark.parametrize('phase', ['before', 'during'])
def test_waiting_cancellation_does_not_retain_deleted_host(server, phase):
    from battle_waiting_room import cancel_waiting_room
    async def run():
        db = server.db
        if phase == 'during': await db.users.insert_one({'id': 'host'})
        rooms = db.battle_waiting_rooms
        class Deleted:
            def __getattr__(self, key): return getattr(rooms, key)
            async def insert_one(self, document):
                await db.users.delete_one({'id': 'host'})
                return await rooms.insert_one(document)
        assert await cancel_waiting_room(Deleted(), db.users, CID, 'host') == {'status': 'cancelled'}
        assert await rooms.find_one({'_id': CID}) == {'_id': CID, 'version': 1, 'host_id': None, 'status': 'cancelled'}
    asyncio.run(run())

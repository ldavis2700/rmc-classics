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

@pytest.mark.parametrize('failure', ['none', 'before', 'after'])
def test_waiting_cleanup_is_bounded_and_resumes(server, monkeypatch, failure):
    from battle_waiting_room import reconcile_waiting_hosts
    from pymongo.errors import AutoReconnect
    async def run():
        db = server.db
        rooms = db.battle_waiting_rooms
        ids = ['abcdef00-0000-4000-8000-00000000000' + str(i) for i in range(1,5)]
        await db.users.insert_one({'id': 'active'})
        await rooms.insert_many([{'_id': cid, 'version': True if i == 3 else 1,
            'host_id': 'active' if i == 2 else 'gone', 'status': 'waiting'} for i,cid in enumerate(ids)])
        original = rooms.update_one
        interrupted = False
        async def update(query, change, *a, **k):
            nonlocal interrupted
            if failure != 'none' and not interrupted:
                interrupted = True
                if failure == 'before': raise AutoReconnect('before')
                await original(query, change, *a, **k)
                raise AutoReconnect('after')
            return await original(query, change, *a, **k)
        monkeypatch.setattr(rooms, 'update_one', update)
        if failure != 'none':
            with pytest.raises(AutoReconnect): await reconcile_waiting_hosts(rooms, db.users, limit=1)
        first = await reconcile_waiting_hosts(rooms, db.users, limit=1)
        assert first == {'checked': 1, 'invalid': 0, 'next_cursor': ids[0], 'pass_complete': False}
        assert (await rooms.find_one({'_id': ids[1]}))['host_id'] == 'gone'
        second = await reconcile_waiting_hosts(rooms, db.users, limit=3, after_id=first['next_cursor'])
        assert second == {'checked': 2, 'invalid': 1, 'next_cursor': None, 'pass_complete': True}
        assert (await rooms.find_one({'_id': ids[1]}))['host_id'] is None
        assert (await rooms.find_one({'_id': ids[2]}))['host_id'] == 'active'
        assert (await rooms.find_one({'_id': ids[3]}))['host_id'] == 'gone'
        assert await rooms.count_documents({}) == 4
        for limit in (0, 101, True):
            with pytest.raises(ValueError): await reconcile_waiting_hosts(rooms, db.users, limit=limit)
    asyncio.run(run())


@pytest.mark.parametrize('gate', ['normal', 'before', 'after', 'cancel_race', 'delete_race',
    'blocked', 'pending', 'self', 'capacity', 'competing', 'corrupt', 'missing'])
def test_waiting_join_selects_one_durable_pair(server, gate):
    from battle_waiting_room import create_waiting_room, cancel_waiting_room, join_waiting_room, redact_waiting_host
    from pymongo.errors import AutoReconnect
    async def run():
        db = server.db
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest', 'other')])
        assert (await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms, db.users, CID, 'host'))['status'] == 'waiting'
        if gate == 'blocked': await db.users.update_one({'id': 'host'}, {'$set': {'blocked_user_ids': ['guest']}})
        if gate == 'pending': await db.users.update_one({'id': 'guest'}, {'$set': {'account_deletion_pending': True}})
        if gate == 'corrupt': await db.battle_waiting_rooms.update_one({'_id': CID}, {'$set': {'version': True}})
        if gate == 'missing': await db.battle_room_bindings.delete_one({'_id': 'ABCDEF'})
        if gate == 'capacity':
            from battle_reward_persistence import reserve_battle_reward
            assert (await reserve_battle_reward(db.users, 'host', OTHER, receipt_limit=1))['status'] == 'reserved'
        rooms = db.battle_waiting_rooms
        class Interrupted:
            def __getattr__(self, key): return getattr(rooms, key)
            async def update_one(self, query, change):
                if gate == 'before': raise AutoReconnect('before claim')
                if gate == 'cancel_race': await cancel_waiting_room(rooms, db.users, CID, 'host')
                if gate == 'delete_race':
                    await db.users.delete_one({'id': 'host'})
                    await redact_waiting_host(rooms, 'host')
                result = await rooms.update_one(query, change)
                if gate == 'after': raise AutoReconnect('lost claim acknowledgment')
                return result
        async def join(collection, guest='guest'):
            return await join_waiting_room(db.battle_room_bindings, collection, db.battle_admissions,
                db.users, 'abcdef', guest, receipt_limit=1)
        if gate in ('before', 'after'):
            with pytest.raises(AutoReconnect): await join(Interrupted())
            result = await join(rooms)
        elif gate == 'competing':
            results = await asyncio.gather(join(rooms), join(rooms, 'other'))
            assert sorted(r['status'] for r in results) == ['admitted', 'identity_conflict']
            selected = await db.battle_admissions.find_one({'_id': CID})
            assert (await join(rooms, selected['guest_id']))['status'] == 'admitted'
            loser = 'other' if selected['guest_id'] == 'guest' else 'guest'
            assert not (await db.users.find_one({'id': loser})).get('battle_reward_receipts')
            result = {'status': 'admitted', 'room_id': 'ABCDEF'}
        else:
            result = await join(Interrupted(), 'host' if gate == 'self' else 'guest')
        if gate in ('normal', 'before', 'after', 'competing'):
            assert result == {'status': 'admitted', 'room_id': 'ABCDEF'}
            assert await db.battle_admissions.count_documents({}) == 1
            assert (await cancel_waiting_room(rooms, db.users, CID, 'host'))['status'] == 'claimed'
            assert (await create_waiting_room(db.battle_room_bindings, rooms, db.users, CID, 'host'))['status'] == 'claimed'
        elif gate == 'capacity':
            assert result['status'] == 'incomplete'
            assert (await rooms.find_one({'_id': CID}))['status'] == 'claimed'
            assert (await join(rooms, 'other'))['status'] == 'identity_conflict'
        else:
            assert result == {'status': 'unavailable'}
            assert await db.battle_admissions.count_documents({}) == 0
        assert await db.battle_completions.count_documents({}) == 0
    asyncio.run(run())

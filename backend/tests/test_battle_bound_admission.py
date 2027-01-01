"""Staged room/admission integration, reused by HTTP and real-Mongo suites."""
import asyncio
from pathlib import Path
from types import SimpleNamespace
import uuid
import pytest
from mongomock_motor import AsyncMongoMockClient

@pytest.fixture
def server(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    client = AsyncMongoMockClient()
    yield SimpleNamespace(db=client['rmc_bound_test_' + uuid.uuid4().hex])
    client.close()

CID = 'abcdef00-0000-4000-8000-000000000001'
OTHER = 'abcdef00-0000-4000-8000-000000000002'

@pytest.mark.parametrize('interruption', ['none', 'before_binding', 'after_binding', 'before_admission', 'after_admission'])
def test_bound_admission_recovers_same_identity(server, interruption):
    from battle_room_identity import admit_bound_battle, resolve_battle_room
    from pymongo.errors import AutoReconnect
    async def run():
        db = server.db
        await db.users.insert_many([{'id': 'host'}, {'id': 'guest'}])
        class Interrupted:
            def __init__(self, collection, phase):
                self.collection, self.phase = collection, phase
            def __getattr__(self, key):
                return getattr(self.collection, key)
            async def insert_one(self, document):
                if interruption == 'before_' + self.phase:
                    raise AutoReconnect('synthetic before write')
                result = await self.collection.insert_one(document)
                if interruption == 'after_' + self.phase:
                    raise AutoReconnect('synthetic lost ack')
                return result
        async def admit(bindings, admissions):
            return await admit_bound_battle(bindings, admissions, db.users, CID, 'host', 'guest', receipt_limit=1)
        if interruption != 'none':
            with pytest.raises(AutoReconnect):
                await admit(Interrupted(db.battle_room_bindings, 'binding'), Interrupted(db.battle_admissions, 'admission'))
            assert await db.users.count_documents({'battle_reward_receipts': {'$exists': True}}) == 0
        for _ in range(2):
            assert await admit(db.battle_room_bindings, db.battle_admissions) == {'status': 'admitted', 'room_id': 'ABCDEF'}
        for uid in ('host', 'guest'):
            assert (await db.users.find_one({'id': uid}))['battle_reward_receipts'] == {CID: {'version': 1, 'completion_id': CID, 'status': 'reserved'}}
            assert await resolve_battle_room(db.battle_room_bindings, db.battle_admissions, db.users, 'ABCDEF', uid) == {'status': 'resolved', 'completion_id': CID}
        assert await db.battle_admissions.count_documents({}) == 1
        assert await db.battle_room_bindings.count_documents({}) == 1
        assert await db.battle_completions.count_documents({}) == 0
    asyncio.run(run())

@pytest.mark.parametrize('gate', ['collision', 'corrupt', 'capacity', 'deleted', 'blocked', 'cancelled', 'identity_conflict', 'delete_after_binding'])
def test_bound_admission_failures_preserve_identity(server, gate):
    from battle_room_identity import admit_bound_battle, bind_battle_room
    async def run():
        db = server.db
        await db.users.insert_many([{'id': 'host'}, {'id': 'guest'}, {'id': 'other'}])
        if gate == 'collision':
            await bind_battle_room(db.battle_room_bindings, OTHER)
        elif gate == 'corrupt':
            await db.battle_room_bindings.insert_one({'_id': 'ABCDEF', 'version': True, 'completion_id': CID})
        elif gate == 'capacity':
            await db.users.update_one({'id': 'host'}, {'$set': {'battle_reward_receipts': {OTHER: {'version': 1, 'completion_id': OTHER, 'status': 'reserved'}}}})
        elif gate == 'deleted':
            await db.users.delete_one({'id': 'host'})
        elif gate == 'blocked':
            await db.users.update_one({'id': 'guest'}, {'$set': {'blocked_user_ids': ['host']}})
        elif gate in ('cancelled', 'identity_conflict'):
            await db.battle_admissions.insert_one({'_id': CID, 'version': 1, 'host_id': 'host', 'guest_id': 'other' if gate == 'identity_conflict' else 'guest', 'status': 'cancelled' if gate == 'cancelled' else 'admitted'})
        class DeleteAfterBinding:
            async def insert_one(self, document):
                result = await db.battle_room_bindings.insert_one(document)
                await db.users.delete_one({'id': 'host'})
                return result
        bindings = DeleteAfterBinding() if gate == 'delete_after_binding' else db.battle_room_bindings
        result = await admit_bound_battle(bindings, db.battle_admissions, db.users, CID, 'host', 'guest', receipt_limit=1)
        expected = {'collision':'collision', 'corrupt':'corrupt_binding', 'capacity':'incomplete', 'deleted':'inactive', 'blocked':'blocked', 'cancelled':'cancelled', 'identity_conflict':'identity_conflict', 'delete_after_binding':'inactive'}
        assert result['status'] == expected[gate]
        assert 'room_id' not in result
        for user in await db.users.find({}).to_list(length=3):
            assert CID not in user.get('battle_reward_receipts', {})
        assert await db.battle_completions.count_documents({}) == 0
        if gate == 'collision':
            assert (await db.battle_room_bindings.find_one({'_id': 'ABCDEF'}))['completion_id'] == OTHER
            assert await db.battle_admissions.count_documents({}) == 0
    asyncio.run(run())

@pytest.mark.parametrize('same_id', [False, True])
def test_bound_admission_concurrent_start(server, same_id):
    from battle_room_identity import admit_bound_battle
    async def run():
        db = server.db
        await db.users.insert_many([{'id': 'host'}, {'id': 'guest'}])
        ids = [CID, CID if same_id else OTHER] * 3
        results = await asyncio.gather(*(admit_bound_battle(db.battle_room_bindings,
            db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1) for cid in ids))
        assert sum(r['status'] == 'collision' for r in results) == (0 if same_id else 3)
        assert all(r['status'] in ('admitted', 'collision') for r in results)
        saved = await db.battle_room_bindings.find_one({'_id': 'ABCDEF'})
        winner = saved['completion_id']
        assert await db.battle_admissions.count_documents({}) == 1
        assert (await db.battle_admissions.find_one({'_id': winner}))['status'] == 'admitted'
        for uid in ('host', 'guest'):
            assert set((await db.users.find_one({'id': uid}))['battle_reward_receipts']) == {winner}
    asyncio.run(run())

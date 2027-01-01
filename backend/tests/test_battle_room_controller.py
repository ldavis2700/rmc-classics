"""Public-code controllers reuse persisted membership and board history."""
import asyncio
import pytest
from test_battle_bound_admission import server, CID

@pytest.mark.parametrize('gate', ['normal', 'stranger', 'deleted', 'pending', 'blocked',
    'cancelled', 'corrupt', 'illegal_history', 'delete_during_read', 'block_during_move'])
def test_room_controller_reconnect_and_move(server, gate):
    from battle_waiting_room import create_waiting_room, join_waiting_room
    from battle_room_identity import read_battle_room, move_in_battle_room
    async def run():
        db = server.db
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host','guest','stranger')])
        await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms, db.users, CID, 'host')
        assert (await join_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms,
            db.battle_admissions, db.users, 'abcdef', 'guest', receipt_limit=2))['status'] == 'admitted'
        states = db.battle_game_states
        async def read(uid='host', collection=None):
            return await read_battle_room(db.battle_room_bindings, states if collection is None else collection,
                db.battle_admissions, db.users, 'abcdef', uid)
        async def move(uid, rev, col, bindings=None):
            return await move_in_battle_room(db.battle_room_bindings if bindings is None else bindings, states,
                db.battle_admissions, db.users, 'abcdef', uid, rev, col)
        empty = await read()
        assert empty['state']['revision'] == 0 and empty['role'] == 'host'
        assert await states.count_documents({}) == 0
        assert await move('host', 0, 3) == {'status': 'persisted'}
        snapshot = await states.find_one({'_id': CID})
        if gate == 'deleted': await db.users.delete_one({'id':'guest'})
        if gate == 'pending': await db.users.update_one({'id':'guest'}, {'$set':{'account_deletion_pending':True}})
        if gate == 'blocked': await db.users.update_one({'id':'host'}, {'$set':{'blocked_user_ids':['guest']}})
        if gate == 'cancelled': await db.battle_admissions.update_one({'_id':CID}, {'$set':{'status':'cancelled'}})
        if gate == 'corrupt': await states.update_one({'_id':CID}, {'$set':{'version':True}})
        if gate == 'illegal_history': await states.update_one({'_id':CID}, {'$set':{'moves':[True]}})
        if gate == 'delete_during_read':
            class Deleted:
                async def find_one(self, query):
                    result = await states.find_one(query)
                    await db.users.delete_one({'id':'guest'})
                    return result
            assert await read(collection=Deleted()) == {'status':'unavailable'}
        elif gate == 'block_during_move':
            class Blocked:
                async def find_one(self, query):
                    result = await db.battle_room_bindings.find_one(query)
                    await db.users.update_one({'id':'host'}, {'$set':{'blocked_user_ids':['guest']}})
                    return result
            assert await move('guest',1,2,bindings=Blocked()) == {'status':'unavailable'}
        elif gate in ('stranger','deleted','pending','blocked','cancelled'):
            uid = 'stranger' if gate == 'stranger' else 'host'
            assert await read(uid) == {'status':'unavailable'}
            assert await move(uid,0,3) == {'status':'unavailable'}
        elif gate in ('corrupt','illegal_history'):
            assert await read() == {'status':'corrupt_state'}
            assert await move('guest',1,2) == {'status':'corrupt_state'}
        else:
            public = await read('guest')
            assert set(public) == {'status','room_id','role','state'}
            assert public['room_id'] == 'ABCDEF' and public['role'] == 'guest'
            assert public['state']['revision'] == 1 and public['state']['board'][5][3] == 1
            assert await move('host',0,3) == {'status':'replayed'}
            assert await move('host',0,2) == {'status':'revision_conflict'}
            assert await move('host',1,2) == {'status':'wrong_turn'}
            assert await states.find_one({'_id':CID}) == snapshot
            assert await move('guest',1,2) == {'status':'persisted'}
            assert (await read())['state']['revision'] == 2
        if gate not in ('normal','corrupt','illegal_history'):
            assert await states.find_one({'_id':CID}) == snapshot
        assert await db.battle_completions.count_documents({}) == 0
        assert all(u['xp'] == 0 for u in await db.users.find({}).to_list(10))
    asyncio.run(run())

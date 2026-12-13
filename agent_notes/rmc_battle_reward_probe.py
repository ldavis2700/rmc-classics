"""Known-failure acceptance probe; run explicitly, not part of green release CI.

python -m pytest agent_notes/rmc_battle_reward_probe.py -q
Uses only synthetic accounts, in-process HTTP and mongomock via existing fixtures.
Assertions describe required safe behavior; failures must block a claimed repair.
"""
import asyncio
from copy import deepcopy
from pathlib import Path
import sys

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend' / 'tests'))
from test_password_boundary_http import server, payload, install_score_update_hook
from test_battle_websocket_unit import playing_room


@pytest.mark.parametrize('interruption', ['score', 'pending_deletion'])
def test_battle_award_preserves_concurrent_account_change(server, monkeypatch, interruption):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 100})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = []
            for role in ('host', 'guest'):
                r = await client.post('/api/auth/register', json=payload('battle-probe-fixture', role + '@example.com'))
                assert r.status_code == 200
                accounts.append(r.json())
            host, guest = accounts
            uid = host['user']['id']
            headers = {'Authorization': 'Bearer ' + host['token']}
            room = playing_room()
            room.update(host_id=uid, guest_id=guest['user']['id'], moves=6)
            room['board'][5][:3] = [1, 1, 1]
            room['board'][4][:3] = [2, 2, 2]
            server._battle_rooms[room['id']] = room
            users = server.db.users
            original = users.update_one
            interrupted = False
            concurrent = None
            pending_snapshot = None
            async def interleave(query, update, *args, **kwargs):
                nonlocal interrupted, concurrent, pending_snapshot
                # This probe deliberately targets the currently audited writer.
                if query.get('id') == uid and 'stats' not in query and 'stats' in update.get('$set', {}) and not interrupted:
                    interrupted = True
                    if interruption == 'score':
                        concurrent = await client.post('/api/games/submit', headers=headers,
                            json={'game_id': 'chess', 'won': True, 'score': 7})
                        assert concurrent.status_code == 200
                    else:
                        await original({'id': uid}, {'$set': {'account_deletion_pending': True}})
                        pending_snapshot = deepcopy(await users.find_one({'id': uid}))
                return await original(query, update, *args, **kwargs)
            install_score_update_hook(server, monkeypatch, interleave)
            response = await client.post('/api/battle/' + room['id'] + '/move', headers=headers, json={'col': 3})
            assert interrupted, 'Update probe to match the repaired persistence boundary before claiming acceptance'
            assert response.status_code == 200
            assert room['status'] == 'ended' and room['winner'] == 'host'
            stored = await users.find_one({'id': uid})
            if interruption == 'pending_deletion':
                assert stored == pending_snapshot, 'Battle mutated an account after deletion became pending'
            else:
                assert stored['stats']['chess']['wins'] == 1, 'Battle erased the completed chess win'
                assert stored['stats']['connect4']['wins'] == 1
                assert stored['total_wins'] == stored['total_plays'] == 2
                assert stored['xp'] == 30 + concurrent.json()['xp_gained']
                assert {'first_win', 'chess_win', 'battle_win'} <= set(stored['badges'])
                assert stored['daily']['progress'] == 1
                assert await server.db.game_events.count_documents({'user_id': uid}) == 1
    asyncio.run(run())


def test_interrupted_battle_award_cannot_be_safely_recovered_by_repeating_helper(server, monkeypatch):
    """Required recovery invariant; fails until per-participant recovery is safe."""
    async def run():
        await server.startup()
        transport = httpx.ASGITransport(app=server.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url='http://test') as client:
            accounts = []
            for role in ('host', 'guest'):
                r = await client.post('/api/auth/register', json=payload('interrupted-award-fixture', role + '@example.com'))
                assert r.status_code == 200
                accounts.append(r.json())
            host, guest = accounts
            room = playing_room()
            room.update(host_id=host['user']['id'], guest_id=guest['user']['id'], moves=6)
            room['board'][5][:3] = [1, 1, 1]
            room['board'][4][:3] = [2, 2, 2]
            server._battle_rooms[room['id']] = room
            users = server.db.users
            original = users.update_one
            interrupted = False
            async def interleave(query, update, *args, **kwargs):
                nonlocal interrupted
                if query.get('id') == guest['user']['id'] and 'stats' in update.get('$set', {}) and not interrupted:
                    interrupted = True
                    raise RuntimeError('synthetic failure before second participant write')
                return await original(query, update, *args, **kwargs)
            install_score_update_hook(server, monkeypatch, interleave)
            headers = {'Authorization': 'Bearer ' + host['token']}
            response = await client.post('/api/battle/' + room['id'] + '/move', headers=headers, json={'col': 3})
            assert interrupted and response.status_code == 500
            assert room['status'] == 'ended'
            host_before = await users.find_one({'id': host['user']['id']})
            guest_before = await users.find_one({'id': guest['user']['id']})
            assert host_before['xp'] == 30 and guest_before['xp'] == 0
            retry = await client.post('/api/battle/' + room['id'] + '/move', headers=headers, json={'col': 3})
            assert retry.status_code == 400
            # Negative control: operator-style helper replay is not a safe fix.
            await server._award_battle_result(room)
            guest_after = await users.find_one({'id': guest['user']['id']})
            assert guest_after['xp'] == 5
            host_after = await users.find_one({'id': host['user']['id']})
            assert host_after == host_before, 'Recovery duplicated the already committed first participant award'
    asyncio.run(run())

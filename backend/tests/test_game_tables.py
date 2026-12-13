"""Authenticated HTTP/table integration tests against isolated MongoDB state.

Set RMC_TEST_MONGO_URL to run against a disposable real MongoDB database; otherwise
mongomock-motor is sufficient for ordinary turn/privacy checks.
"""
import asyncio
import ast
from copy import deepcopy
import os
from pathlib import Path
import sys
import time
import uuid
from unittest.mock import patch

from fastapi import APIRouter, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from game_tables import TableService, MatchIn, TableMoveIn, mount_table_routes
from table_rules import legal_actions, computer_action


async def database():
    if os.environ.get("RMC_TEST_MONGO_URL"):
        from motor.motor_asyncio import AsyncIOMotorClient
        client = AsyncIOMotorClient(os.environ["RMC_TEST_MONGO_URL"])
    else:
        from mongomock_motor import AsyncMongoMockClient
        client = AsyncMongoMockClient()
    db = client[f"rmc_test_{uuid.uuid4().hex}"]
    users = [{"id": f"test-{i}", "name": f"Player {i}", "blocked_user_ids": []} for i in range(8)]
    await db.users.insert_many(deepcopy(users))
    service = TableService(db, lambda u, fallback: u.get("name", fallback))
    await service.indexes()
    return client, db, users, service


def startup_for(db, service):
    tree = ast.parse((Path(__file__).resolve().parents[1] / "server.py").read_text())
    functions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and node.name in ("validate_startup_configuration", "startup")]
    assert len(functions) == 2
    for node in functions:
        node.decorator_list = []
    namespace = {"os": os, "db": db, "table_service": service}
    exec(compile(ast.Module(body=functions, type_ignores=[]), "server.py", "exec"), namespace)
    return namespace["startup"]


@pytest.mark.parametrize("game,capacity", [("dominoes", 2), ("spades", 4)])
def test_full_startup_repeatedly_preserves_active_tables_and_existing_records(game, capacity):
    """Restart acceptance on disposable state; not proof of a production restore."""
    async def run():
        client, db, users, service = await database()
        try:
            await db.users.update_one({"id": users[0]["id"]}, {"$set": {
                "email": "continuity@example.invalid", "xp": 83,
                "password_hash": "synthetic-preserved-hash", "freezes_available": 3}})
            # Real Mongo's unique email index permits only one missing email.
            for index, user in enumerate(users[1:], 1):
                await db.users.update_one({"id": user["id"]}, {"$set": {"email": f"fixture-{index}@example.invalid"}})
            await db.iap_events.insert_one({"event_id": "fixture-purchase", "user_id": users[0]["id"], "credited": 5})
            await db.game_events.insert_one({"user_id": users[0]["id"], "score": 17})
            room = await service.match(MatchIn(game=game), users[0])
            for user in users[1:capacity]:
                await service.join(room["id"], user)
            collections = ("users", "iap_events", "game_events", "game_tables")
            before = {name: await db[name].find({}).sort("_id", 1).to_list(100) for name in collections}
            restored = TableService(db, lambda u, fallback: u.get("name", fallback))
            startup = startup_for(db, restored)
            with patch.dict(os.environ, {"JWT_SECRET": "isolated-startup-fixture"}, clear=True):
                await startup()
                await startup()
            after = {name: await db[name].find({}).sort("_id", 1).to_list(100) for name in collections}
            assert after == before
            indexes = await db.game_tables.index_information()
            assert indexes["one_active_table_per_user"]["unique"] is True
            assert indexes["one_active_table_per_user"]["partialFilterExpression"] == {"active": True}
            assert indexes["purge_at_1"]["expireAfterSeconds"] == 0
            for name in ("users", "iap_events", "game_events"):
                assert all("expireAfterSeconds" not in spec for spec in (await db[name].index_information()).values())
            persisted = await db.game_tables.find_one({"_id": room["id"]})
            actor = persisted["state"]["turn"]
            request = TableMoveIn(version=persisted["version"], **computer_action(persisted["state"], actor))
            result = await restored.move(room["id"], request, users[actor])
            assert result["version"] == persisted["version"] + 1
            with pytest.raises(HTTPException) as caught:
                await service.move(room["id"], request, users[actor])
            assert caught.value.status_code == 409
        finally:
            await client.drop_database(db.name)
            client.close()
    asyncio.run(run())


@pytest.mark.parametrize("conflict", ["duplicate_email", "duplicate_purchase_event"])
def test_startup_rejects_duplicate_recovery_records_without_modifying_them(conflict):
    """Conflicts require explicit recovery; startup must not deduplicate user data."""
    from pymongo.errors import OperationFailure

    async def run():
        client, db, users, service = await database()
        try:
            for index, user in enumerate(users):
                await db.users.update_one({"id": user["id"]}, {"$set": {
                    "email": f"recovery-{index}@example.invalid", "freezes_available": index,
                    "xp": 10 + index, "password_hash": "synthetic-preserved-hash"}})
            # This legacy-account fixture would be disabled by startup if it
            # incorrectly continued after an index failure.
            await db.users.insert_one({"id": "legacy-fixture", "email": "admin@rmc.com",
                                       "disabled": False, "role": "moderation_operator"})
            if conflict == "duplicate_email":
                await db.users.update_one({"id": users[1]["id"]}, {
                    "$set": {"email": "recovery-0@example.invalid"}})
            await db.iap_events.insert_many([
                {"event_id": "recovery-purchase", "user_id": users[0]["id"], "credited": 5},
                {"event_id": "recovery-purchase" if conflict == "duplicate_purchase_event" else "other-purchase",
                 "user_id": users[1]["id"], "credited": 5}])
            room = await service.match(MatchIn(game="dominoes"), users[0])
            await service.join(room["id"], users[1])
            await db.game_events.insert_one({"user_id": users[0]["id"], "score": 17})
            names = ("users", "iap_events", "game_events", "game_tables")
            before = {name: await db[name].find({}).sort("_id", 1).to_list(100) for name in names}
            startup = startup_for(db, service)
            with patch.dict(os.environ, {"JWT_SECRET": "isolated-startup-fixture"}, clear=True):
                # A repeated attempt must still fail, never silently repair data.
                for _ in range(2):
                    with pytest.raises(OperationFailure) as caught:
                        await startup()
                    assert caught.value.code == 11000
                    after = {name: await db[name].find({}).sort("_id", 1).to_list(100) for name in names}
                    assert after == before
        finally:
            await client.drop_database(db.name)
            client.close()
    asyncio.run(run())


@pytest.mark.parametrize("game,capacity", [("dominoes", 2), ("spades", 4)])
def test_matchmaking_private_hands_turns_reconnect_and_stale_writes(game, capacity):
    async def run():
        client, db, users, service = await database()
        try:
            rooms = [await service.match(MatchIn(game=game), user) for user in users[:capacity]]
            assert len({r["id"] for r in rooms}) == 1
            code = rooms[0]["id"]
            views = [await service.get(code, u) for u in users[:capacity]]
            assert all(r["status"] == "playing" for r in views)
            assert all("hands" not in r["state"] and "stock" not in r["state"] for r in views)
            assert all(set(a["state"]["hand"]).isdisjoint(b["state"]["hand"]) for i, a in enumerate(views) for b in views[i+1:])
            outsider = users[capacity]
            with pytest.raises(HTTPException) as exc:
                await service.get(code, outsider)
            assert exc.value.status_code == 403
            before = await db.game_tables.find_one({"_id": code})
            actor = before["state"]["turn"]
            action = computer_action(before["state"], actor)
            request = TableMoveIn(version=before["version"], **action)
            with pytest.raises(HTTPException):
                await service.move(code, request, users[(actor + 1) % capacity])
            result = await service.move(code, request, users[actor])
            with pytest.raises(HTTPException) as exc:
                await service.move(code, request, users[actor])
            assert exc.value.status_code == 409
            restored_service = TableService(db, lambda u, f: u.get("name", f))
            assert await restored_service.join(code, users[actor]) == result
            await service.leave(code, users[actor])
            finished = await service.get(code, users[(actor + 1) % capacity])
            assert finished["status"] == "ended"
            assert finished["state"]["phase"] == "ended"
        finally:
            await client.drop_database(db.name)
            client.close()
    asyncio.run(run())


def test_simultaneous_arrivals_share_table_and_same_user_cannot_double_join():
    async def run():
        client, db, users, service = await database()
        try:
            results = await asyncio.gather(*(service.match(MatchIn(game="spades"), u) for u in users[:4]))
            assert len({r["id"] for r in results}) == 1
            repeated = await asyncio.gather(*(service.match(MatchIn(game="spades"), users[0]) for _ in range(4)))
            assert len({r["id"] for r in repeated}) == 1
            assert await db.game_tables.count_documents({"active": True, "participant_ids": users[0]["id"]}) == 1
        finally:
            await client.drop_database(db.name)
            client.close()
    asyncio.run(run())


def test_private_tables_not_matched_blocking_and_expiry():
    async def run():
        client, db, users, service = await database()
        try:
            private = await service.match(MatchIn(game="dominoes", visibility="private"), users[0])
            public = await service.match(MatchIn(game="dominoes"), users[1])
            assert private["id"] != public["id"]
            await service.leave(public["id"], users[1])
            await db.users.update_one({"id": users[0]["id"]}, {"$set": {"blocked_user_ids": [users[1]["id"]]}})
            with pytest.raises(HTTPException) as exc:
                await service.join(private["id"], users[1])
            assert exc.value.status_code == 403
            assert (await db.game_tables.find_one({"_id": private["id"]}))["status"] == "waiting"
            await db.game_tables.update_one({"_id": private["id"]}, {"$set": {"expires_at": time.time() - 1}})
            fresh = await service.match(MatchIn(game="dominoes"), users[0])
            assert fresh["id"] != private["id"]
            assert (await db.game_tables.find_one({"_id": private["id"]}))["active"] is False
        finally:
            await client.drop_database(db.name)
            client.close()
    asyncio.run(run())


def test_timeout_race_commits_exactly_one_move():
    async def run():
        client, db, users, service = await database()
        try:
            room = await service.match(MatchIn(game="spades"), users[0])
            for user in users[1:4]:
                await service.join(room["id"], user)
            await db.game_tables.update_one({"_id": room["id"]}, {"$set": {"deadline": time.time() - 1}})
            before = await db.game_tables.find_one({"_id": room["id"]})
            await asyncio.gather(*(service.get(room["id"], u) for u in users[:4]))
            after = await db.game_tables.find_one({"_id": room["id"]})
            assert after["version"] == before["version"] + 1
            assert sum(b is not None for b in after["state"]["bids"]) == 1
        finally:
            await client.drop_database(db.name)
            client.close()
    asyncio.run(run())


def test_http_auth_validation_and_hidden_hands():
    from mongomock_motor import AsyncMongoMockClient
    db = AsyncMongoMockClient().test
    async def auth(x_test_user: str = Header(default=None)):
        if x_test_user not in ("one", "two"):
            raise HTTPException(401, "Sign in")
        return {"id": x_test_user, "name": x_test_user}
    app = FastAPI()
    router = APIRouter(prefix="/api")
    service = mount_table_routes(router, db, auth, lambda u, f: u["name"])
    app.include_router(router)
    async def seed():
        await service.indexes()
        await db.users.insert_many([{"id": "one"}, {"id": "two"}])
    asyncio.run(seed())
    with TestClient(app) as client:
        assert client.post("/api/tables/match", json={"game": "dominoes"}).status_code == 401
        headers = {"X-Test-User": "one"}
        assert client.post("/api/tables/match", headers=headers, json={"game": "cheat"}).status_code == 422
        room = client.post("/api/tables/match", headers=headers, json={"game": "dominoes"}).json()
        assert client.get("/api/tables/current", headers=headers).json()["room"]["id"] == room["id"]
        joined = client.post(f'/api/tables/{room["id"]}/join', headers={"X-Test-User": "two"}).json()
        assert "hands" not in joined["state"] and "stock" not in joined["state"]
        assert client.post(f'/api/tables/{room["id"]}/move', headers=headers,
                           json={"type": "bid", "bid": True, "version": 1}).status_code == 422
        assert client.post(f'/api/tables/{room["id"]}/move', headers=headers,
                           json={"type": "play", "version": 1, "hands": []}).status_code == 422

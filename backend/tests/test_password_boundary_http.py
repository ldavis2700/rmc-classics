"""Real FastAPI routes with in-process HTTP and isolated in-memory MongoDB."""
import asyncio
from copy import deepcopy
import importlib.util
from pathlib import Path
import uuid

import bcrypt
import dotenv
import httpx
import motor.motor_asyncio
from mongomock_motor import AsyncMongoMockClient
import pytest
from unittest.mock import AsyncMock
from test_battle_websocket_unit import playing_room
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from types import SimpleNamespace


@pytest.fixture
def server(monkeypatch):
    root = Path(__file__).parents[1]
    monkeypatch.syspath_prepend(str(root))
    # Never read local credentials or connect to an external database.
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    mongo = AsyncMongoMockClient()
    monkeypatch.setattr(motor.motor_asyncio, "AsyncIOMotorClient", lambda *a, **k: mongo)
    monkeypatch.setenv("MONGO_URL", "mongodb://127.0.0.1:1")
    monkeypatch.setenv("DB_NAME", "rmc_password_test_" + uuid.uuid4().hex)
    monkeypatch.setenv("JWT_SECRET", "isolated-password-test-key-not-a-real-secret")
    monkeypatch.delenv("ADMIN_EMAIL", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    spec = importlib.util.spec_from_file_location("rmc_password_http_" + uuid.uuid4().hex, root / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    asyncio.run(mongo.drop_database(module.db.name))
    mongo.close()


def payload(password, email="password-fixture@example.com"):
    return dict(email=email, password=password, name="Boundary Player", accepted_terms=True)


@pytest.mark.parametrize("deleted_role", ["host", "guest"])
@pytest.mark.parametrize("deletion_state", ["pending", "complete"])
def test_battle_join_rechecks_deletion_after_host_lookup(server, monkeypatch, deleted_role, deletion_state):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            accounts = []
            for role in ["host", "guest"]:
                response = await client.post("/api/auth/register", json=payload("join-race-password", role + "@example.com"))
                assert response.status_code == 200
                accounts.append(response.json())
            host, guest = accounts
            headers = lambda a: {"Authorization": "Bearer " + a["token"]}
            created = await client.post("/api/battle/create", headers=headers(host))
            assert created.status_code == 200
            rid = created.json()["id"]
            before = deepcopy(server._battle_rooms[rid])
            original = server.db.users.find_one
            interrupted = False
            async def lookup(query, projection=None, *args, **kwargs):
                nonlocal interrupted
                result = await original(query, projection, *args, **kwargs)
                if not interrupted and query == {"id": host["user"]["id"]} and projection and "blocked_user_ids" in projection:
                    interrupted = True
                    account = host if deleted_role == "host" else guest
                    if deletion_state == "pending":
                        await server.db.users.update_one({"id": account["user"]["id"]}, {"$set": {"account_deletion_pending": True}})
                    else:
                        deleted = await client.request("DELETE", "/api/auth/account", headers=headers(account), json={"password": "join-race-password"})
                        assert deleted.status_code == 200
                return result
            original_db = server.db
            class Users:
                find_one = staticmethod(lookup)
                def __getattr__(self, key):
                    return getattr(original_db.users, key)
            class Database:
                users = Users()
                def __getattr__(self, key):
                    return getattr(original_db, key)
            monkeypatch.setattr(server, "db", Database())
            joined = await client.post("/api/battle/" + rid + "/join", headers=headers(guest))
            assert interrupted
            assert joined.status_code in (401, 403, 404)
            if deleted_role == "host" and deletion_state == "complete":
                assert rid not in server._battle_rooms
            else:
                assert server._battle_rooms[rid] == before
    asyncio.run(run())


@pytest.mark.parametrize("state", ["active", "pending_before", "pending_during", "deleted_during"])
def test_iap_sync_preserves_deletion_boundary(server, monkeypatch, state):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("iap-boundary-password"))
            assert registered.status_code == 200
            account = registered.json()
            uid = account["user"]["id"]
            headers = {"Authorization": "Bearer " + account["token"]}
            await server.db.users.update_one({"id": uid}, {"$set": {"freezes_available": 2}})
            initial = await server.db.users.find_one({"id": uid})
            if state == "pending_before":
                await server.db.users.update_one({"id": uid}, {"$set": {"account_deletion_pending": True}})
            async def subscriber(user_id):
                assert user_id == uid
                if state == "pending_during":
                    await server.db.users.update_one({"id": uid}, {"$set": {"account_deletion_pending": True}})
                elif state == "deleted_during":
                    response = await client.request("DELETE", "/api/auth/account", headers=headers,
                        json={"password": "iap-boundary-password"})
                    assert response.status_code == 200
                return {"non_subscriptions": {server.FREEZE_PACK_5_ID: [{"id": "synthetic-transaction"}]}}
            provider = AsyncMock(side_effect=subscriber)
            monkeypatch.setattr(server, "_rc_get_subscriber", provider)
            body = {"product_id": server.FREEZE_PACK_5_ID}
            synced = await client.post("/api/iap/sync", headers=headers, json=body)
            current = await server.db.users.find_one({"id": uid})
            if state == "active":
                assert synced.status_code == 200 and synced.json()["credited"] == 5
                assert current["freezes_available"] == initial["freezes_available"] + 5
                retry = await client.post("/api/iap/sync", headers=headers, json=body)
                assert retry.status_code == 200 and retry.json()["credited"] == 0
                assert (await server.db.users.find_one({"id": uid}))["freezes_available"] == current["freezes_available"]
            else:
                assert synced.status_code == 401
                if state == "pending_before":
                    provider.assert_not_awaited()
                else:
                    provider.assert_awaited_once_with(uid)
                if state == "deleted_during":
                    assert current is None
                else:
                    assert current["freezes_available"] == initial["freezes_available"]
                    assert "synthetic-transaction" not in current.get("processed_iap", [])
                    assert await server._credit_freeze_pack(uid, ["synthetic-direct-retry"]) == 0
                    after = await server.db.users.find_one({"id": uid})
                    assert after == current
                    deleted = await client.request("DELETE", "/api/auth/account", headers=headers,
                        json={"password": "iap-boundary-password"})
                    assert deleted.status_code == 200
    asyncio.run(run())



@pytest.mark.parametrize("state", ["active", "pending", "deleted", "deleted_before"])
def test_iap_audit_write_racing_deletion(server, monkeypatch, state):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, "_rc_get_subscriber", AsyncMock(return_value={
            "non_subscriptions": {server.FREEZE_PACK_5_ID: [{"id": "synthetic-rc-audit-purchase"}]}}))
        monkeypatch.setenv("REVENUECAT_WEBHOOK_TOKEN", "synthetic-webhook-token")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            account = (await client.post("/api/auth/register", json=payload("iap-audit-password"))).json()
            uid = account["user"]["id"]
            headers = {"Authorization": "Bearer " + account["token"]}
            original = server.db
            unrelated = {"event_id": "unrelated", "app_user_id": "other-synthetic-account"}
            await original.iap_events.insert_one(deepcopy(unrelated))
            before = await original.iap_events.find_one({"event_id": "unrelated"})
            async def delete():
                result = await client.request("DELETE", "/api/auth/account", headers=headers,
                    json={"password": "iap-audit-password"})
                assert result.status_code == 200
            if state == "deleted_before":
                await delete()
            intercepted = False
            class Events:
                def __getattr__(self, name):
                    return getattr(original.iap_events, name)
                async def update_one(self, query, update, *args, **kwargs):
                    nonlocal intercepted
                    if "$setOnInsert" in update and not intercepted:
                        intercepted = True
                        if state == "pending":
                            await original.users.update_one({"id": uid}, {"$set": {"account_deletion_pending": True}})
                        elif state == "deleted":
                            await delete()
                    return await original.iap_events.update_one(query, update, *args, **kwargs)
            class Database:
                iap_events = Events()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            event = {"id": "synthetic-audit-event", "app_user_id": uid,
                "type": "NON_RENEWING_PURCHASE", "product_id": server.FREEZE_PACK_5_ID,
                "transaction_id": "synthetic-audit-transaction"}
            webhook_headers = {"Authorization": "Bearer synthetic-webhook-token"}
            response = await client.post("/api/iap/webhook", headers=webhook_headers, json={"event": event})
            assert response.status_code == 200 and intercepted
            retained = await original.iap_events.find_one({"event_id": event["id"]})
            assert retained["app_user_id"] == (uid if state == "active" else server._deleted_account_ref(uid))
            assert bool(retained.get("account_deleted")) == (state != "active")
            assert retained["product_id"] == event["product_id"] and retained["type"] == event["type"]
            retry = await client.post("/api/iap/webhook", headers=webhook_headers, json={"event": event})
            assert retry.status_code == 200 and retry.json()["credited"] == 0
            assert await original.iap_events.find_one({"event_id": event["id"]}) == retained
            assert await original.iap_events.find_one({"event_id": "unrelated"}) == before
            if state.startswith("deleted"):
                assert await original.users.find_one({"id": uid}) is None
            if state == "active":
                assert (await original.users.find_one({"id": uid}))["freezes_available"] == 5
    asyncio.run(run())


@pytest.mark.parametrize("state,fault", [
    ("active", "after_upsert"), ("active", "account_read"),
    ("pending", "after_upsert"), ("pending", "account_read"), ("pending", "pseudonym_write"),
    ("deleted", "after_upsert"), ("deleted", "account_read"), ("deleted", "pseudonym_write"),
])
def test_iap_webhook_replay_repairs_interrupted_audit(server, monkeypatch, state, fault):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, "_rc_get_subscriber", AsyncMock(return_value={
            "non_subscriptions": {server.FREEZE_PACK_5_ID: [{"id": "synthetic-rc-recovery-purchase"}]}}))
        monkeypatch.setenv("REVENUECAT_WEBHOOK_TOKEN", "synthetic-recovery-token")
        transport = httpx.ASGITransport(app=server.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("iap-recovery-password"))
            assert registered.status_code == 200
            account = registered.json()
            uid = account["user"]["id"]
            original = server.db
            if state == "pending":
                await original.users.update_one({"id": uid}, {"$set": {"account_deletion_pending": True}})
            elif state == "deleted":
                deleted = await client.request("DELETE", "/api/auth/account",
                    headers={"Authorization": "Bearer " + account["token"]},
                    json={"password": "iap-recovery-password"})
                assert deleted.status_code == 200
            await original.iap_events.insert_one({"event_id": "unrelated-recovery", "app_user_id": "other-fixture"})
            unrelated = await original.iap_events.find_one({"event_id": "unrelated-recovery"})
            failed = False
            def fail_once():
                nonlocal failed
                if not failed:
                    failed = True
                    raise RuntimeError("injected storage failure")
            class Events:
                def __getattr__(self, name):
                    return getattr(original.iap_events, name)
                async def update_one(self, query, update, *args, **kwargs):
                    if "$set" in update and fault == "pseudonym_write":
                        fail_once()
                    result = await original.iap_events.update_one(query, update, *args, **kwargs)
                    if "$setOnInsert" in update and fault == "after_upsert":
                        fail_once()
                    return result
            class Users:
                def __getattr__(self, name):
                    return getattr(original.users, name)
                async def find_one(self, *args, **kwargs):
                    if fault == "account_read" and await original.iap_events.count_documents({"event_id": "recovery-event"}):
                        fail_once()
                    return await original.users.find_one(*args, **kwargs)
            class Database:
                iap_events = Events()
                users = Users()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            event = {"id": "recovery-event", "app_user_id": uid, "type": "NON_RENEWING_PURCHASE",
                "product_id": server.FREEZE_PACK_5_ID, "transaction_id": "recovery-transaction"}
            headers = {"Authorization": "Bearer synthetic-recovery-token"}
            response = await client.post("/api/iap/webhook", headers=headers, json={"event": event})
            assert failed and response.status_code == 500
            interrupted = await original.iap_events.find_one({"event_id": event["id"]})
            assert interrupted["app_user_id"] == uid
            user_after_failure = await original.users.find_one({"id": uid})
            if state == "active":
                assert user_after_failure["freezes_available"] == 5
                assert user_after_failure["processed_iap"] == ["synthetic-rc-recovery-purchase"]
            elif state == "pending":
                assert user_after_failure.get("freezes_available", 0) == 0
                assert event["transaction_id"] not in user_after_failure.get("processed_iap", [])
            else:
                assert user_after_failure is None
            for _ in range(2):
                retry = await client.post("/api/iap/webhook", headers=headers, json={"event": event})
                assert retry.status_code == 200 and retry.json()["credited"] == 0
                retained = await original.iap_events.find_one({"event_id": event["id"]})
                expected = deepcopy(interrupted)
                if state != "active":
                    expected.update(app_user_id=server._deleted_account_ref(uid), account_deleted=True)
                assert retained == expected
                assert await original.users.find_one({"id": uid}) == user_after_failure
                assert await original.iap_events.count_documents({"event_id": event["id"]}) == 1
                assert await original.iap_events.find_one({"event_id": "unrelated-recovery"}) == unrelated
    asyncio.run(run())


@pytest.mark.parametrize("raw", ["{", "null", "[]", "true", '"text"',
    '{"event":[]}', '{"event":false}', '{"event":"text"}',
    '{"event":{"id":{}}}', '{"event":{"app_user_id":1}}',
    '{"event":{"type":[]}}', '{"event":{"product_id":{}}}',
    '{"event":{"transaction_id":true}}'])
def test_iap_webhook_rejects_malformed_input_without_writes(server, monkeypatch, raw):
    async def run():
        await server.startup()
        monkeypatch.setenv("REVENUECAT_WEBHOOK_TOKEN", "synthetic-input-token")
        before = await database_snapshot(server.db)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, raise_app_exceptions=False), base_url="http://test") as client:
            response = await client.post("/api/iap/webhook", content=raw,
                headers={"Authorization": "Bearer synthetic-input-token", "Content-Type": "application/json"})
            assert response.status_code == 400
            assert response.json() == {"detail": "Invalid webhook payload"}
            assert await database_snapshot(server.db) == before
            unauthorized = await client.post("/api/iap/webhook", content=raw,
                headers={"Authorization": "Bearer wrong-token", "Content-Type": "application/json"})
            assert unauthorized.status_code == 401
            assert await database_snapshot(server.db) == before
    asyncio.run(run())

@pytest.mark.parametrize("event", [None, {}, {"id": "missing-user"},
    {"id": "future-event", "app_user_id": "synthetic-unregistered", "type": "FUTURE_TYPE",
     "product_id": "future-product", "extra": {"nested": True}}])
def test_iap_webhook_keeps_optional_and_future_event_compatibility(server, monkeypatch, event):
    async def run():
        await server.startup()
        monkeypatch.setenv("REVENUECAT_WEBHOOK_TOKEN", "synthetic-input-token")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            response = await client.post("/api/iap/webhook", json={"event": event, "future_field": True},
                headers={"Authorization": "Bearer synthetic-input-token"})
            assert response.status_code == 200
            if event and event.get("app_user_id"):
                assert response.json()["credited"] == 0
                assert await server.db.iap_events.count_documents({"event_id": event["id"]}) == 1
            else:
                assert response.json()["skipped"] == "no id"
                assert await server.db.iap_events.count_documents({}) == 0
            assert await server.db.users.count_documents({}) == 0
    asyncio.run(run())

def asgi_battle_player(server, client):
    response = client.post("/api/auth/register", json=payload("asgi-fixture-password"))
    assert response.status_code == 200
    user = response.json()["user"]
    room = playing_room()
    room["host_id"] = user["id"]
    server._battle_rooms["ABC123"] = room
    return user, response.json()["token"], room


@pytest.mark.parametrize("operation", ["create", "join", "read", "move", "rematch"])
@pytest.mark.parametrize("pending", [False, True])
def test_battle_http_pending_account_cannot_resume_play(server, operation, pending):
    with TestClient(server.app) as client:
        user, token, room = asgi_battle_player(server, client)
        if operation == "rematch":
            room.update(status="ended", winner="host")
        if pending:
            async def mark_pending():
                await server.db.users.update_one({"id": user["id"]}, {"$set": {"account_deletion_pending": True}})
            client.portal.call(mark_pending)
        before = deepcopy(server._battle_rooms)
        headers = {"Authorization": "Bearer " + token}
        if operation == "read":
            response = client.get("/api/battle/ABC123", headers=headers)
        else:
            path = "/api/battle/create" if operation == "create" else "/api/battle/ABC123/" + operation
            response = client.post(path, headers=headers, json={"col": 2} if operation == "move" else {})
        assert response.status_code == (401 if pending else 200)
        if pending:
            assert response.json() == {"detail": "Account is being deleted"}
            assert server._battle_rooms == before
            # A rejected gameplay request must not prevent explicit deletion recovery.
            assert client.get("/api/auth/me", headers=headers).json()["user"]["account_deletion_pending"] is True
            deleted = client.request("DELETE", "/api/auth/account", headers=headers,
                json={"password": "asgi-fixture-password"})
            assert deleted.status_code == 200
            assert client.get("/api/auth/me", headers=headers).status_code == 401


@pytest.mark.parametrize("case,code", [
    ("missing", 4401), ("malformed", 4401), ("expired", 4401),
    ("wrong_type", 4401), ("missing_sub", 4401), ("unknown_user", 4401),
    ("database_failure", 1011), ("outsider", 4403), ("missing_room", 4404),
    ("pending_deletion", 4401),
])
def test_battle_asgi_rejects_invalid_connections(server, monkeypatch, case, code):
    with TestClient(server.app) as client:
        user, token, room = asgi_battle_player(server, client)
        before = deepcopy(room)
        room_id = "ABC123"
        claims = server.pyjwt.decode(token, server.get_jwt_secret(), algorithms=[server.JWT_ALGORITHM])
        if case == "malformed":
            token = "not-a-jwt"
        elif case in {"expired", "wrong_type", "missing_sub", "unknown_user"}:
            if case == "expired":
                claims["exp"] = 1
            elif case == "wrong_type":
                claims["type"] = "refresh"
            elif case == "missing_sub":
                claims.pop("sub")
            else:
                claims["sub"] = "nonexistent-fixture"
            token = server.pyjwt.encode(claims, server.get_jwt_secret(), algorithm=server.JWT_ALGORITHM)
        elif case == "pending_deletion":
            async def mark_pending():
                await server.db.users.update_one({"id": user["id"]}, {"$set": {"account_deletion_pending": True}})
            client.portal.call(mark_pending)
        elif case == "database_failure":
            failed_lookup = AsyncMock(side_effect=RuntimeError("synthetic outage"))
            monkeypatch.setattr(server, "db", SimpleNamespace(
                name=server.db.name, users=SimpleNamespace(find_one=failed_lookup)))
        elif case == "outsider":
            room["host_id"] = "other-player"
            before = deepcopy(room)
        elif case == "missing_room":
            room_id = "ABSENT"
        url = "/api/ws/battle/" + room_id
        if case != "missing":
            url += "?token=" + token
        with pytest.raises(WebSocketDisconnect) as caught:
            with client.websocket_connect(url) as socket:
                socket.receive_json()
        assert caught.value.code == code
        if case == "database_failure":
            failed_lookup.assert_awaited_once()
        assert room == before
        assert not server._battle_connections.get("ABC123")
        assert not server._battle_tokens


@pytest.mark.parametrize("event", ["move", "broadcast"])
@pytest.mark.parametrize("state", ["deleted", "disabled", "terms", "rotated", "pending"])
def test_battle_asgi_connected_session_revocation(server, state, event):
    with TestClient(server.app) as client:
        user, token, room = asgi_battle_player(server, client)
        async def set_fields(fields):
            await server.db.users.update_one({"id": user["id"]}, {"$set": fields})
        if state == "rotated":
            client.portal.call(set_fields, {"role": "moderation_operator", "operator_session_id": "before"})
            token = server.create_access_token(user["id"], user["email"], "before")
        before = deepcopy(room)
        with client.websocket_connect("/api/ws/battle/ABC123?token=" + token) as socket:
            assert socket.receive_json()["type"] == "state"
            async def revoke():
                if state == "deleted":
                    await server.db.users.delete_one({"id": user["id"]})
                else:
                    field, value = {"pending": ("account_deletion_pending", True), "disabled": ("disabled", True), "terms": ("terms_version", "old"),
                                    "rotated": ("operator_session_id", "after")}[state]
                    await set_fields({field: value})
            client.portal.call(revoke)
            if event == "move":
                socket.send_json({"type": "move", "col": 2})
            else:
                client.portal.call(server.broadcast_battle_state, "ABC123")
            with pytest.raises(WebSocketDisconnect) as caught:
                socket.receive_json()
            assert caught.value.code == (4403 if state == "terms" else 4401)
        assert room == before
    assert not server._battle_connections.get("ABC123")
    assert not server._battle_tokens


def test_battle_asgi_valid_player_recovers_and_moves_once(server):
    with TestClient(server.app) as client:
        user, token, room = asgi_battle_player(server, client)
        with client.websocket_connect("/api/ws/battle/ABC123?token=" + token) as socket:
            assert socket.receive_json()["type"] == "state"
            socket.send_text("invalid JSON")
            assert socket.receive_json() == {"type": "error", "detail": "Invalid message"}
            socket.send_json({"type": "ping"})
            assert socket.receive_json() == {"type": "pong"}
            socket.send_json({"type": "move", "col": 2})
            assert socket.receive_json()["type"] == "state"
            assert room["moves"] == 1 and room["board"][5][2] == 1
    assert not server._battle_connections.get("ABC123")
    assert not server._battle_tokens


@pytest.mark.parametrize("state", ["deleted", "disabled", "terms", "rotated", "pending"])
@pytest.mark.parametrize("winning_move", [False, True])
def test_battle_two_peers_isolate_revocation_and_apply_result_once(server, state, winning_move):
    with TestClient(server.app) as client:
        host, host_token, room = asgi_battle_player(server, client)
        guest_response = client.post("/api/auth/register", json=payload(
            "guest-fixture-password", "guest-fixture@example.com"))
        assert guest_response.status_code == 200
        guest = guest_response.json()["user"]
        guest_token = guest_response.json()["token"]
        room["guest_id"] = guest["id"]
        async def guest_fields(fields):
            await server.db.users.update_one({"id": guest["id"]}, {"$set": fields})
        if state == "rotated":
            client.portal.call(guest_fields, {"role": "moderation_operator", "operator_session_id": "before"})
            guest_token = server.create_access_token(guest["id"], guest["email"], "before")
        if winning_move:
            room["board"][5] = [1, 1, 1, 0, 2, 2, 2]
            room["moves"] = 6
        before_board = deepcopy(room["board"])
        with client.websocket_connect("/api/ws/battle/ABC123?token=" + host_token) as healthy:
            assert healthy.receive_json()["type"] == "state"
            with client.websocket_connect("/api/ws/battle/ABC123?token=" + guest_token) as revoked:
                assert revoked.receive_json()["type"] == "state"
                assert len(server._battle_connections["ABC123"]) == 2
                async def revoke_guest():
                    if state == "deleted":
                        await server.db.users.delete_one({"id": guest["id"]})
                    else:
                        field, value = {"pending": ("account_deletion_pending", True), "disabled": ("disabled", True), "terms": ("terms_version", "old"),
                                        "rotated": ("operator_session_id", "after")}[state]
                        await guest_fields({field: value})
                client.portal.call(revoke_guest)
                healthy.send_json({"type": "move", "col": 3})
                state_message = healthy.receive_json()
                assert state_message["type"] == "state"
                with pytest.raises(WebSocketDisconnect) as caught:
                    revoked.receive_json()
                assert caught.value.code == (4403 if state == "terms" else 4401)
                assert len(server._battle_connections["ABC123"]) == 1
                assert len(server._battle_tokens) == 1
                expected_board = deepcopy(before_board)
                expected_board[5][3] = 1
                assert room["board"] == expected_board
                assert room["moves"] == (7 if winning_move else 1)
                assert room["status"] == ("ended" if winning_move else "playing")
                async def account_snapshot():
                    return deepcopy(await server.db.users.find_one({"id": host["id"]}))
                account = client.portal.call(account_snapshot)
                assert account["stats"]["connect4"]["plays"] == int(winning_move)
                assert account["stats"]["connect4"]["wins"] == int(winning_move)
                assert account["total_plays"] == int(winning_move)
                assert account["total_wins"] == int(winning_move)
                # The healthy connection remains usable, but cannot replay a move
                # after victory or while waiting for the other player's turn.
                healthy.send_json({"type": "ping"})
                assert healthy.receive_json() == {"type": "pong"}
                healthy.send_json({"type": "move", "col": 3})
                assert healthy.receive_json() == {"type": "error", "detail": (
                    "Battle not active" if winning_move else "Not your turn")}
                assert room["board"] == expected_board
                assert room["moves"] == (7 if winning_move else 1)
                assert client.portal.call(account_snapshot) == account
    assert not server._battle_connections.get("ABC123")
    assert not server._battle_tokens


@pytest.mark.parametrize("state", ["deleted", "disabled", "terms", "rotated", "pending"])
@pytest.mark.parametrize("phase", ["connect", "message", "broadcast", "malformed"])
def test_battle_revoked_accounts_receive_no_further_state_or_moves(server, state, phase):
    async def run():
        await seed_startup_accounts(server, False)
        uid = "startup-player"
        session = "synthetic-session" if state == "rotated" else None
        if session:
            await server.db.users.update_one({"id": uid}, {"$set": {
                "role": "moderation_operator", "operator_session_id": session}})
        token = server.create_access_token(uid, "startup-player@example.com", session)
        room = playing_room()
        room["host_id"] = uid
        server._battle_rooms["ABC123"] = room
        before = deepcopy(room)

        async def revoke():
            if state == "deleted":
                await server.db.users.delete_one({"id": uid})
            else:
                field, value = {"pending": ("account_deletion_pending", True), "disabled": ("disabled", True), "terms": ("terms_version", "old"),
                                "rotated": ("operator_session_id", "replacement-session")}[state]
                await server.db.users.update_one({"id": uid}, {"$set": {field: value}})

        class Socket:
            def __init__(self):
                self.accept = AsyncMock()
                self.close = AsyncMock()
                self.sent = []
                self.received = False

            async def send_json(self, message):
                self.sent.append(deepcopy(message))

            async def receive_json(self):
                if self.received:
                    raise server.WebSocketDisconnect()
                self.received = True
                await revoke()
                if phase == "malformed":
                    raise ValueError("synthetic invalid JSON")
                if phase == "broadcast":
                    await server.broadcast_battle_state("ABC123")
                    raise server.WebSocketDisconnect()
                return {"type": "move", "col": 2}

        socket = Socket()
        if phase == "connect":
            await revoke()
        await server.ws_battle(socket, "ABC123", token)
        socket.close.assert_awaited_once_with(code=4403 if state == "terms" else 4401)
        assert len(socket.sent) == (0 if phase == "connect" else 1)
        assert room == before
        assert not server._battle_connections.get("ABC123")
        assert socket not in server._battle_tokens
    asyncio.run(run())


@pytest.mark.parametrize("game,capacity", [("dominoes", 2), ("spades", 4)])
@pytest.mark.parametrize("phase", ["waiting", "playing", "ended"])
def test_account_deletion_removes_affected_tables_and_preserves_other_players(server, game, capacity, phase):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            accounts = []
            for i in range(capacity + 1):
                registered = await client.post("/api/auth/register", json=payload(
                    "table-deletion-fixture", f"table-delete-{i}@example.com"))
                assert registered.status_code == 200
                accounts.append((registered.json()["user"], {
                    "Authorization": "Bearer " + registered.json()["token"]}))
            owner, owner_headers = accounts[0]
            peer, peer_headers = accounts[1]
            unrelated, unrelated_headers = accounts[-1]
            created = await client.post("/api/tables/match", headers=owner_headers,
                                        json={"game": game, "visibility": "private"})
            assert created.status_code == 200
            code = created.json()["id"]
            if phase != "waiting":
                for _, headers in accounts[1:capacity]:
                    joined = await client.post(f"/api/tables/{code}/join", headers=headers)
                    assert joined.status_code == 200
                assert joined.json()["status"] == "playing"
            if phase == "ended":
                assert (await client.post(f"/api/tables/{code}/leave", headers=owner_headers)).status_code == 200
            other = await client.post("/api/tables/match", headers=unrelated_headers,
                                      json={"game": game, "visibility": "private"})
            assert other.status_code == 200
            other_code = other.json()["id"]
            assert other_code != code
            before = await database_snapshot(server.db)
            # A failed password check must leave every record and index unchanged.
            denied = await client.request("DELETE", "/api/auth/account", headers=owner_headers,
                                          json={"password": "incorrect-fixture"})
            assert denied.status_code == 401
            assert await database_snapshot(server.db) == before
            survivors = {u["id"]: deepcopy(await server.db.users.find_one({"id": u["id"]}))
                         for u, _ in accounts[1:]}
            other_before = deepcopy(await server.db.game_tables.find_one({"_id": other_code}))
            deleted = await client.request("DELETE", "/api/auth/account", headers=owner_headers,
                                           json={"password": "table-deletion-fixture"})
            assert deleted.status_code == 200 and deleted.json()["deleted"] is True
            assert await server.db.users.find_one({"id": owner["id"]}) is None
            assert await server.db.game_tables.find_one({"_id": code}) is None
            assert await server.db.game_tables.count_documents({"participant_ids": owner["id"]}) == 0
            assert await server.db.game_tables.count_documents({"members.id": owner["id"]}) == 0
            for uid, account in survivors.items():
                assert await server.db.users.find_one({"id": uid}) == account
            assert await server.db.game_tables.find_one({"_id": other_code}) == other_before
            # Old bearer access is revoked; peers get no cached table or hand.
            assert (await client.get("/api/auth/me", headers=owner_headers)).status_code == 401
            assert (await client.get(f"/api/tables/{code}", headers=owner_headers)).status_code == 401
            for method, path in [("GET", f"/api/tables/{code}"), ("POST", f"/api/tables/{code}/join")]:
                missing = await client.request(method, path, headers=peer_headers)
                assert missing.status_code == 404
                assert set(missing.json()) == {"detail"}
            assert (await client.get("/api/tables/current", headers=peer_headers)).json()["room"] is None
            assert (await client.get(f"/api/tables/{other_code}", headers=unrelated_headers)).status_code == 200
            assert (await client.get("/api/auth/me", headers=peer_headers)).status_code == 200
    asyncio.run(run())



@pytest.mark.parametrize("password", ["a" * 73, "é" * 37, "🔐" * 19, "a" * 71 + "é"])
def test_registration_rejects_long_password_without_account_or_token(server, password):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            response = await client.post("/api/auth/register", json=payload(password))
            assert response.status_code == 400
            assert response.json() == {"detail": "Password is too long. Please choose a shorter password."}
            assert not response.cookies
            assert await server.db.users.count_documents({}) == 0
            login = await client.post("/api/auth/login", json=payload(password))
            assert login.status_code == 401
            assert "token" not in login.json()
    asyncio.run(run())


@pytest.mark.parametrize("password", ["a" * 72, "é" * 36, "🔐" * 18, "a" * 70 + "é"])
def test_boundary_register_login_delete_and_revoke_token(server, password):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload(password))
            assert registered.status_code == 200
            assert "password_hash" not in registered.json()["user"]
            saved = await server.db.users.find_one({"email": payload(password)["email"]})
            assert bcrypt.checkpw(password.encode(), saved["password_hash"].encode())
            assert "password" not in saved
            bad = await client.post("/api/auth/login", json=payload("wrong-password"))
            assert bad.status_code == 401 and "token" not in bad.json()
            logged = await client.post("/api/auth/login", json=payload(password))
            assert logged.status_code == 200
            headers = {"Authorization": "Bearer " + logged.json()["token"]}
            assert (await client.get("/api/auth/me", headers=headers)).status_code == 200
            denied = await client.request("DELETE", "/api/auth/account", headers=headers, json={"password": "wrong-password"})
            assert denied.status_code == 401
            assert await server.db.users.count_documents({}) == 1
            deleted = await client.request("DELETE", "/api/auth/account", headers=headers, json={"password": password})
            assert deleted.status_code == 200 and deleted.json()["deleted"] is True
            assert await server.db.users.count_documents({}) == 0
            assert (await client.get("/api/auth/me", headers=headers)).status_code == 401
            assert (await client.post("/api/auth/login", json=payload(password))).status_code == 401
    asyncio.run(run())


def test_legacy_long_password_can_login_and_delete_without_rehash(server):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("initial-fixture"))
            assert registered.status_code == 200
            password = "é" * 50
            legacy_hash = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
            await server.db.users.update_one({"email": payload(password)["email"]}, {"$set": {"password_hash": legacy_hash}})
            before = deepcopy(await server.db.users.find_one({"email": payload(password)["email"]}))
            logged = await client.post("/api/auth/login", json=payload(password))
            assert logged.status_code == 200
            assert await server.db.users.find_one({"email": payload(password)["email"]}) == before
            headers = {"Authorization": "Bearer " + logged.json()["token"]}
            deleted = await client.request("DELETE", "/api/auth/account", headers=headers, json={"password": password})
            assert deleted.status_code == 200
            assert await server.db.users.count_documents({}) == 0
            assert (await client.get("/api/auth/me", headers=headers)).status_code == 401
    asyncio.run(run())


async def seed_startup_accounts(server, existing_operator):
    """Synthetic established player and optionally a configured operator."""
    player = {
        "id": "startup-player", "email": "startup-player@example.com",
        "name": "Established Player", "password_hash": server.hash_password("player-fixture-password"),
        "xp": 123, "total_wins": 7, "stats": {"chess": {"wins": 7}},
        "terms_accepted_at": "2026-01-01T00:00:00+00:00", "terms_version": server.TERMS_VERSION,
    }
    await server.db.users.insert_one(player)
    if existing_operator:
        await server.db.users.insert_one({
            **player, "_id": "operator-record", "id": "startup-operator",
            "email": "startup-operator@example.com", "role": "moderation_operator",
            "password_hash": server.hash_password("old-operator-fixture"), "disabled": True,
        })
    await server.db.game_events.insert_one({"id": "preserved-event", "user_id": player["id"], "score": 7})


async def database_snapshot(db):
    return {
        name: {
            "documents": deepcopy(await db[name].find({}).sort("_id", 1).to_list(length=None)),
            "indexes": deepcopy(await db[name].index_information()),
        }
        for name in sorted(await db.list_collection_names())
    }


def test_operator_rotation_revokes_old_sessions_but_restart_preserves_them(server, monkeypatch):
    async def run():
        email = "rotation-fixture@example.com"
        monkeypatch.setenv("ADMIN_EMAIL", email)
        monkeypatch.setenv("ADMIN_PASSWORD", "old-synthetic-password")
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            async def sign_in(password):
                response = await client.post("/api/auth/login", json=payload(password, email))
                assert response.status_code == 200
                return {"Authorization": "Bearer " + response.json()["token"]}

            old_headers = await sign_in("old-synthetic-password")
            operator = await server.db.users.find_one({"email": email})
            legacy_token = server.create_access_token(operator["id"], email)
            legacy_headers = {"Authorization": "Bearer " + legacy_token}
            assert (await client.get("/api/safety/moderation/reports", headers=legacy_headers)).status_code == 401
            await server.startup()
            assert (await client.get("/api/safety/moderation/reports", headers=old_headers)).status_code == 200
            assert (await server.db.users.find_one({"email": email}))["operator_session_id"] == operator["operator_session_id"]
            monkeypatch.setenv("ADMIN_PASSWORD", "new-synthetic-password")
            await server.startup()
            assert (await client.post("/api/auth/login", json=payload("old-synthetic-password", email))).status_code == 401
            assert (await client.get("/api/safety/moderation/reports", headers=old_headers)).status_code == 401
            assert (await client.get("/api/auth/me", headers=old_headers)).status_code == 401
            new_headers = await sign_in("new-synthetic-password")
            assert (await client.get("/api/safety/moderation/reports", headers=new_headers)).status_code == 200
            # Returning to a previous password must not revive its earlier token.
            monkeypatch.setenv("ADMIN_PASSWORD", "old-synthetic-password")
            await server.startup()
            assert (await client.get("/api/safety/moderation/reports", headers=old_headers)).status_code == 401
            assert (await client.get("/api/safety/moderation/reports", headers=new_headers)).status_code == 401
            restored_headers = await sign_in("old-synthetic-password")
            assert (await client.get("/api/safety/moderation/reports", headers=restored_headers)).status_code == 200
            await server.db.users.update_one({"email": email}, {"$set": {"disabled": True}})
            await server.startup()
            assert (await client.get("/api/safety/moderation/reports", headers=restored_headers)).status_code == 401
            reenabled_headers = await sign_in("old-synthetic-password")
            assert (await client.get("/api/safety/moderation/reports", headers=reenabled_headers)).status_code == 200
    asyncio.run(run())


@pytest.mark.parametrize("existing_operator", [False, True])
@pytest.mark.parametrize("password", ["a" * 73, "é" * 37, "🔐" * 19, "a" * 71 + "é"])
def test_invalid_operator_startup_preserves_database(server, monkeypatch, existing_operator, password):
    async def run():
        await seed_startup_accounts(server, existing_operator)
        before = await database_snapshot(server.db)
        monkeypatch.setenv("ADMIN_EMAIL", "startup-operator@example.com")
        monkeypatch.setenv("ADMIN_PASSWORD", password)
        with pytest.raises(RuntimeError, match="^ADMIN_PASSWORD must not exceed 72 UTF-8 bytes$"):
            await server.startup()
        # Includes hashes, account metadata, event records, indexes and collection names.
        assert await database_snapshot(server.db) == before
    asyncio.run(run())


@pytest.mark.parametrize("existing_operator", [False, True])
@pytest.mark.parametrize("password", ["a" * 72, "é" * 36, "🔐" * 18, " " + "a" * 70 + " "])
def test_boundary_operator_startup_provisions_usable_credentials(server, monkeypatch, existing_operator, password):
    async def run():
        await seed_startup_accounts(server, existing_operator)
        player_before = deepcopy(await server.db.users.find_one({"id": "startup-player"}))
        event_before = deepcopy(await server.db.game_events.find_one({"id": "preserved-event"}))
        monkeypatch.setenv("ADMIN_EMAIL", "startup-operator@example.com")
        monkeypatch.setenv("ADMIN_PASSWORD", password)
        await server.startup()
        operator = await server.db.users.find_one({"email": "startup-operator@example.com"})
        assert operator["role"] == "moderation_operator" and operator["disabled"] is False
        assert bcrypt.checkpw(password.encode(), operator["password_hash"].encode())
        if existing_operator:
            assert operator["id"] == "startup-operator" and operator["xp"] == 123
        else:
            assert operator["provisioned_by_config"] is True
        assert await server.db.users.count_documents({}) == 2
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            old = await client.post("/api/auth/login", json=payload("old-operator-fixture", operator["email"]))
            assert old.status_code == 401 and "token" not in old.json()
            logged = await client.post("/api/auth/login", json=payload(password, operator["email"]))
            assert logged.status_code == 200 and "password_hash" not in logged.json()["user"]
            headers = {"Authorization": "Bearer " + logged.json()["token"]}
            assert (await client.get("/api/safety/moderation/reports", headers=headers)).status_code == 200
            player_login = await client.post("/api/auth/login", json=payload("player-fixture-password", player_before["email"]))
            assert player_login.status_code == 200
            player_headers = {"Authorization": "Bearer " + player_login.json()["token"]}
            assert (await client.get("/api/safety/moderation/reports", headers=player_headers)).status_code == 403
        assert await server.db.users.find_one({"id": "startup-player"}) == player_before
        assert await server.db.game_events.find_one({"id": "preserved-event"}) == event_before
    asyncio.run(run())



def test_account_deletion_cleans_relationships_and_pseudonymizes_audit_records(server):
    """Synthetic persisted references survive only in pseudonymous audit form."""
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            accounts = []
            for i in range(3):
                response = await client.post("/api/auth/register", json=payload(
                    "reference-deletion-fixture", f"reference-delete-{i}@example.com"))
                assert response.status_code == 200
                accounts.append(response.json())
            uid, peer, other = [a["user"]["id"] for a in accounts]
            headers = {"Authorization": "Bearer " + accounts[0]["token"]}
            # Include both directions and unrelated edges to detect blanket cleanup.
            await server.db.users.update_one({"id": peer}, {"$set": {
                "friend_ids": [uid, other], "blocked_user_ids": [uid, other]}})
            await server.db.users.update_one({"id": other}, {"$set": {
                "friend_ids": [peer], "blocked_user_ids": [peer]}})
            events = [
                {"_id": "owned-event", "user_id": uid, "game": "dominoes"},
                {"_id": "peer-event", "user_id": peer, "game": "spades"},
            ]
            reports = [
                {"_id": "as-reporter", "reporter_user_id": uid, "reported_user_id": peer},
                {"_id": "as-reported", "reporter_user_id": peer, "reported_user_id": uid},
                {"_id": "both-roles", "reporter_user_id": uid, "reported_user_id": uid},
                {"_id": "unrelated-report", "reporter_user_id": peer, "reported_user_id": other},
            ]
            for report in reports:
                report.update(reason="synthetic-test", status="open", created_at="fixture-time")
            purchases = [
                {"_id": "owned-purchase", "event_id": "synthetic-owned", "app_user_id": uid},
                {"_id": "peer-purchase", "event_id": "synthetic-peer", "app_user_id": peer},
            ]
            for purchase in purchases:
                purchase.update(product_id="rmc.freeze.pack5", environment="SANDBOX")
            await server.db.game_events.insert_many(deepcopy(events))
            await server.db.safety_reports.insert_many(deepcopy(reports))
            await server.db.iap_events.insert_many(deepcopy(purchases))
            before = await database_snapshot(server.db)
            denied = await client.request("DELETE", "/api/auth/account", headers=headers,
                                          json={"password": "wrong-reference-fixture"})
            assert denied.status_code == 401
            assert await database_snapshot(server.db) == before
            peer_before = await server.db.users.find_one({"id": peer})
            other_before = await server.db.users.find_one({"id": other})
            deleted = await client.request("DELETE", "/api/auth/account", headers=headers,
                                           json={"password": "reference-deletion-fixture"})
            assert deleted.status_code == 200 and deleted.json()["deleted"] is True
            assert await server.db.users.find_one({"id": uid}) is None
            peer_before.update(friend_ids=[other], blocked_user_ids=[other])
            assert await server.db.users.find_one({"id": peer}) == peer_before
            assert await server.db.users.find_one({"id": other}) == other_before
            assert await server.db.game_events.find({}).to_list(None) == [events[1]]
            retained = {r["_id"]: r for r in await server.db.safety_reports.find({}).to_list(None)}
            assert set(retained) == {r["_id"] for r in reports}
            ref = retained["as-reporter"]["reporter_user_id"]
            assert ref.startswith("deleted:") and len(ref) == len("deleted:") + 64
            assert uid not in ref and ref not in (peer, other)
            # All original evidence fields remain intact; only affected identity fields change.
            for original in reports:
                expected = deepcopy(original)
                for role in ("reporter", "reported"):
                    if expected[role + "_user_id"] == uid:
                        expected[role + "_user_id"] = ref
                        expected[role + "_user_deleted"] = True
                assert retained[original["_id"]] == expected
            retained_iap = {r["_id"]: r for r in await server.db.iap_events.find({}).to_list(None)}
            assert set(retained_iap) == {r["_id"] for r in purchases}
            expected_purchase = dict(purchases[0], app_user_id=ref, account_deleted=True)
            assert retained_iap["owned-purchase"] == expected_purchase
            assert retained_iap["peer-purchase"] == purchases[1]
            after = await database_snapshot(server.db)
            assert (await client.get("/api/auth/me", headers=headers)).status_code == 401
            assert (await client.request("DELETE", "/api/auth/account", headers=headers,
                    json={"password": "reference-deletion-fixture"})).status_code == 401
            assert await database_snapshot(server.db) == after
            for account in accounts[1:]:
                assert (await client.get("/api/auth/me", headers={
                    "Authorization": "Bearer " + account["token"]})).status_code == 200
    asyncio.run(run())


@pytest.mark.parametrize("pause_at", ["score_update", "event_insert", "account_remove"])
def test_deletion_racing_score_never_leaves_personal_event(server, monkeypatch, pause_at):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=server.app, raise_app_exceptions=False), base_url="http://test") as client:
            response = await client.post("/api/auth/register", json=payload("race-delete-fixture"))
            assert response.status_code == 200
            uid = response.json()["user"]["id"]
            headers = {"Authorization": "Bearer " + response.json()["token"]}
            entered, resume = asyncio.Event(), asyncio.Event()
            original = server.db

            class Collection:
                def __init__(self, collection, name):
                    self.collection, self.name = collection, name
                def __getattr__(self, name):
                    return getattr(self.collection, name)
                async def update_one(self, query, update, *args, **kwargs):
                    if pause_at == "score_update" and "stats" in update.get("$set", {}):
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await self.collection.update_one(query, update, *args, **kwargs)
                async def insert_one(self, doc, *args, **kwargs):
                    if pause_at == "event_insert":
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await self.collection.insert_one(doc, *args, **kwargs)
                async def delete_one(self, query, *args, **kwargs):
                    if pause_at == "account_remove":
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await self.collection.delete_one(query, *args, **kwargs)

            class Database:
                def __getattr__(self, name):
                    if name in ("users", "game_events"):
                        return Collection(getattr(original, name), name)
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            async def score():
                return await client.post("/api/games/submit", headers=headers,
                    json={"game_id": "chess", "won": False, "score": 1})
            async def delete():
                return await client.request("DELETE", "/api/auth/account", headers=headers,
                    json={"password": "race-delete-fixture"})
            task = asyncio.create_task(delete() if pause_at == "account_remove" else score())
            try:
                await asyncio.wait_for(entered.wait(), 5)
                other = await (score() if pause_at == "account_remove" else delete())
            finally:
                resume.set()
            first = await asyncio.wait_for(task, 5)
            deletion, submission = (first, other) if pause_at == "account_remove" else (other, first)
            assert deletion.status_code == 200
            assert await original.users.find_one({"id": uid}) is None
            assert await original.game_events.count_documents({"user_id": uid}) == 0
            assert submission.status_code == 401
    asyncio.run(run())


def test_deletion_cleanup_can_retry_after_failure_and_blocks_scores(server, monkeypatch):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=server.app, raise_app_exceptions=False), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("retry-delete-fixture"))
            assert registered.status_code == 200
            uid = registered.json()["user"]["id"]
            headers = {"Authorization": "Bearer " + registered.json()["token"]}
            score = await client.post("/api/games/submit", headers=headers,
                json={"game_id": "chess", "won": False, "score": 1})
            assert score.status_code == 200
            assert await server.db.game_events.count_documents({"user_id": uid}) == 1
            original = server.db
            class Events:
                def __getattr__(self, name):
                    return getattr(original.game_events, name)
                async def delete_many(self, *args, **kwargs):
                    raise RuntimeError("synthetic deletion cleanup interruption")
            class Database:
                game_events = Events()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            failed = await client.request("DELETE", "/api/auth/account", headers=headers,
                json={"password": "retry-delete-fixture"})
            assert failed.status_code == 500
            monkeypatch.setattr(server, "db", original)
            assert (await original.users.find_one({"id": uid}))["account_deletion_pending"] is True
            blocked = await client.post("/api/games/submit", headers=headers,
                json={"game_id": "chess", "won": True, "score": 2})
            assert blocked.status_code == 401
            assert await original.game_events.count_documents({"user_id": uid}) == 1
            retried = await client.request("DELETE", "/api/auth/account", headers=headers,
                json={"password": "retry-delete-fixture"})
            assert retried.status_code == 200
            assert await original.users.find_one({"id": uid}) is None
            assert await original.game_events.count_documents({"user_id": uid}) == 0
    asyncio.run(run())


@pytest.mark.parametrize("game", ["dominoes", "spades"])
@pytest.mark.parametrize("operation", ["create", "join"])
def test_table_write_racing_deletion_leaves_no_player_reference(server, monkeypatch, game, operation):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=server.app, raise_app_exceptions=False), base_url="http://test") as client:
            accounts = []
            for i in range(3):
                r = await client.post("/api/auth/register", json=payload(
                    "table-race-fixture", f"table-race-{i}@example.com"))
                assert r.status_code == 200
                accounts.append(r.json())
            uid = accounts[0]["user"]["id"]
            headers = [{"Authorization": "Bearer " + a["token"]} for a in accounts]
            host_room = await client.post("/api/tables/match", headers=headers[1],
                json={"game": game, "visibility": "private"})
            assert host_room.status_code == 200
            code = host_room.json()["id"]
            unrelated = await client.post("/api/tables/match", headers=headers[2],
                json={"game": game, "visibility": "private"})
            assert unrelated.status_code == 200
            other_code = unrelated.json()["id"]
            other_before = await server.db.game_tables.find_one({"_id": other_code})
            entered, resume = asyncio.Event(), asyncio.Event()
            rooms = server.table_service.rooms
            written = {}
            class Rooms:
                def __getattr__(self, name):
                    return getattr(rooms, name)
                async def insert_one(self, doc, *args, **kwargs):
                    if operation == "create":
                        written.update(doc)
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await rooms.insert_one(doc, *args, **kwargs)
                async def replace_one(self, query, doc, *args, **kwargs):
                    if operation == "join":
                        written.update(doc)
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await rooms.replace_one(query, doc, *args, **kwargs)
            monkeypatch.setattr(server.table_service, "rooms", Rooms())
            async def write():
                if operation == "create":
                    return await client.post("/api/tables/match", headers=headers[0],
                        json={"game": game, "visibility": "private"})
                return await client.post(f"/api/tables/{code}/join", headers=headers[0])
            task = asyncio.create_task(write())
            try:
                await asyncio.wait_for(entered.wait(), 5)
                deleted = await client.request("DELETE", "/api/auth/account", headers=headers[0],
                    json={"password": "table-race-fixture"})
                assert deleted.status_code == 200
            finally:
                resume.set()
            response = await asyncio.wait_for(task, 5)
            assert await server.db.users.find_one({"id": uid}) is None
            assert await rooms.count_documents({"participant_ids": uid}) == 0
            assert await rooms.count_documents({"members.id": uid}) == 0
            assert response.status_code in (401, 404, 409, 410)
            assert "members" not in response.json() and "state" not in response.json()
            absent = await client.get(f"/api/tables/{written['_id']}", headers=headers[1])
            assert absent.status_code == 404
            assert await rooms.find_one({"_id": other_code}) == other_before
            assert (await client.get(f"/api/tables/{other_code}", headers=headers[2])).status_code == 200
            if operation == "create":
                assert (await client.get(f"/api/tables/{code}", headers=headers[1])).status_code == 200
    asyncio.run(run())


@pytest.mark.parametrize("game", ["dominoes", "spades"])
@pytest.mark.parametrize("operation", ["create", "join"])
def test_pending_deletion_cannot_create_or_join_table(server, game, operation):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            accounts = []
            for i in range(2):
                r = await client.post("/api/auth/register", json=payload(
                    "pending-table-fixture", f"pending-table-{i}@example.com"))
                assert r.status_code == 200
                accounts.append(r.json())
            headers = [{"Authorization": "Bearer " + a["token"]} for a in accounts]
            created = await client.post("/api/tables/match", headers=headers[1],
                json={"game": game, "visibility": "private"})
            assert created.status_code == 200
            await server.db.users.update_one({"id": accounts[0]["user"]["id"]},
                {"$set": {"account_deletion_pending": True}})
            before = await database_snapshot(server.db)
            if operation == "create":
                response = await client.post("/api/tables/match", headers=headers[0],
                    json={"game": game, "visibility": "private"})
            else:
                response = await client.post(f"/api/tables/{created.json()['id']}/join", headers=headers[0])
            assert response.status_code == 401
            assert await database_snapshot(server.db) == before
    asyncio.run(run())


@pytest.mark.parametrize("operation,deleted_role,pause_write", [
    ("add", "actor", 1), ("add", "actor", 2),
    ("add", "target", 1), ("add", "target", 2),
    ("add", "third", 1), ("add", "third", 2),
    ("remove", "third", 1), ("remove", "third", 2),
])
def test_friend_writes_racing_deletion_do_not_restore_references(
        server, monkeypatch, operation, deleted_role, pause_write):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=server.app, raise_app_exceptions=False), base_url="http://test") as client:
            accounts = []
            for i in range(4):
                r = await client.post("/api/auth/register", json=payload(
                    "friend-race-fixture", f"friend-race-{i}@example.com"))
                assert r.status_code == 200
                accounts.append(r.json())
            ids = [a["user"]["id"] for a in accounts]
            headers = [{"Authorization": "Bearer " + a["token"]} for a in accounts]
            actor, target, third, other = ids
            for index in (0, 1):
                friends = [third, other]
                if operation == "remove":
                    friends.append(ids[1 - index])
                await server.db.users.update_one({"id": ids[index]}, {"$set": {"friend_ids": friends}})
            other_before = await server.db.users.find_one({"id": other})
            entered, resume = asyncio.Event(), asyncio.Event()
            original = server.db
            writes = 0
            class Users:
                def __getattr__(self, name):
                    return getattr(original.users, name)
                async def update_one(self, query, update, *args, **kwargs):
                    nonlocal writes
                    if any("friend_ids" in update.get(key, {}) for key in ("$set", "$addToSet", "$pull")):
                        writes += 1
                        if writes == pause_write:
                            entered.set()
                            await asyncio.wait_for(resume.wait(), 5)
                    return await original.users.update_one(query, update, *args, **kwargs)
            class Database:
                users = Users()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            async def change():
                if operation == "add":
                    return await client.post("/api/friends/add", headers=headers[0],
                        json={"email": "friend-race-1@example.com"})
                return await client.delete(f"/api/friends/{target}", headers=headers[0])
            task = asyncio.create_task(change())
            deleted_index = {"actor": 0, "target": 1, "third": 2}[deleted_role]
            deleted_id = ids[deleted_index]
            try:
                await asyncio.wait_for(entered.wait(), 5)
                removed = await client.request("DELETE", "/api/auth/account", headers=headers[deleted_index],
                    json={"password": "friend-race-fixture"})
                assert removed.status_code == 200
            finally:
                resume.set()
            response = await asyncio.wait_for(task, 5)
            assert await original.users.find_one({"id": deleted_id}) is None
            assert await original.users.count_documents({"friend_ids": deleted_id}) == 0
            assert await original.users.find_one({"id": other}) == other_before
            for uid in (actor, target):
                if uid != deleted_id:
                    survivor = await original.users.find_one({"id": uid})
                    assert other in survivor["friend_ids"]
                    if deleted_role != "third":
                        assert third in survivor["friend_ids"]
            if deleted_role == "third":
                assert response.status_code == 200
                for uid, counterpart in ((actor, target), (target, actor)):
                    survivor = await original.users.find_one({"id": uid})
                    assert (counterpart in survivor["friend_ids"]) == (operation == "add")
            else:
                assert response.status_code in (401, 404)
                assert "friend" not in response.json()
    asyncio.run(run())


@pytest.mark.parametrize("pending_index", [0, 1])
def test_friend_add_rejects_pending_deletion_without_writes(server, pending_index):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            accounts = []
            for i in range(2):
                r = await client.post("/api/auth/register", json=payload(
                    "friend-pending-fixture", f"friend-pending-{i}@example.com"))
                assert r.status_code == 200
                accounts.append(r.json())
            await server.db.users.update_one({"id": accounts[pending_index]["user"]["id"]},
                {"$set": {"account_deletion_pending": True}})
            before = await database_snapshot(server.db)
            response = await client.post("/api/friends/add",
                headers={"Authorization": "Bearer " + accounts[0]["token"]},
                json={"email": "friend-pending-1@example.com"})
            assert response.status_code == (401 if pending_index == 0 else 404)
            assert await database_snapshot(server.db) == before
    asyncio.run(run())

@pytest.mark.parametrize("operation", ["report", "block"])
@pytest.mark.parametrize("deleted_index", [0, 1])
@pytest.mark.parametrize("deletion_state", ["completed", "pending", "none"])
def test_safety_audit_insert_racing_deletion_preserves_pseudonymous_evidence(
        server, monkeypatch, operation, deleted_index, deletion_state):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                base_url="http://test") as client:
            accounts = []
            for i in range(3):
                response = await client.post("/api/auth/register", json=payload(
                    "safety-race-fixture", f"safety-race-{i}@example.com"))
                assert response.status_code == 200
                accounts.append(response.json())
            ids = [a["user"]["id"] for a in accounts]
            headers = [{"Authorization": "Bearer " + a["token"]} for a in accounts]
            original = server.db
            unrelated = {"id": "unrelated-audit", "reporter_user_id": ids[2],
                "reported_user_id": ids[2], "reason": "retained fixture", "status": "resolved"}
            await original.safety_reports.insert_one(deepcopy(unrelated))
            before_unrelated = await original.safety_reports.find_one({"id": unrelated["id"]})
            entered, resume = asyncio.Event(), asyncio.Event()
            inserted = {}
            class Reports:
                def __getattr__(self, name):
                    return getattr(original.safety_reports, name)
                async def insert_one(self, document, *args, **kwargs):
                    inserted.update(deepcopy(document))
                    entered.set()
                    await asyncio.wait_for(resume.wait(), 5)
                    return await original.safety_reports.insert_one(document, *args, **kwargs)
                async def update_one(self, query, update, *args, **kwargs):
                    if '$setOnInsert' in update:
                        inserted.update(deepcopy(update['$setOnInsert']))
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await original.safety_reports.update_one(query, update, *args, **kwargs)
            class Database:
                safety_reports = Reports()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            if operation == "report":
                request = client.post("/api/safety/report", headers=headers[0],
                    json={"reported_user_id": ids[1], "reason": "Synthetic safety report", "context": "friends"})
            else:
                request = client.post(f"/api/safety/block/{ids[1]}", headers=headers[0])
            task = asyncio.create_task(request)
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if deletion_state == "completed":
                    deleted = await client.request("DELETE", "/api/auth/account",
                        headers=headers[deleted_index], json={"password": "safety-race-fixture"})
                    assert deleted.status_code == 200
                elif deletion_state == "pending":
                    await original.users.update_one({"id": ids[deleted_index]},
                        {"$set": {"account_deletion_pending": True}})
            finally:
                resume.set()
            response = await asyncio.wait_for(task, 5)
            expected_status = (401 if deleted_index == 0 else 404) if operation == 'block' and deletion_state != 'none' else 200
            assert response.status_code == expected_status
            retained = await original.safety_reports.find_one({"id": inserted["id"]})
            field = ["reporter_user_id", "reported_user_id"][deleted_index]
            flag = ["reporter_user_deleted", "reported_user_deleted"][deleted_index]
            expected = deepcopy(inserted)
            if deletion_state != "none":
                expected.update({field: server._deleted_account_ref(ids[deleted_index]), flag: True})
            retained.pop("_id")
            assert retained == expected
            if deletion_state != "none":
                assert await original.safety_reports.count_documents({"$or": [
                    {"reporter_user_id": ids[deleted_index]}, {"reported_user_id": ids[deleted_index]}]}) == 0
            assert await original.safety_reports.find_one({"id": unrelated["id"]}) == before_unrelated
            assert (await original.users.find_one({"id": ids[deleted_index]}) is None) == (deletion_state == "completed")
    asyncio.run(run())

@pytest.mark.parametrize("deleted_index", [0, 1])
@pytest.mark.parametrize("deletion_state", ["completed", "pending", "none"])
def test_block_write_racing_deletion_cannot_restore_reference(
        server, monkeypatch, deleted_index, deletion_state):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                base_url="http://test") as client:
            accounts = []
            for i in range(3):
                r = await client.post("/api/auth/register", json=payload(
                    "block-race-fixture", f"block-race-{i}@example.com"))
                assert r.status_code == 200
                accounts.append(r.json())
            ids = [a["user"]["id"] for a in accounts]
            headers = [{"Authorization": "Bearer " + a["token"]} for a in accounts]
            original = server.db
            await original.users.update_one({"id": ids[0]},
                {"$set": {"blocked_user_ids": [ids[2]]}})
            third_before = await original.users.find_one({"id": ids[2]})
            entered, resume = asyncio.Event(), asyncio.Event()
            class Users:
                def __getattr__(self, name):
                    return getattr(original.users, name)
                async def update_one(self, query, update, *args, **kwargs):
                    if "blocked_user_ids" in update.get("$addToSet", {}):
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await original.users.update_one(query, update, *args, **kwargs)
            class Database:
                users = Users()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            task = asyncio.create_task(client.post(f"/api/safety/block/{ids[1]}", headers=headers[0]))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if deletion_state == "completed":
                    deleted = await client.request("DELETE", "/api/auth/account",
                        headers=headers[deleted_index], json={"password": "block-race-fixture"})
                    assert deleted.status_code == 200
                elif deletion_state == "pending":
                    await original.users.update_one({"id": ids[deleted_index]},
                        {"$set": {"account_deletion_pending": True}})
            finally:
                resume.set()
            response = await asyncio.wait_for(task, 5)
            assert await original.users.find_one({"id": ids[2]}) == third_before
            actor = await original.users.find_one({"id": ids[0]})
            if actor:
                assert ids[2] in actor["blocked_user_ids"]
            if deletion_state != "none":
                assert response.status_code == (401 if deleted_index == 0 else 404)
                assert "blocked_user_id" not in response.json()
                assert not actor or ids[1] not in actor["blocked_user_ids"]
                # The audit records a request, retained before the block applies.
                audit = await original.safety_reports.find_one({'context': 'block'})
                assert audit is not None
                field = ['reporter_user_id', 'reported_user_id'][deleted_index]
                assert audit[field] == server._deleted_account_ref(ids[deleted_index])
                assert 'requested a block' in audit['reason']
                assert not actor or actor.get('block_audit_intents', []) == []
                assert not actor or server.safety_token_key(ids[1]) not in actor.get('battle_safety_tokens', {})
            else:
                assert response.status_code == 200
                assert ids[1] in actor["blocked_user_ids"]
                retry = await client.post(f"/api/safety/block/{ids[1]}", headers=headers[0])
                assert retry.status_code == 200 and retry.json()["already_blocked"]
                assert await original.safety_reports.count_documents({}) == 1
    asyncio.run(run())

@pytest.mark.parametrize("timing", ["before", "during", "pending", "none"])
def test_moderator_deletion_pseudonymizes_resolution(server, monkeypatch, timing):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            account = (await client.post("/api/auth/register", json=payload("resolver-fixture"))).json()
            uid = account["user"]["id"]
            original = server.db
            await original.users.update_one({"id": uid}, {"$set": {
                "role": "moderation_operator", "operator_session_id": "synthetic-resolver"}})
            headers = {"Authorization": "Bearer " + server.create_access_token(
                uid, "password-fixture@example.com", "synthetic-resolver")}
            report = {"id": "resolution-fixture", "status": "open",
                "reporter_user_id": "other-reporter", "reported_user_id": "other-target",
                "reason": "Synthetic report"}
            await original.safety_reports.insert_one(deepcopy(report))
            unrelated = dict(report, id="unrelated-resolution", resolved_by_user_id="other-operator")
            await original.safety_reports.insert_one(deepcopy(unrelated))
            before_unrelated = await original.safety_reports.find_one({"id": unrelated["id"]})
            entered, resume = asyncio.Event(), asyncio.Event()
            class Reports:
                def __getattr__(self, name):
                    return getattr(original.safety_reports, name)
                async def update_one(self, query, update, *args, **kwargs):
                    if timing in {"during", "pending"} and update.get("$set", {}).get("resolved_by_user_id") == uid:
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await original.safety_reports.update_one(query, update, *args, **kwargs)
            class Database:
                safety_reports = Reports()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            async def delete():
                response = await client.request("DELETE", "/api/auth/account", headers=headers,
                    json={"password": "resolver-fixture"})
                assert response.status_code == 200
            request = client.patch("/api/safety/moderation/reports/resolution-fixture",
                headers=headers, json={"status": "resolved", "note": "Synthetic resolution"})
            if timing in {"during", "pending"}:
                task = asyncio.create_task(request)
                try:
                    await asyncio.wait_for(entered.wait(), 5)
                    if timing == "pending":
                        await original.users.update_one({"id": uid},
                            {"$set": {"account_deletion_pending": True}})
                    else:
                        await delete()
                finally:
                    resume.set()
                response = await asyncio.wait_for(task, 5)
            else:
                response = await request
                if timing == "before":
                    await delete()
            assert response.status_code == 200
            retained = await original.safety_reports.find_one({"id": report["id"]})
            expected_id = uid if timing == "none" else server._deleted_account_ref(uid)
            assert retained["resolved_by_user_id"] == expected_id
            assert retained.get("resolved_by_user_deleted", False) == (timing != "none")
            assert retained["status"] == "resolved"
            assert retained["resolution_note"] == "Synthetic resolution"
            assert retained["resolved_at"] == response.json()["resolved_at"]
            for field in ("reporter_user_id", "reported_user_id", "reason"):
                assert retained[field] == report[field]
            assert await original.safety_reports.find_one({"id": unrelated["id"]}) == before_unrelated
    asyncio.run(run())

@pytest.mark.parametrize("operation", ["list", "resolve"])
@pytest.mark.parametrize("pending", [True, False])
def test_pending_deletion_operator_cannot_access_moderation(server, operation, pending):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("pending-operator-fixture"))
            assert registered.status_code == 200
            uid = registered.json()["user"]["id"]
            await server.db.users.update_one({"id": uid}, {"$set": {
                "role": "moderation_operator", "operator_session_id": "pending-operator-session",
                "account_deletion_pending": pending}})
            headers = {"Authorization": "Bearer " + server.create_access_token(
                uid, "password-fixture@example.com", "pending-operator-session")}
            report = {"id": "pending-operator-report", "status": "open",
                "reporter_user_id": "other-reporter", "reported_user_id": "other-target",
                "reason": "Private synthetic evidence"}
            await server.db.safety_reports.insert_one(deepcopy(report))
            before = await server.db.safety_reports.find_one({"id": report["id"]})
            if operation == "list":
                response = await client.get("/api/safety/moderation/reports", headers=headers)
            else:
                response = await client.patch("/api/safety/moderation/reports/" + report["id"],
                    headers=headers, json={"status": "resolved", "note": "Synthetic decision"})
            assert response.status_code == (401 if pending else 200)
            if pending:
                assert "reports" not in response.json()
                assert "Private synthetic evidence" not in response.text
                assert await server.db.safety_reports.find_one({"id": report["id"]}) == before
                # This narrower authorization fence must not prevent password-confirmed cleanup retries.
                deleted = await client.request("DELETE", "/api/auth/account", headers=headers,
                    json={"password": "pending-operator-fixture"})
                assert deleted.status_code == 200
                assert await server.db.users.find_one({"id": uid}) is None
                assert await server.db.safety_reports.find_one({"id": report["id"]}) == before
            elif operation == "list":
                assert response.json()["reports"][0]["id"] == report["id"]
            else:
                assert (await server.db.safety_reports.find_one({"id": report["id"]}))["status"] == "resolved"
    asyncio.run(run())

@pytest.mark.parametrize("write_completed", [False, True])
def test_moderator_deletion_cleanup_retries_after_audit_failure(server, monkeypatch, write_completed):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=server.app, raise_app_exceptions=False), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("audit-retry-fixture"))
            assert registered.status_code == 200
            uid = registered.json()["user"]["id"]
            original = server.db
            await original.users.update_one({"id": uid}, {"$set": {
                "role": "moderation_operator", "operator_session_id": "audit-retry-session"}})
            headers = {"Authorization": "Bearer " + server.create_access_token(
                uid, "password-fixture@example.com", "audit-retry-session")}
            audit = {"id": "retry-audit", "status": "resolved",
                "reporter_user_id": "other-reporter", "reported_user_id": "other-target",
                "resolved_by_user_id": uid, "resolution_note": "Retained synthetic decision",
                "resolved_at": "2026-01-01T00:00:00Z"}
            await original.safety_reports.insert_one(deepcopy(audit))
            unrelated = dict(audit, id="other-audit", resolved_by_user_id="other-operator")
            await original.safety_reports.insert_one(deepcopy(unrelated))
            unrelated_before = await original.safety_reports.find_one({"id": unrelated["id"]})
            class Reports:
                def __getattr__(self, name):
                    return getattr(original.safety_reports, name)
                async def update_many(self, query, update, *args, **kwargs):
                    if query == {"resolved_by_user_id": uid}:
                        if write_completed:
                            await original.safety_reports.update_many(query, update, *args, **kwargs)
                        raise RuntimeError("synthetic audit cleanup interruption")
                    return await original.safety_reports.update_many(query, update, *args, **kwargs)
            class Database:
                safety_reports = Reports()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            failed = await client.request("DELETE", "/api/auth/account", headers=headers,
                json={"password": "audit-retry-fixture"})
            assert failed.status_code == 500
            monkeypatch.setattr(server, "db", original)
            assert (await original.users.find_one({"id": uid}))["account_deletion_pending"] is True
            expected = deepcopy(audit)
            if write_completed:
                expected.update(resolved_by_user_id=server._deleted_account_ref(uid),
                    resolved_by_user_deleted=True)
            actual = await original.safety_reports.find_one({"id": audit["id"]}, {"_id": 0})
            assert actual == expected
            assert (await client.get("/api/safety/moderation/reports", headers=headers)).status_code == 401
            rejected = await client.request("DELETE", "/api/auth/account", headers=headers,
                json={"password": "wrong-fixture"})
            assert rejected.status_code == 401
            assert await original.safety_reports.find_one({"id": audit["id"]}, {"_id": 0}) == expected
            retried = await client.request("DELETE", "/api/auth/account", headers=headers,
                json={"password": "audit-retry-fixture"})
            assert retried.status_code == 200
            assert await original.users.find_one({"id": uid}) is None
            expected.update(resolved_by_user_id=server._deleted_account_ref(uid),
                resolved_by_user_deleted=True)
            assert await original.safety_reports.find_one({"id": audit["id"]}, {"_id": 0}) == expected
            assert await original.safety_reports.count_documents({"id": audit["id"]}) == 1
            assert await original.safety_reports.find_one({"id": unrelated["id"]}) == unrelated_before
            assert (await client.get("/api/safety/moderation/reports", headers=headers)).status_code == 401
    asyncio.run(run())

@pytest.mark.parametrize("delete_during_heartbeat", [True, False])
def test_session_profile_does_not_return_deleted_account(server, monkeypatch, delete_during_heartbeat):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("heartbeat-race-fixture"))
            assert registered.status_code == 200
            account = registered.json()
            uid = account["user"]["id"]
            headers = {"Authorization": "Bearer " + account["token"]}
            original = server.db
            entered, resume = asyncio.Event(), asyncio.Event()
            class Users:
                def __getattr__(self, name):
                    return getattr(original.users, name)
                async def update_one(self, query, update, *args, **kwargs):
                    if "last_seen" in update.get("$set", {}):
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await original.users.update_one(query, update, *args, **kwargs)
            class Database:
                users = Users()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            task = asyncio.create_task(client.get("/api/auth/me", headers=headers))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if delete_during_heartbeat:
                    deleted = await client.request("DELETE", "/api/auth/account", headers=headers,
                        json={"password": "heartbeat-race-fixture"})
                    assert deleted.status_code == 200
            finally:
                resume.set()
            response = await asyncio.wait_for(task, 5)
            assert response.status_code == (401 if delete_during_heartbeat else 200)
            if delete_during_heartbeat:
                assert "user" not in response.json()
                assert account["user"]["email"] not in response.text
                assert await original.users.find_one({"id": uid}) is None
            else:
                assert response.json()["user"]["id"] == uid
                assert (await original.users.find_one({"id": uid})).get("last_seen")
    asyncio.run(run())

@pytest.mark.parametrize("deletion_state", ["completed", "pending", "none"])
def test_login_rechecks_account_after_initial_lookup(server, monkeypatch, deletion_state):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("login-race-fixture"))
            assert registered.status_code == 200
            uid = registered.json()["user"]["id"]
            headers = {"Authorization": "Bearer " + registered.json()["token"]}
            original = server.db
            entered, resume = asyncio.Event(), asyncio.Event()
            class Users:
                def __getattr__(self, name):
                    return getattr(original.users, name)
                async def find_one(self, query, *args, **kwargs):
                    result = await original.users.find_one(query, *args, **kwargs)
                    if query == {"email": "password-fixture@example.com"} and not entered.is_set():
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return result
            class Database:
                users = Users()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, "db", Database())
            task = asyncio.create_task(client.post("/api/auth/login", json=payload("login-race-fixture")))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                if deletion_state == "completed":
                    deleted = await client.request("DELETE", "/api/auth/account", headers=headers,
                        json={"password": "login-race-fixture"})
                    assert deleted.status_code == 200
                elif deletion_state == "pending":
                    await original.users.update_one({"id": uid}, {"$set": {"account_deletion_pending": True}})
            finally:
                resume.set()
            response = await asyncio.wait_for(task, 5)
            assert response.status_code == (401 if deletion_state == "completed" else 200)
            if deletion_state == "completed":
                assert "token" not in response.json() and "user" not in response.json()
                assert await original.users.find_one({"id": uid}) is None
            else:
                assert response.json()["user"]["id"] == uid
                assert response.json()["user"].get("account_deletion_pending") is (deletion_state == "pending")
                if deletion_state == "pending":
                    recovery_headers = {"Authorization": "Bearer " + response.json()["token"]}
                    deleted = await client.request("DELETE", "/api/auth/account", headers=recovery_headers,
                        json={"password": "login-race-fixture"})
                    assert deleted.status_code == 200
                    assert await original.users.find_one({"id": uid}) is None
    asyncio.run(run())

@pytest.mark.parametrize("pending", [True, False])
def test_deletion_recovery_state_survives_login_and_refresh(server, pending):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://test") as client:
            registered = await client.post("/api/auth/register", json=payload("recovery-contract-fixture"))
            assert registered.status_code == 200
            assert registered.json()["user"].get("account_deletion_pending") is False
            uid = registered.json()["user"]["id"]
            if pending:
                await server.db.users.update_one({"id": uid}, {"$set": {"account_deletion_pending": True}})
            logged = await client.post("/api/auth/login", json=payload("recovery-contract-fixture"))
            assert logged.status_code == 200
            assert logged.json()["user"].get("account_deletion_pending") is pending
            headers = {"Authorization": "Bearer " + logged.json()["token"]}
            refreshed = await client.get("/api/auth/me", headers=headers)
            assert refreshed.status_code == 200
            assert refreshed.json()["user"].get("account_deletion_pending") is pending
            assert "password_hash" not in refreshed.json()["user"]
            if pending:
                deleted = await client.request("DELETE", "/api/auth/account", headers=headers,
                    json={"password": "recovery-contract-fixture"})
                assert deleted.status_code == 200
                assert (await client.get("/api/auth/me", headers=headers)).status_code == 401
    asyncio.run(run())

@pytest.mark.parametrize('history', [
    False, [], 'invalid',
    {'rmc.freeze.pack5': False}, {'rmc.freeze.pack5': {}},
    {'rmc.freeze.pack5': 'invalid'},
    *[{'rmc.freeze.pack5': [{'id': 'valid-before-invalid'}, item]} for item in
      [None, [], 'invalid', {}, {'id': None}, {'id': True}, {'id': 7},
       {'id': ['invalid']}, {'id': {'nested': 'invalid'}}, {'id': ''}, {'id': '  '}]],
])
def test_iap_sync_rejects_malformed_history_before_any_credit(server, monkeypatch, history):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, raise_app_exceptions=False), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('history-validation-password'))).json()
            uid = account['user']['id']
            headers = {'Authorization': 'Bearer ' + account['token']}
            before = await database_snapshot(server.db)
            provider = AsyncMock(return_value={'non_subscriptions': history})
            monkeypatch.setattr(server, '_rc_get_subscriber', provider)
            body = {'product_id': server.FREEZE_PACK_5_ID}
            response = await client.post('/api/iap/sync', headers=headers, json=body)
            assert response.status_code == 503
            assert response.json() == {'detail': 'Purchase verification is temporarily unavailable'}
            assert await database_snapshot(server.db) == before
            # A repaired response must still be able to claim the first valid ID.
            provider.return_value = {'non_subscriptions': {server.FREEZE_PACK_5_ID: [
                {'id': 'valid-before-invalid', 'future_field': {'safe': True}},
                {'id': 'valid-before-invalid'}]}}
            retry = await client.post('/api/iap/sync', headers=headers, json=body)
            assert retry.status_code == 200 and retry.json()['credited'] == 5
            replay = await client.post('/api/iap/sync', headers=headers, json=body)
            assert replay.status_code == 200 and replay.json()['credited'] == 0
            user = await server.db.users.find_one({'id': uid})
            assert user['processed_iap'] == ['valid-before-invalid']
            assert user['freezes_available'] == 5
    asyncio.run(run())

@pytest.mark.parametrize('subscriber', [{}, {'non_subscriptions': None}, {'non_subscriptions': {}},
    {'non_subscriptions': {'rmc.freeze.pack5': None}}, {'non_subscriptions': {'rmc.freeze.pack5': []}},
    {'non_subscriptions': {'unrelated-product': 'unconsumed-provider-data'}}])
def test_iap_sync_accepts_empty_purchase_history(server, monkeypatch, subscriber):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, '_rc_get_subscriber', AsyncMock(return_value=subscriber))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('empty-history-password'))).json()
            before = await database_snapshot(server.db)
            response = await client.post('/api/iap/sync', json={'product_id': server.FREEZE_PACK_5_ID},
                headers={'Authorization': 'Bearer ' + account['token']})
            assert response.status_code == 200 and response.json()['credited'] == 0
            assert await database_snapshot(server.db) == before
    asyncio.run(run())

@pytest.mark.parametrize('route', ['sync', 'webhook'])
def test_iap_credit_logs_exclude_account_and_transaction_identifiers(server, monkeypatch, caplog, route):
    import logging
    async def run():
        await server.startup()
        caplog.set_level(logging.INFO)
        monkeypatch.setenv('REVENUECAT_WEBHOOK_TOKEN', 'synthetic-private-webhook-token')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('private-log-password'))).json()
            uid = account['user']['id']
            transaction_id = 'synthetic-private-transaction'
            monkeypatch.setattr(server, '_rc_get_subscriber', AsyncMock(return_value={
                'non_subscriptions': {server.FREEZE_PACK_5_ID: [{'id': transaction_id}]}}))
            if route == 'sync':
                args = {'headers': {'Authorization': 'Bearer ' + account['token']},
                        'json': {'product_id': server.FREEZE_PACK_5_ID}}
            else:
                args = {'headers': {'Authorization': 'Bearer synthetic-private-webhook-token'},
                        'json': {'event': {'id': 'synthetic-private-event', 'app_user_id': uid,
                            'product_id': server.FREEZE_PACK_5_ID, 'transaction_id': transaction_id,
                            'type': 'NON_RENEWING_PURCHASE'}}}
            caplog.clear()
            response = await client.post('/api/iap/' + route, **args)
            assert response.status_code == 200
            assert (await server.db.users.find_one({'id': uid}))['freezes_available'] == 5
            assert 'IAP: credited 5 freezes across 1 transaction(s)' in caplog.text
            for sensitive in (uid, transaction_id, account['token'], 'synthetic-private-webhook-token', 'synthetic-private-event'):
                assert sensitive not in caplog.text
            caplog.clear()
            replay = await client.post('/api/iap/' + route, **args)
            assert replay.status_code == 200
            assert 'IAP: credited' not in caplog.text
    asyncio.run(run())

@pytest.mark.parametrize('result', ['success', 'status', 'json', 'transport'])
def test_revenuecat_lookup_logs_exclude_private_url_and_payload(server, monkeypatch, caplog, result):
    import logging
    from urllib.parse import quote
    private_id = 'synthetic-private-user+email@example.test'
    private_secret = 'synthetic-private-provider-key'
    private_payload = 'synthetic-private-provider-payload'
    monkeypatch.setenv('REVENUECAT_SECRET_KEY', private_secret)
    caplog.set_level(logging.INFO)
    real_client = httpx.AsyncClient
    def handler(request):
        assert request.headers['Authorization'] == 'Bearer ' + private_secret
        if result == 'transport':
            raise httpx.ConnectError(private_payload + str(request.url), request=request)
        if result == 'status':
            return httpx.Response(503, text=private_payload)
        if result == 'json':
            return httpx.Response(200, text=private_payload)
        return httpx.Response(200, json={'subscriber': {'non_subscriptions': {}}})
    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    caplog.clear()
    response = asyncio.run(server._rc_get_subscriber(private_id))
    assert response == ({'non_subscriptions': {}} if result == 'success' else None)
    for sensitive in (private_id, quote(private_id, safe=''), private_secret, private_payload, '/subscribers/'):
        assert sensitive not in caplog.text
    expected = {'status': 'RevenueCat subscriber lookup returned status 503',
                'json': 'RevenueCat subscriber response was not valid JSON',
                'transport': 'RevenueCat subscriber lookup transport failed'}
    if result in expected:
        assert expected[result] in caplog.text

@pytest.mark.parametrize('refill_date', [None, '2020-01-01', 'invalid-date', 'recent'])
@pytest.mark.parametrize('balance', [0, 5])
def test_game_refill_preserves_unused_freeze_credits(server, monkeypatch, refill_date, balance):
    async def run():
        await server.startup()
        today = server.today_str()
        stored_date = today if refill_date == 'recent' else refill_date
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 999})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('freeze-retention-password'))).json()
            uid = account['user']['id']
            await server.db.users.update_one({'id': uid}, {'$set': {
                'freezes_available': balance, 'freezes_last_refill': stored_date,
                'processed_iap': ['synthetic-already-credited-purchase']}})
            args = {'headers': {'Authorization': 'Bearer ' + account['token']},
                    'json': {'game_id': sorted(server.GAME_IDS)[0], 'won': False, 'score': 1}}
            expected = balance if refill_date == 'recent' else max(balance, 1)
            for _ in range(2):
                response = await client.post('/api/games/submit', **args)
                assert response.status_code == 200
                assert response.json()['user']['freezes_available'] == expected
                assert response.json()['freeze_used'] is False
                current = await server.db.users.find_one({'id': uid})
                assert current['freezes_available'] == expected
                assert current['freezes_last_refill'] == today
                assert current['processed_iap'] == ['synthetic-already-credited-purchase']
    asyncio.run(run())

@pytest.mark.parametrize('refill_date', [None, '2020-01-01', 'invalid-date', 'recent'])
def test_game_refill_consumes_only_one_credit_for_streak_protection(server, monkeypatch, refill_date):
    async def run():
        await server.startup()
        today = server.today_str()
        day_before = (server.datetime.now(server.timezone.utc).date() - server.timedelta(days=2)).isoformat()
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 1})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('freeze-consumption-password'))).json()
            uid = account['user']['id']
            await server.db.users.update_one({'id': uid}, {'$set': {
                'freezes_available': 5, 'freezes_last_refill': today if refill_date == 'recent' else refill_date,
                'streak': 3, 'streak_last_date': day_before}})
            args = {'headers': {'Authorization': 'Bearer ' + account['token']},
                    'json': {'game_id': sorted(server.GAME_IDS)[0], 'won': False, 'score': 1}}
            response = await client.post('/api/games/submit', **args)
            assert response.status_code == 200
            assert response.json()['freeze_used'] is True
            assert response.json()['user']['streak'] == 4
            assert response.json()['user']['freezes_available'] == 4
            repeat = await client.post('/api/games/submit', **args)
            assert repeat.status_code == 200
            assert repeat.json()['freeze_used'] is False
            assert repeat.json()['user']['freezes_available'] == 4
    asyncio.run(run())

@pytest.mark.parametrize('consume', [False, True])
@pytest.mark.parametrize('refill_due', [False, True])
def test_score_racing_purchase_preserves_credit(server, monkeypatch, consume, refill_due):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 1 if consume else 999})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('score-purchase-race'))).json()
            uid = account['user']['id']
            day_before = (server.datetime.now(server.timezone.utc).date() - server.timedelta(days=2)).isoformat()
            await server.db.users.update_one({'id': uid}, {'$set': {'freezes_available': 2,
                'freezes_last_refill': '2020-01-01' if refill_due else server.today_str(),
                'streak': 3, 'streak_last_date': day_before}})
            original = server.db.users.update_one
            injected = False
            async def interleave(query, update, *args, **kwargs):
                nonlocal injected
                if 'stats' in update.get('$set', {}) and not injected:
                    injected = True
                    assert await server._credit_freeze_pack(uid, ['synthetic-racing-purchase']) == 1
                return await original(query, update, *args, **kwargs)
            install_score_update_hook(server, monkeypatch, interleave)
            response = await client.post('/api/games/submit', headers={'Authorization': 'Bearer ' + account['token']},
                json={'game_id': 'chess', 'won': False, 'score': 1})
            assert response.status_code == 200
            current = await server.db.users.find_one({'id': uid})
            assert current['freezes_available'] == 7 - int(consume)
            assert current['total_plays'] == 1
            assert current['processed_iap'] == ['synthetic-racing-purchase']
            assert await server.db.game_events.count_documents({'user_id': uid}) == 1
            assert await server._credit_freeze_pack(uid, ['synthetic-racing-purchase']) == 0
    asyncio.run(run())


def test_score_racing_score_claims_daily_reward_and_freeze_once(server, monkeypatch):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 1})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('score-score-race'))).json()
            uid = account['user']['id']
            await server.db.users.update_one({'id': uid}, {'$set': {'freezes_available': 2,
                'freezes_last_refill': server.today_str(), 'streak': 3,
                'streak_last_date': (server.datetime.now(server.timezone.utc).date() - server.timedelta(days=2)).isoformat()}})
            original = server.db.users.update_one
            other = None
            injected = False
            args = {'headers': {'Authorization': 'Bearer ' + account['token']},
                    'json': {'game_id': 'chess', 'won': False, 'score': 1}}
            async def interleave(query, update, *a, **kw):
                nonlocal injected, other
                if 'stats' in update.get('$set', {}) and not injected:
                    injected = True
                    other = await client.post('/api/games/submit', **args)
                return await original(query, update, *a, **kw)
            install_score_update_hook(server, monkeypatch, interleave)
            first = await client.post('/api/games/submit', **args)
            assert first.status_code == other.status_code == 200
            current = await server.db.users.find_one({'id': uid})
            assert current['total_plays'] == 2
            assert current['freezes_available'] == 1 and current['streak'] == 4
            assert sum(r.json()['challenge_completed'] for r in (first, other)) == 1
            assert sum(r.json()['freeze_used'] for r in (first, other)) == 1
            assert current['xp'] == sum(r.json()['xp_gained'] for r in (first, other))
            assert await server.db.game_events.count_documents({'user_id': uid}) == 2
    asyncio.run(run())


def test_score_conflict_retry_is_bounded_without_score_side_effects(server, monkeypatch):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('score-contention-test'))).json()
            uid = account['user']['id']
            await server.db.users.update_one({'id': uid}, {'$set': {'freezes_available': 0}})
            before = await server.db.users.find_one({'id': uid})
            original = server.db.users.update_one
            attempts = 0
            async def interleave(query, update, *a, **kw):
                nonlocal attempts
                if 'stats' in update.get('$set', {}):
                    attempts += 1
                    assert attempts <= 3
                    await server._credit_freeze_pack(uid, ['synthetic-contention-' + str(attempts)])
                return await original(query, update, *a, **kw)
            install_score_update_hook(server, monkeypatch, interleave)
            response = await client.post('/api/games/submit', headers={'Authorization': 'Bearer ' + account['token']},
                json={'game_id': 'chess', 'won': False, 'score': 1})
            assert response.status_code == 409 and attempts == 3
            current = await server.db.users.find_one({'id': uid})
            assert current['freezes_available'] == 15
            for field in ('stats', 'daily', 'xp', 'total_plays', 'streak'):
                assert current.get(field) == before.get(field)
            assert await server.db.game_events.count_documents({'user_id': uid}) == 0
    asyncio.run(run())


def install_score_update_hook(server, monkeypatch, interleave):
    original = server.db
    users = original.users
    class Users:
        update_one = staticmethod(interleave)
        def __getattr__(self, name):
            return getattr(users, name)
    class Database:
        def __getattr__(self, name):
            return Users() if name == 'users' else getattr(original, name)
    monkeypatch.setattr(server, 'db', Database())


@pytest.mark.parametrize("signed_in", [False, True])
@pytest.mark.parametrize("endpoint", [
    "/api/games/leaderboard",
    "/api/games/leaderboard/chess",
    "/api/games/leaderboard-week",
])
def test_leaderboards_hide_pending_deletion_preserve_blocking(server, signed_in, endpoint):
    async def run():
        viewer = {"id": "viewer", "blocked_user_ids": ["blocked-by-viewer"]}
        async def optional_viewer():
            return viewer if signed_in else None
        server.app.dependency_overrides[server.get_optional_current_user] = optional_viewer
        ids = ["active", "pending", "blocked-by-viewer", "blocks-viewer"]
        for uid in ids:
            doc = {"id": uid, "name": uid, "total_wins": 1, "total_plays": 1,
                   "stats": {"chess": {"plays": 1, "wins": 1, "best_score": 10}}}
            if uid == "pending":
                doc["account_deletion_pending"] = True
            if uid == "blocks-viewer":
                doc["blocked_user_ids"] = ["viewer"]
            # Active legacy accounts intentionally have no deletion marker.
            await server.db.users.insert_one(doc)
            await server.db.game_events.insert_one({
                "user_id": uid, "game_id": "chess", "won": True,
                "created_at": server.datetime.now(server.timezone.utc).isoformat(),
            })
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://test") as client:
            response = await client.get(endpoint)
        assert response.status_code == 200, response.text
        rows = response.json()["rows"]
        visible = {row.get("user_id", row.get("id")) for row in rows}
        expected = {"active"} if signed_in else {"active", "blocked-by-viewer", "blocks-viewer"}
        assert visible == expected
    asyncio.run(run())


@pytest.mark.parametrize("endpoint", [
    "/api/games/leaderboard", "/api/games/leaderboard/chess", "/api/games/leaderboard-week",
])
@pytest.mark.parametrize("limit", ["-1", "0", "1001", "999999999999999999999999999999"])
def test_leaderboards_reject_invalid_limits_before_database(server, monkeypatch, endpoint, limit):
    class NoDatabase:
        name = server.db.name
        def __getattr__(self, key):
            raise AssertionError("Invalid limit must not query the database")
    monkeypatch.setattr(server, "db", NoDatabase())
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://test") as client:
            response = await client.get(endpoint, params={"limit": limit})
        assert response.status_code == 422
        assert any(e["loc"] == ["query", "limit"] for e in response.json()["detail"])
    asyncio.run(run())


@pytest.mark.parametrize("endpoint", [
    "/api/games/leaderboard", "/api/games/leaderboard/chess", "/api/games/leaderboard-week",
])
@pytest.mark.parametrize("limit", [None, "1", "20", "1000"])
def test_leaderboards_accept_bounded_limits(server, endpoint, limit):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://test") as client:
            response = await client.get(endpoint, params={} if limit is None else {"limit": limit})
        assert response.status_code == 200
        assert response.json()["rows"] == []
    asyncio.run(run())


@pytest.mark.parametrize('game_id', [
    'memory','snakes','connect4','checkers','rps','crazy8','chess','uno',
    'ludo','scrabble','dominoes','spades','gofish','oldmaid','jenga',
])
@pytest.mark.parametrize('signed_in', [False, True])
def test_game_leaderboard_missing_scores_rank_last_within_equal_wins(server, game_id, signed_in):
    async def run():
        async def optional_viewer():
            return {'id':'viewer','blocked_user_ids':[]} if signed_in else None
        server.app.dependency_overrides[server.get_optional_current_user] = optional_viewer
        fixtures = [
            ('no-score',2,None), ('score-ten',2,10), ('score-one',2,1),
            ('score-zero',2,0), ('more-wins',3,None), ('fewer-wins',1,10000),
        ]
        for uid,wins,score in fixtures:
            await server.db.users.insert_one({'id':uid,'name':uid,
                'stats':{game_id:{'plays':5,'wins':wins,'best_score':score}}})
        await server.db.users.insert_one({'id':'missing-field','name':'missing-field',
            'stats':{game_id:{'plays':5,'wins':2}}})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url='http://test') as client:
            full = await client.get('/api/games/leaderboard/' + game_id)
            limited = await client.get('/api/games/leaderboard/' + game_id, params={'limit':2})
        assert full.status_code == limited.status_code == 200
        rows = full.json()['rows']
        expected_scores = (['score-zero','score-one','score-ten'] if game_id == 'memory'
                           else ['score-ten','score-one','score-zero'])
        assert [row['user_id'] for row in rows[:4]] == ['more-wins'] + expected_scores
        assert {row['user_id'] for row in rows[4:6]} == {'no-score','missing-field'}
        assert all(row['best_score'] is None for row in rows[4:6])
        assert rows[-1]['user_id'] == 'fewer-wins'
        assert limited.json()['rows'] == rows[:2]
        assert next(row for row in rows if row['user_id'] == 'score-zero')['best_score'] == 0
    asyncio.run(run())


@pytest.mark.parametrize('instant', ['2026-12-11T15:00:00+00:00', '2026-12-14T00:00:00+00:00'])
@pytest.mark.parametrize('game_filter', [None, 'chess'])
@pytest.mark.parametrize('signed_in', [False, True])
def test_weekly_leaderboard_uses_one_clock_and_excludes_future_results(server, monkeypatch, instant, game_filter, signed_in):
    real_datetime = server.datetime
    now = real_datetime.fromisoformat(instant)
    day = now - server.timedelta(days=now.weekday())
    start = real_datetime(day.year,day.month,day.day,tzinfo=server.timezone.utc)
    clock_calls = []
    class RequestClock(real_datetime):
        @classmethod
        def now(cls, tz=None):
            clock_calls.append(tz)
            # A second clock read can cross a boundary; the request must use one instant.
            return now if len(clock_calls) == 1 else now + server.timedelta(days=7)
    monkeypatch.setattr(server, 'datetime', RequestClock)
    async def run():
        async def optional_viewer():
            return {'id':'viewer','blocked_user_ids':[]} if signed_in else None
        server.app.dependency_overrides[server.get_optional_current_user] = optional_viewer
        for uid in ['current','old-only','future-only']:
            await server.db.users.insert_one({'id':uid,'name':uid})
        fixtures = [
            ('current','chess',start,True), ('current','chess',now,False),
            ('current','memory',now,True),
            ('old-only','chess',start-server.timedelta(microseconds=1),True),
            ('future-only','chess',now+server.timedelta(microseconds=1),True),
            ('future-only','chess',start+server.timedelta(days=7),True),
        ]
        for uid,game,stamp,won in fixtures:
            await server.db.game_events.insert_one({'user_id':uid,'game_id':game,
                'created_at':stamp.isoformat(),'won':won})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
            response = await client.get('/api/games/leaderboard-week',params={} if game_filter is None else {'game_id':game_filter})
        assert response.status_code == 200
        result = response.json()
        assert result['window'] == 'week' and result['since'] == start.isoformat()
        assert [r['user_id'] for r in result['rows']] == ['current']
        assert (result['rows'][0]['plays'],result['rows'][0]['wins']) == ((3,2) if game_filter is None else (2,1))
        assert clock_calls == [server.timezone.utc]
    asyncio.run(run())


@pytest.mark.parametrize('viewer_blocks', [False, True])
@pytest.mark.parametrize('active_deletion_marker', [None, False])
def test_friends_hide_pending_deletion_and_reverse_blocks_with_stale_relationships(server, viewer_blocks, active_deletion_marker):
    async def run():
        ids = ['active','pending','blocks-viewer','viewer-blocked','already-deleted']
        viewer = {'id':'viewer','friend_ids':ids,
                  'blocked_user_ids':['viewer-blocked'] if viewer_blocks else []}
        async def authenticated_viewer():
            return viewer
        server.app.dependency_overrides[server.get_current_user] = authenticated_viewer
        for uid in ids[:-1]:
            doc = {'id':uid,'name':uid,'xp':42,'total_wins':3,
                   'last_seen':server.datetime.now(server.timezone.utc).isoformat(),
                   'email':'private-fixture@example.com','password_hash':'synthetic-private-value'}
            if active_deletion_marker is not None:
                doc['account_deletion_pending'] = active_deletion_marker
            if uid == 'pending':
                doc['account_deletion_pending'] = True
            if uid == 'blocks-viewer':
                doc['blocked_user_ids'] = ['viewer']
            await server.db.users.insert_one(doc)
        before = await server.db.users.find({}).to_list(10)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
            response = await client.get('/api/friends')
        assert response.status_code == 200
        friends = response.json()['friends']
        assert {f['id'] for f in friends} == ({'active'} if viewer_blocks else {'active','viewer-blocked'})
        for friend in friends:
            assert set(friend) == {'id','name','avatar','total_wins','xp','online'}
            assert friend['xp'] == 42 and friend['total_wins'] == 3 and friend['online'] is True
        # Reads must not alter friendship, block or deletion state.
        assert await server.db.users.find({}).to_list(10) == before
        assert viewer['friend_ids'] == ids
    asyncio.run(run())


@pytest.mark.parametrize('last_seen,expected', [
    ('2026-12-12T01:00:00+00:00', True),
    ('2026-12-12T00:58:30.000001+00:00', True),
    ('2026-12-12T00:58:30+00:00', False),
    ('2026-12-12T00:58:29.999999+00:00', False),
    ('2026-12-12T01:00:00.000001+00:00', False),
    ('2027-01-01T00:00:00+00:00', False),
    ('2026-12-11T17:00:00-08:00', True),
    ('2026-12-12T01:00:00', False),
    ('not-a-timestamp', False),
    (None, False),
])
def test_friend_presence_requires_recent_nonfuture_timestamp(server, monkeypatch, last_seen, expected):
    from datetime import datetime, timezone
    instant = datetime(2026, 12, 12, 1, tzinfo=timezone.utc)
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant
    monkeypatch.setattr(server, 'datetime', FixedClock)
    async def run():
        async def authenticated_viewer():
            return {'id': 'viewer', 'friend_ids': ['friend']}
        server.app.dependency_overrides[server.get_current_user] = authenticated_viewer
        await server.db.users.insert_one({'id': 'friend', 'name': 'Friend',
            'last_seen': last_seen, 'xp': 42, 'total_wins': 3})
        before = await server.db.users.find_one({'id': 'friend'})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            response = await client.get('/api/friends')
        assert response.status_code == 200
        assert response.json()['friends'] == [{'id': 'friend', 'name': 'Friend',
            'avatar': None, 'xp': 42, 'total_wins': 3, 'online': expected}]
        assert await server.db.users.find_one({'id': 'friend'}) == before
    asyncio.run(run())


@pytest.mark.parametrize('blocker', ['actor', 'target', None])
@pytest.mark.parametrize('pause_write', [0, 1, 2])
def test_friend_add_respects_blocks_before_and_during_writes(server, monkeypatch, blocker, pause_write):
    async def run():
        original = server.db
        docs = {uid: {'id': uid, 'email': uid + '@example.com', 'name': uid,
                     'friend_ids': ['unrelated'], 'blocked_user_ids': []}
                for uid in ['actor', 'target', 'unrelated']}
        for doc in docs.values():
            await original.users.insert_one(deepcopy(doc))
        async def authenticated(request: server.Request):
            # Deliberately stale authentication snapshots cannot override a later block.
            return deepcopy(docs[request.headers.get('x-fixture-user', 'actor')])
        server.app.dependency_overrides[server.get_current_user] = authenticated
        unrelated_before = await original.users.find_one({'id': 'unrelated'})
        entered, resume = asyncio.Event(), asyncio.Event()
        writes = 0
        class Users:
            def __getattr__(self, name):
                return getattr(original.users, name)
            async def update_one(self, query, update, *args, **kwargs):
                nonlocal writes
                if 'friend_ids' in update.get('$addToSet', {}):
                    writes += 1
                    if writes == pause_write:
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                return await original.users.update_one(query, update, *args, **kwargs)
        class Database:
            users = Users()
            def __getattr__(self, name):
                return getattr(original, name)
        monkeypatch.setattr(server, 'db', Database())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            async def block():
                if blocker:
                    other = 'target' if blocker == 'actor' else 'actor'
                    r = await client.post('/api/safety/block/' + other, headers={'x-fixture-user': blocker})
                    assert r.status_code == 200
            if pause_write == 0:
                await block()
            before = await original.users.find({}).to_list(10)
            task = asyncio.create_task(client.post('/api/friends/add', json={'email': 'target@example.com'}))
            if pause_write:
                try:
                    await asyncio.wait_for(entered.wait(), 5)
                    await block()
                finally:
                    resume.set()
            response = await asyncio.wait_for(task, 5)
            assert response.status_code == (404 if blocker else 200)
            if blocker:
                assert response.json() == {'detail': 'No player with that email'}
                if not pause_write:
                    assert writes == 0
                    assert await original.users.find({}).to_list(10) == before
            for uid, other in [('actor', 'target'), ('target', 'actor')]:
                current = await original.users.find_one({'id': uid})
                assert ('unrelated' in current['friend_ids'])
                assert (other in current['friend_ids']) == (blocker is None)
                assert current['blocked_user_ids'] == ([other] if uid == blocker else [])
            assert await original.users.find_one({'id': 'unrelated'}) == unrelated_before
    asyncio.run(run())


@pytest.mark.parametrize('fail_write', [1, 2])
@pytest.mark.parametrize('after_commit', [False, True])
@pytest.mark.parametrize('blocker', [None, 0, 1])
def test_authenticated_friend_retry_after_uncertain_write(server, monkeypatch, fail_write, after_commit, blocker):
    from pymongo.errors import AutoReconnect
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(
                app=server.app, raise_app_exceptions=False), base_url='http://test') as client:
            accounts = []
            for i in range(3):
                r = await client.post('/api/auth/register', json=payload(
                    'friend-retry-fixture', f'friend-retry-{i}@example.com'))
                assert r.status_code == 200
                accounts.append(r.json())
            ids = [a['user']['id'] for a in accounts]
            headers = [{'Authorization': 'Bearer ' + a['token']} for a in accounts]
            original = server.db
            for uid in ids[:2]:
                await original.users.update_one({'id': uid}, {'$set': {'friend_ids': [ids[2]]}})
            unrelated = await original.users.find_one({'id': ids[2]})
            writes = 0
            class Users:
                def __getattr__(self, name):
                    return getattr(original.users, name)
                async def update_one(self, query, update, *args, **kwargs):
                    nonlocal writes
                    if 'friend_ids' in update.get('$addToSet', {}):
                        writes += 1
                        if writes == fail_write:
                            if after_commit:
                                await original.users.update_one(query, update, *args, **kwargs)
                            raise AutoReconnect('synthetic interrupted friendship write')
                    return await original.users.update_one(query, update, *args, **kwargs)
            class Database:
                users = Users()
                def __getattr__(self, name):
                    return getattr(original, name)
            monkeypatch.setattr(server, 'db', Database())
            first = await client.post('/api/friends/add', headers=headers[0],
                json={'email': 'friend-retry-1@example.com'})
            assert first.status_code == 500
            if blocker is not None:
                blocked = await client.post('/api/safety/block/' + ids[1 - blocker], headers=headers[blocker])
                assert blocked.status_code == 200
            for _ in range(2):
                retry = await client.post('/api/friends/add', headers=headers[0],
                    json={'email': 'friend-retry-1@example.com'})
                assert retry.status_code == (200 if blocker is None else 404)
                if blocker is not None:
                    assert retry.json() == {'detail': 'No player with that email'}
            for i in (0, 1):
                user = await original.users.find_one({'id': ids[i]})
                assert user['friend_ids'].count(ids[2]) == 1
                assert user['friend_ids'].count(ids[1 - i]) == (1 if blocker is None else 0)
                assert user.get('blocked_user_ids', []) == ([ids[1 - i]] if i == blocker else [])
            assert await original.users.find_one({'id': ids[2]}) == unrelated
    asyncio.run(run())


@pytest.mark.parametrize('failure', [None, 'before', 'after'])
@pytest.mark.parametrize('deleted_role', [None, 'reporter_user_id', 'reported_user_id'])
def test_staged_block_audit_materialization_recovers_without_duplicates(server, monkeypatch, failure, deleted_role):
    from block_audit_recovery import retain_block_audit_once
    from pymongo.errors import AutoReconnect
    async def run():
        original = server.db
        for uid in ['actor', 'target']:
            await original.users.insert_one({'id': uid})
        report = {'id': str(uuid.uuid4()), 'reporter_user_id': 'actor',
            'reported_user_id': 'target', 'context': 'block', 'status': 'open',
            'reason': 'Synthetic block', 'created_at': '2026-12-12T00:00:00+00:00'}
        calls = 0
        class Reports:
            def __getattr__(self, name): return getattr(original.safety_reports, name)
            async def update_one(self, query, update, *args, **kwargs):
                nonlocal calls
                if '$setOnInsert' in update:
                    calls += 1
                    if calls == 1 and failure:
                        if failure == 'after':
                            await original.safety_reports.update_one(query, update, *args, **kwargs)
                        raise AutoReconnect('synthetic audit acknowledgment failure')
                return await original.safety_reports.update_one(query, update, *args, **kwargs)
        class Database:
            safety_reports = Reports()
            def __getattr__(self, name): return getattr(original, name)
        db = Database()
        if failure:
            with pytest.raises(AutoReconnect):
                await retain_block_audit_once(db, report, server._deleted_account_ref)
        if deleted_role:
            await original.users.delete_one({'id': report[deleted_role]})
        results = await asyncio.gather(*[retain_block_audit_once(db, deepcopy(report), server._deleted_account_ref) for _ in range(16)])
        assert results == [report['id']] * 16
        assert await original.safety_reports.count_documents({}) == 1
        stored = await original.safety_reports.find_one({'id': report['id']})
        assert stored['created_at'] == report['created_at']
        if deleted_role:
            assert stored[deleted_role] == server._deleted_account_ref(report[deleted_role])
        await original.safety_reports.update_one({'id': report['id']}, {'$set': {'status': 'resolved', 'resolution_note': 'Keep decision'}})
        before = await original.safety_reports.find_one({'id': report['id']})
        await retain_block_audit_once(db, report, server._deleted_account_ref)
        assert await original.safety_reports.find_one({'id': report['id']}) == before
        # A different block event retains separate history.
        other = dict(report, id=str(uuid.uuid4()))
        await retain_block_audit_once(db, other, server._deleted_account_ref)
        assert await original.safety_reports.count_documents({}) == 2
        assert report['reporter_user_id'] == 'actor' and report['reported_user_id'] == 'target'
    asyncio.run(run())


@pytest.mark.parametrize('change', [
    {'id': None}, {'id': 42}, {'id': 'not-a-uuid'},
    {'reporter_user_id': None}, {'reported_user_id': []},
    {'reporter_user_id': ''}, {'status': 'resolved'},
    {'context': 'profile'}, {'created_at': 'invalid'},
    {'created_at': '2026-12-12T00:00:00'},
    {'reason': None}, {'_id': 'override'}, {'resolution_note': 'injected'},
])
def test_staged_block_audit_rejects_invalid_payload_before_write(server, change):
    from block_audit_recovery import retain_block_audit_once
    async def run():
        report = {'id': str(uuid.uuid4()), 'reporter_user_id': 'actor',
            'reported_user_id': 'target', 'context': 'block', 'status': 'open',
            'reason': 'Synthetic block', 'created_at': '2026-12-12T00:00:00+00:00'}
        report.update(change)
        with pytest.raises(ValueError):
            await retain_block_audit_once(server.db, report, server._deleted_account_ref)
        assert await server.db.safety_reports.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('field', ['reporter_user_id', 'reported_user_id'])
def test_staged_block_audit_rejects_identity_conflict_without_changes(server, field):
    from block_audit_recovery import retain_block_audit_once
    async def run():
        for uid in ['actor', 'target', 'other']:
            await server.db.users.insert_one({'id': uid})
        report = {'id': str(uuid.uuid4()), 'reporter_user_id': 'actor',
            'reported_user_id': 'target', 'context': 'block', 'status': 'open',
            'reason': 'Synthetic block', 'created_at': '2026-12-12T00:00:00+00:00'}
        await retain_block_audit_once(server.db, report, server._deleted_account_ref)
        before = await server.db.safety_reports.find({}).to_list(10)
        with pytest.raises(ValueError):
            await retain_block_audit_once(server.db, dict(report, **{field: 'other'}), server._deleted_account_ref)
        assert await server.db.safety_reports.find({}).to_list(10) == before
    asyncio.run(run())


@pytest.mark.parametrize('field', ['reporter_user_id', 'reported_user_id'])
@pytest.mark.parametrize('phase', ['before_upsert', 'after_upsert'])
def test_staged_block_audit_deletion_during_materialization(server, monkeypatch, field, phase):
    from block_audit_recovery import retain_block_audit_once
    async def run():
        original = server.db
        for uid in ['actor', 'target']:
            await original.users.insert_one({'id': uid})
        report = {'id': str(uuid.uuid4()), 'reporter_user_id': 'actor',
            'reported_user_id': 'target', 'context': 'block', 'status': 'open',
            'reason': 'Synthetic block', 'created_at': '2026-12-12T00:00:00+00:00'}
        entered, resume = asyncio.Event(), asyncio.Event()
        class Reports:
            def __getattr__(self, name): return getattr(original.safety_reports, name)
            async def update_one(self, query, update, *args, **kwargs):
                if '$setOnInsert' in update:
                    if phase == 'after_upsert':
                        result = await original.safety_reports.update_one(query, update, *args, **kwargs)
                    entered.set()
                    await asyncio.wait_for(resume.wait(), 5)
                    if phase == 'after_upsert': return result
                return await original.safety_reports.update_one(query, update, *args, **kwargs)
        class Database:
            safety_reports = Reports()
            def __getattr__(self, name): return getattr(original, name)
        task = asyncio.create_task(retain_block_audit_once(Database(), report, server._deleted_account_ref))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            uid = report[field]
            # Reproduce the deletion fence, audit sweep and account removal order.
            await original.users.update_one({'id': uid}, {'$set': {'account_deletion_pending': True}})
            flag = 'reporter_user_deleted' if field == 'reporter_user_id' else 'reported_user_deleted'
            await original.safety_reports.update_many({field: uid}, {'$set': {field: server._deleted_account_ref(uid), flag: True}})
            await original.users.delete_one({'id': uid})
        finally:
            resume.set()
        assert await asyncio.wait_for(task, 5) == report['id']
        stored = await original.safety_reports.find_one({'id': report['id']})
        assert stored[field] == server._deleted_account_ref(uid) and stored[flag] is True
        assert await original.safety_reports.count_documents({field: uid}) == 0
        await retain_block_audit_once(original, report, server._deleted_account_ref)
        assert await original.safety_reports.find_one({'id': report['id']}) == stored
    asyncio.run(run())


@pytest.mark.parametrize('phase', ['reserve', 'audit', 'apply'])
@pytest.mark.parametrize('after_write', [False, True])
def test_block_retry_recovers_uncertain_writes(server, monkeypatch, phase, after_write):
    from pymongo.errors import AutoReconnect
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, raise_app_exceptions=False), base_url='http://test') as client:
            accounts = [(await client.post('/api/auth/register', json=payload('audit-retry', f'audit-retry-{i}@example.com'))).json() for i in range(2)]
            actor, target = [a['user']['id'] for a in accounts]
            headers = {'Authorization': 'Bearer ' + accounts[0]['token']}
            original = server.db
            failed = False
            class Collection:
                def __init__(self, name): self.name = name
                def __getattr__(self, name): return getattr(original[self.name], name)
                async def update_one(self, query, update, *args, **kwargs):
                    nonlocal failed
                    hit = ((phase == 'reserve' and 'block_audit_intents' in update.get('$push', {})) or
                           (phase == 'apply' and 'blocked_user_ids' in update.get('$addToSet', {})) or
                           (phase == 'audit' and self.name == 'safety_reports' and '$setOnInsert' in update))
                    if hit and not failed:
                        failed = True
                        if after_write: await original[self.name].update_one(query, update, *args, **kwargs)
                        raise AutoReconnect('synthetic uncertain write')
                    return await original[self.name].update_one(query, update, *args, **kwargs)
            class Database:
                users = Collection('users')
                safety_reports = Collection('safety_reports')
                def __getattr__(self, name): return getattr(original, name)
            monkeypatch.setattr(server, 'db', Database())
            response = await client.post('/api/safety/block/' + target, headers=headers)
            assert response.status_code == 500 and failed
            saved = await original.safety_reports.find_one({'context': 'block'})
            if phase != 'apply' or not after_write:
                assert target not in (await original.users.find_one({'id': actor})).get('blocked_user_ids', [])
            if saved:
                await original.safety_reports.update_one({'id': saved['id']}, {'$set': {'status': 'resolved', 'resolution_note': 'keep decision'}})
            retries = await asyncio.gather(*[client.post('/api/safety/block/' + target, headers=headers) for _ in range(12)])
            assert all(r.status_code == 200 for r in retries)
            assert await original.safety_reports.count_documents({'context': 'block'}) == 1
            retained = await original.safety_reports.find_one({'context': 'block'})
            if saved:
                assert retained['id'] == saved['id'] and retained['created_at'] == saved['created_at']
                assert retained['status'] == 'resolved' and retained['resolution_note'] == 'keep decision'
            user = await original.users.find_one({'id': actor})
            assert user['blocked_user_ids'].count(target) == 1
            assert user.get('block_audit_intents', []) == []
            assert 'block_audit_intents' not in server.public_user(user)
            assert user['battle_safety_tokens'][server.safety_token_key(target)] == retained['id']
            assert (await client.delete('/api/safety/block/' + target, headers=headers)).status_code == 200
            assert (await original.users.find_one({'id': actor}))['battle_safety_tokens'] == user['battle_safety_tokens']
            assert (await client.post('/api/safety/block/' + target, headers=headers)).status_code == 200
            assert await original.safety_reports.count_documents({'context': 'block'}) == 2
    asyncio.run(run())


@pytest.mark.parametrize('reblock', [False, True])
def test_unblock_cancels_inflight_audited_attempt(server, monkeypatch, reblock):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = [(await client.post('/api/auth/register', json=payload('cancel-audit', f'cancel-audit-{i}@example.com'))).json() for i in range(2)]
            actor, target = [a['user']['id'] for a in accounts]
            headers = {'Authorization': 'Bearer ' + accounts[0]['token']}
            original = server.db
            entered, resume = asyncio.Event(), asyncio.Event()
            paused = False
            class Reports:
                def __getattr__(self, name): return getattr(original.safety_reports, name)
                async def update_one(self, query, update, *args, **kwargs):
                    nonlocal paused
                    if '$setOnInsert' in update and not paused:
                        paused = True
                        entered.set()
                        await asyncio.wait_for(resume.wait(), 5)
                    return await original.safety_reports.update_one(query, update, *args, **kwargs)
            class Database:
                safety_reports = Reports()
                def __getattr__(self, name): return getattr(original, name)
            monkeypatch.setattr(server, 'db', Database())
            task = asyncio.create_task(client.post('/api/safety/block/' + target, headers=headers))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                intent = (await original.users.find_one({'id': actor}))['block_audit_intents'][0]
                assert target not in str(intent) and actor not in str(intent)
                assert (await client.delete('/api/safety/block/' + target, headers=headers)).status_code == 200
                if reblock:
                    new = await client.post('/api/safety/block/' + target, headers=headers)
                    assert new.status_code == 200 and new.json()['report_id'] != intent['id']
            finally:
                resume.set()
            response = await asyncio.wait_for(task, 5)
            # A newer successful block may be observed, but the old attempt never
            # consumes or overwrites the new attempt's audit identity.
            assert response.status_code == (200 if reblock else 409)
            user = await original.users.find_one({'id': actor})
            assert (target in user.get('blocked_user_ids', [])) == reblock
            assert user.get('block_audit_intents', []) == []
            assert await original.safety_reports.count_documents({'context': 'block'}) == (2 if reblock else 1)
    asyncio.run(run())


@pytest.mark.parametrize('after_insert', [False, True])
def test_block_retry_retains_moderation_audit(server, monkeypatch, after_insert):
    from pymongo.errors import AutoReconnect
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, raise_app_exceptions=False), base_url='http://test') as client:
            accounts=[]
            for i in range(2):
                r=await client.post('/api/auth/register',json=payload('audit-recovery-fixture',f'audit-recovery-{i}@example.com'))
                assert r.status_code==200
                accounts.append(r.json())
            actor,target=[a['user']['id'] for a in accounts]
            headers={'Authorization':'Bearer '+accounts[0]['token']}
            original=server.db
            calls=0
            class Reports:
                def __getattr__(self,name): return getattr(original.safety_reports,name)
                async def insert_one(self,doc,*args,**kwargs):
                    nonlocal calls
                    calls+=1
                    if calls==1:
                        if after_insert: await original.safety_reports.insert_one(doc,*args,**kwargs)
                        raise AutoReconnect('synthetic audit acknowledgement failure')
                    return await original.safety_reports.insert_one(doc,*args,**kwargs)
                async def update_one(self, query, update, *args, **kwargs):
                    nonlocal calls
                    if '$setOnInsert' in update:
                        calls += 1
                        if calls == 1:
                            if after_insert: await original.safety_reports.update_one(query, update, *args, **kwargs)
                            raise AutoReconnect('synthetic audit acknowledgement failure')
                    return await original.safety_reports.update_one(query, update, *args, **kwargs)
            class Database:
                safety_reports=Reports()
                def __getattr__(self,name): return getattr(original,name)
            monkeypatch.setattr(server,'db',Database())
            first=await client.post('/api/safety/block/'+target,headers=headers)
            assert first.status_code==500
            retry=await client.post('/api/safety/block/'+target,headers=headers)
            assert retry.status_code==200
            assert target in (await original.users.find_one({'id':actor}))['blocked_user_ids']
            assert await original.safety_reports.count_documents({'reporter_user_id':actor,'reported_user_id':target,'context':'block'})==1
    asyncio.run(run())


@pytest.mark.parametrize('event_type', ['INITIAL_PURCHASE', 'NON_RENEWING_PURCHASE'])
@pytest.mark.parametrize('transaction', ['missing', None, '', '   '])
def test_iap_purchase_requires_transaction_identity(server, monkeypatch, event_type, transaction):
    async def run():
        await server.startup()
        monkeypatch.setenv('REVENUECAT_WEBHOOK_TOKEN', 'synthetic-identity-token')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('iap-identity-fixture'))).json()
            uid = account['user']['id']
            event = {'id': 'synthetic-purchase-event', 'app_user_id': uid,
                     'product_id': server.FREEZE_PACK_5_ID, 'type': event_type}
            if transaction != 'missing': event['transaction_id'] = transaction
            before = await database_snapshot(server.db)
            headers = {'Authorization': 'Bearer synthetic-identity-token'}
            response = await client.post('/api/iap/webhook', headers=headers, json={'event': event})
            assert response.status_code == 400
            assert response.json() == {'detail': 'Purchase transaction identity is required'}
            assert await database_snapshot(server.db) == before
            # Authoritative sync can recover the purchase while webhook data is
            # incomplete. A corrected webhook, even with another event ID, must
            # recognize that same transaction rather than issue another pack.
            tx = 'synthetic-store-transaction'
            monkeypatch.setattr(server, '_rc_get_subscriber', AsyncMock(return_value={
                'non_subscriptions': {server.FREEZE_PACK_5_ID: [{'id': tx}]}}))
            synced = await client.post('/api/iap/sync', headers={'Authorization': 'Bearer ' + account['token']},
                                       json={'product_id': server.FREEZE_PACK_5_ID})
            assert synced.status_code == 200 and synced.json()['credited'] == 5
            event['transaction_id'] = 'synthetic-distinct-store-id'
            for eid in ['synthetic-purchase-event', 'synthetic-alternate-event', 'synthetic-purchase-event']:
                event['id'] = eid
                replay = await client.post('/api/iap/webhook', headers=headers, json={'event': event})
                assert replay.status_code == 200 and replay.json()['credited'] == 0
            user = await server.db.users.find_one({'id': uid})
            assert user['freezes_available'] == 5 and user['processed_iap'] == [tx]
            assert await server.db.iap_events.count_documents({}) == 2
            event.update(id='synthetic-second-purchase', transaction_id='synthetic-second-transaction')
            monkeypatch.setattr(server, '_rc_get_subscriber', AsyncMock(return_value={
                'non_subscriptions': {server.FREEZE_PACK_5_ID: [{'id': tx}, {'id': 'synthetic-second-rc-id'}]}}))
            second = await client.post('/api/iap/webhook', headers=headers, json={'event': event})
            assert second.status_code == 200 and second.json()['credited'] == 1
            assert (await server.db.users.find_one({'id': uid}))['freezes_available'] == 10
    asyncio.run(run())


@pytest.mark.parametrize('order', [('sync', 'webhook'), ('webhook', 'sync'), 'concurrent'])
def test_iap_distinct_provider_and_store_identity(server, monkeypatch, order):
    async def run():
        await server.startup()
        monkeypatch.setenv('REVENUECAT_WEBHOOK_TOKEN', 'synthetic-diagnostic-token')
        monkeypatch.setattr(server, '_rc_get_subscriber', AsyncMock(return_value={
            'non_subscriptions': {server.FREEZE_PACK_5_ID: [{
                'id': 'synthetic-revenuecat-purchase', 'store': 'app_store',
                'is_sandbox': True, 'purchase_date': '2026-12-12T00:00:00Z'}]}}))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('synthetic-diagnostic-password'))).json()
            uid = account['user']['id']
            async def deliver(action):
                if action == 'sync':
                    result = await client.post('/api/iap/sync', json={'product_id': server.FREEZE_PACK_5_ID},
                        headers={'Authorization': 'Bearer ' + account['token']})
                else:
                    result = await client.post('/api/iap/webhook', json={'event': {
                        'id': 'synthetic-delivery-event', 'app_user_id': uid,
                        'product_id': server.FREEZE_PACK_5_ID, 'type': 'NON_RENEWING_PURCHASE',
                        'transaction_id': 'synthetic-store-purchase', 'environment': 'SANDBOX', 'store': 'APP_STORE'}},
                        headers={'Authorization': 'Bearer synthetic-diagnostic-token'})
                assert result.status_code == 200
            if order == 'concurrent':
                await asyncio.gather(*(deliver(action) for action in ['sync', 'webhook'] * 8))
            else:
                for action in order:
                    await deliver(action)
            user = await server.db.users.find_one({'id': uid})
            assert user['freezes_available'] == 5
            assert user['processed_iap'] == ['synthetic-revenuecat-purchase']
            assert await server.db.iap_events.count_documents({}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('provider_state', [None, {}, {'non_subscriptions': []},
    {'non_subscriptions': {'rmc.freeze.pack5': [{'id': 'valid-first'}, {'id': None}]}}])
def test_iap_webhook_provider_failure_is_retryable_without_writes(server, monkeypatch, provider_state):
    async def run():
        await server.startup()
        monkeypatch.setenv('REVENUECAT_WEBHOOK_TOKEN', 'synthetic-provider-token')
        provider = AsyncMock(return_value=provider_state)
        monkeypatch.setattr(server, '_rc_get_subscriber', provider)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('synthetic-provider-password'))).json()
            uid = account['user']['id']
            event = {'id': 'provider-delivery', 'app_user_id': uid, 'type': 'NON_RENEWING_PURCHASE',
                     'product_id': server.FREEZE_PACK_5_ID, 'transaction_id': 'provider-store-id'}
            headers = {'Authorization': 'Bearer synthetic-provider-token'}
            before = await database_snapshot(server.db)
            response = await client.post('/api/iap/webhook', json={'event': event}, headers=headers)
            assert response.status_code == 503
            assert await database_snapshot(server.db) == before
            provider.return_value = {'non_subscriptions': {server.FREEZE_PACK_5_ID: [{'id': 'provider-rc-id'}]}}
            retry = await client.post('/api/iap/webhook', json={'event': event}, headers=headers)
            assert retry.status_code == 200 and retry.json()['credited'] == 1
            replay = await client.post('/api/iap/webhook', json={'event': event}, headers=headers)
            assert replay.status_code == 200 and replay.json()['credited'] == 0
            user = await server.db.users.find_one({'id': uid})
            assert user['freezes_available'] == 5 and user['processed_iap'] == ['provider-rc-id']
    asyncio.run(run())


@pytest.mark.parametrize('state', ['pending', 'deleted'])
def test_iap_webhook_provider_wait_preserves_deletion_boundary(server, monkeypatch, state):
    async def run():
        await server.startup()
        monkeypatch.setenv('REVENUECAT_WEBHOOK_TOKEN', 'synthetic-provider-token')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('synthetic-provider-password'))).json()
            uid = account['user']['id']
            async def provider(user_id):
                assert user_id == uid
                if state == 'pending':
                    await server.db.users.update_one({'id': uid}, {'$set': {'account_deletion_pending': True}})
                else:
                    response = await client.request('DELETE', '/api/auth/account', json={'password': 'synthetic-provider-password'},
                        headers={'Authorization': 'Bearer ' + account['token']})
                    assert response.status_code == 200
                return {'non_subscriptions': {server.FREEZE_PACK_5_ID: [{'id': 'provider-rc-id'}]}}
            monkeypatch.setattr(server, '_rc_get_subscriber', provider)
            response = await client.post('/api/iap/webhook', json={'event': {
                'id': 'provider-deletion-event', 'app_user_id': uid, 'type': 'NON_RENEWING_PURCHASE',
                'product_id': server.FREEZE_PACK_5_ID, 'transaction_id': 'provider-store-id'}},
                headers={'Authorization': 'Bearer synthetic-provider-token'})
            assert response.status_code == 200 and response.json()['credited'] == 0
            user = await server.db.users.find_one({'id': uid})
            assert user is None if state == 'deleted' else user.get('freezes_available', 0) == 0
            event = await server.db.iap_events.find_one({'event_id': 'provider-deletion-event'})
            assert event['account_deleted'] and event['app_user_id'] == server._deleted_account_ref(uid)
    asyncio.run(run())


@pytest.mark.parametrize('days_since_claim,balance,expected_streak,expected_gain,used', [
    (1, 5, 7, 245, False),
    (2, 5, 7, 245, True),
    (2, 0, 1, 145, False),
    (3, 5, 1, 145, False),
])
def test_score_reward_contract_at_streak_boundary(server, monkeypatch,
        days_since_claim, balance, expected_streak, expected_gain, used):
    """Current HTTP reward contract, not idempotent replay acceptance."""
    from datetime import datetime, timezone, timedelta
    fixed = datetime(2026, 12, 13, 12, tzinfo=timezone.utc)
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            registered = await client.post('/api/auth/register', json=payload('reward-contract-fixture'))
            assert registered.status_code == 200
            account = registered.json()
            uid = account['user']['id']
            monkeypatch.setattr(server, 'datetime', FixedDateTime)
            monkeypatch.setattr(server, 'today_str', lambda: '2026-12-13')
            monkeypatch.setattr(server, 'get_todays_challenge', lambda: {
                'type': 'win', 'game_id': 'chess', 'goal': 1})
            memory = {'plays': 2, 'wins': 0, 'best_score': 12}
            await server.db.users.update_one({'id': uid}, {'$set': {
                'stats': {'chess': {'plays': 9, 'wins': 4, 'best_score': 10}, 'memory': memory},
                'total_plays': 11, 'total_wins': 4, 'xp': 1000,
                'daily': {'date': '2026-12-12', 'progress': 99, 'claimed': True},
                'streak': 6, 'streak_last_date': (fixed - timedelta(days=days_since_claim)).date().isoformat(),
                'freezes_available': balance, 'freezes_last_refill': '2026-12-13',
                'processed_iap': ['synthetic-preserved-purchase'],
                'badges': ['first_win', 'plays_10', 'streak_3', 'chess_win']}})
            headers = {'Authorization': 'Bearer ' + account['token']}
            response = await client.post('/api/games/submit', headers=headers,
                json={'game_id': 'chess', 'won': True, 'score': 9})
            assert response.status_code == 200
            result = response.json()
            assert result['xp_gained'] == expected_gain
            assert result['challenge_completed'] is True and result['freeze_used'] is used
            unlocked = {'wins_5'} | ({'streak_7'} if expected_streak == 7 else set())
            assert {b['id'] for b in result['newly_unlocked_badges']} == unlocked
            stored = await server.db.users.find_one({'id': uid})
            assert stored['xp'] == 1000 + expected_gain
            assert stored['stats']['chess'] == {'plays': 10, 'wins': 5, 'best_score': 10}
            assert stored['stats']['memory'] == memory
            assert (stored['total_plays'], stored['total_wins']) == (12, 5)
            assert stored['streak'] == expected_streak and stored['streak_last_date'] == '2026-12-13'
            assert stored['daily'] == {'date': '2026-12-13', 'progress': 1, 'claimed': True}
            assert stored['freezes_available'] == balance - int(used)
            assert stored['processed_iap'] == ['synthetic-preserved-purchase']
            for field in ('xp', 'stats', 'streak', 'freezes_available', 'badges'):
                assert result['user'][field] == stored[field]
            events = await server.db.game_events.find({'user_id': uid}).to_list(10)
            assert len(events) == 1
            assert {k: events[0][k] for k in ('game_id', 'won', 'score', 'created_at')} == {
                'game_id': 'chess', 'won': True, 'score': 9, 'created_at': fixed.isoformat()}
            # A distinct second round earns base XP at the resulting multiplier,
            # improves the best score, and must not claim the daily bonus again.
            second = await client.post('/api/games/submit', headers=headers,
                json={'game_id': 'chess', 'won': True, 'score': 11})
            assert second.status_code == 200
            again = second.json()
            second_gain = 60 if expected_streak == 7 else 30
            assert again['xp_gained'] == second_gain
            assert again['challenge_completed'] is False and again['freeze_used'] is False
            assert again['newly_unlocked_badges'] == []
            assert again['user']['xp'] == stored['xp'] + second_gain
            assert again['user']['stats']['chess'] == {'plays': 11, 'wins': 6, 'best_score': 11}
            assert (await server.db.users.find_one({'id': uid}))['daily'] == stored['daily']
            assert again['user']['freezes_available'] == stored['freezes_available']
            assert await server.db.game_events.count_documents({'user_id': uid}) == 2
    asyncio.run(run())


def install_badge_write_hook(server, monkeypatch, hook):
    """Pause the real score route at either supported atomic badge operation."""
    original = server.db
    users = original.users
    class Users:
        async def update_one(self, query, update, *args, **kwargs):
            return await hook(users.update_one, query, update, *args, **kwargs)
        async def find_one_and_update(self, query, update, *args, **kwargs):
            return await hook(users.find_one_and_update, query, update, *args, **kwargs)
        def __getattr__(self, name):
            return getattr(users, name)
    class Database:
        def __getattr__(self, name):
            return Users() if name == 'users' else getattr(original, name)
    monkeypatch.setattr(server, 'db', Database())


def is_badge_write(update):
    return any('badges' in update.get(op, {}) for op in ('$set', '$addToSet'))


@pytest.mark.parametrize('initial_badges', [['streak_7', 'battle_win'], None, 'missing'])
def test_score_badges_preserve_historical_achievements(server, monkeypatch, initial_badges):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 100})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('badge-history-fixture'))).json()
            uid = account['user']['id']
            await server.db.users.update_one({'id': uid}, {'$set': {'streak': 0}})
            if initial_badges == 'missing':
                await server.db.users.update_one({'id': uid}, {'$unset': {'badges': ''}})
            else:
                await server.db.users.update_one({'id': uid}, {'$set': {'badges': initial_badges}})
            response = await client.post('/api/games/submit',
                headers={'Authorization': 'Bearer ' + account['token']},
                json={'game_id': 'chess', 'won': True, 'score': 1})
            assert response.status_code == 200
            stored = await server.db.users.find_one({'id': uid})
            expected = {'first_win', 'chess_win'} | (set(initial_badges) if isinstance(initial_badges, list) else set())
            assert set(stored['badges']) == expected
            assert set(response.json()['user']['badges']) == expected
            assert {b['id'] for b in response.json()['newly_unlocked_badges']} == {'first_win', 'chess_win'}
    asyncio.run(run())


@pytest.mark.parametrize('second_game', ['chess', 'scrabble'])
def test_score_badge_write_racing_score_preserves_union_and_unique_unlock(server, monkeypatch, second_game):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 100})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            account = (await client.post('/api/auth/register', json=payload('badge-concurrency-fixture'))).json()
            uid = account['user']['id']
            headers = {'Authorization': 'Bearer ' + account['token']}
            injected = False
            other = None
            async def interleave(operation, query, update, *args, **kwargs):
                nonlocal injected, other
                if is_badge_write(update) and not injected:
                    injected = True
                    other = await client.post('/api/games/submit', headers=headers,
                        json={'game_id': second_game, 'won': True, 'score': 2})
                return await operation(query, update, *args, **kwargs)
            install_badge_write_hook(server, monkeypatch, interleave)
            first = await client.post('/api/games/submit', headers=headers,
                json={'game_id': 'chess', 'won': True, 'score': 1})
            assert injected and first.status_code == other.status_code == 200
            expected = {'first_win', 'chess_win'} | ({'scrabble_win'} if second_game == 'scrabble' else set())
            stored = await server.db.users.find_one({'id': uid})
            assert set(stored['badges']) == expected
            assert len(stored['badges']) == len(expected)
            assert set(first.json()['user']['badges']) == expected
            unlocked = [b['id'] for response in (first, other) for b in response.json()['newly_unlocked_badges']]
            assert set(unlocked) == expected and len(unlocked) == len(expected)
            assert stored['total_plays'] == stored['total_wins'] == 2
            assert stored['xp'] == sum(r.json()['xp_gained'] for r in (first, other))
            assert await server.db.game_events.count_documents({'user_id': uid}) == 2
    asyncio.run(run())


@pytest.mark.parametrize('state', ['pending', 'deleted'])
@pytest.mark.parametrize('timing', ['before', 'after'])
def test_score_badge_write_respects_deletion_boundary(server, monkeypatch, state, timing):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, 'get_todays_challenge', lambda: {'type': 'plays', 'goal': 100})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            password = 'badge-deletion-fixture'
            account = (await client.post('/api/auth/register', json=payload(password))).json()
            uid = account['user']['id']
            headers = {'Authorization': 'Bearer ' + account['token']}
            original_users = server.db.users
            injected = False
            async def remove():
                if state == 'pending':
                    await original_users.update_one({'id': uid}, {'$set': {'account_deletion_pending': True}})
                else:
                    response = await client.request('DELETE', '/api/auth/account',
                        headers=headers, json={'password': password})
                    assert response.status_code == 200
            async def interleave(operation, query, update, *args, **kwargs):
                nonlocal injected
                if is_badge_write(update) and not injected:
                    injected = True
                    if timing == 'before':
                        await remove()
                    result = await operation(query, update, *args, **kwargs)
                    if timing == 'after':
                        await remove()
                    return result
                return await operation(query, update, *args, **kwargs)
            install_badge_write_hook(server, monkeypatch, interleave)
            response = await client.post('/api/games/submit', headers=headers,
                json={'game_id': 'chess', 'won': True, 'score': 1})
            assert injected and response.status_code == 401
            assert 'user' not in response.json()
            stored = await original_users.find_one({'id': uid})
            if state == 'deleted':
                assert stored is None
            else:
                assert stored['account_deletion_pending'] is True
                if timing == 'before':
                    assert stored.get('badges', []) == []
            assert await server.db.game_events.count_documents({'user_id': uid}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
@pytest.mark.parametrize('deletion', ['pending', 'complete'])
def test_battle_reward_write_preserves_deletion(server, monkeypatch, role, deletion):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = {}
            for name in ('host', 'guest'):
                r = await client.post('/api/auth/register', json=payload('battle-deletion-fixture', name + '@example.com'))
                assert r.status_code == 200
                accounts[name] = r.json()
            room = playing_room()
            room.update(host_id=accounts['host']['user']['id'], guest_id=accounts['guest']['user']['id'], moves=6)
            room['board'][5][:3] = [1, 1, 1]
            room['board'][4][:3] = [2, 2, 2]
            server._battle_rooms[room['id']] = room
            uid = accounts[role]['user']['id']
            users = server.db.users
            original = users.update_one
            interrupted = False
            snapshot = None
            async def interleave(query, update, *args, **kwargs):
                nonlocal interrupted, snapshot
                if query.get('id') == uid and 'stats' in update.get('$set', {}) and not interrupted:
                    interrupted = True
                    if deletion == 'pending':
                        await original({'id': uid}, {'$set': {'account_deletion_pending': True}})
                        snapshot = deepcopy(await users.find_one({'id': uid}))
                    else:
                        deleted = await client.request('DELETE', '/api/auth/account',
                            headers={'Authorization': 'Bearer ' + accounts[role]['token']},
                            json={'password': 'battle-deletion-fixture'})
                        assert deleted.status_code == 200
                return await original(query, update, *args, **kwargs)
            install_score_update_hook(server, monkeypatch, interleave)
            response = await client.post('/api/battle/' + room['id'] + '/move',
                headers={'Authorization': 'Bearer ' + accounts['host']['token']}, json={'col': 3})
            assert interrupted and response.status_code == 200
            assert await users.find_one({'id': uid}) == snapshot
            survivor = await users.find_one({'id': accounts['guest' if role == 'host' else 'host']['user']['id']})
            assert survivor['stats']['connect4']['plays'] == 1
            assert survivor['xp'] == (5 if role == 'host' else 30)
    asyncio.run(run())


@pytest.mark.parametrize('winner', ['host', 'guest'])
@pytest.mark.parametrize('streak,win_xp,loss_xp', [(0, 30, 5), (3, 45, 7), (7, 60, 10)])
def test_battle_reward_contract_preserves_unrelated_account_state(server, winner, streak, win_xp, loss_xp):
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts, before = {}, {}
            for role in ('host', 'guest'):
                r = await client.post('/api/auth/register', json=payload('battle-contract-fixture', role + '@example.com'))
                assert r.status_code == 200
                accounts[role] = r.json()
                uid = r.json()['user']['id']
                await server.db.users.update_one({'id': uid}, {'$set': {
                    'stats': {'connect4': {'plays': 2, 'wins': 1, 'best_score': 17},
                              'chess': {'plays': 3, 'wins': 2, 'best_score': 9}},
                    'total_plays': 5, 'total_wins': 3, 'xp': 100,
                    'streak': streak, 'streak_last_date': '2026-12-12',
                    'daily': {'date': '2026-12-12', 'progress': 2, 'claimed': False},
                    'freezes_available': 4, 'freezes_last_refill': '2026-12-12',
                    'processed_iap': ['synthetic-battle-contract-purchase'],
                    'badges': ['first_win', 'chess_win', 'streak_30']}})
                before[role] = deepcopy(await server.db.users.find_one({'id': uid}))
            room = playing_room()
            room.update(host_id=accounts['host']['user']['id'], guest_id=accounts['guest']['user']['id'],
                        moves=6, turn=winner)
            marker = 1 if winner == 'host' else 2
            room['board'][5][:3] = [marker] * 3
            room['board'][4][:3] = [3 - marker] * 3
            server._battle_rooms[room['id']] = room
            headers = {'Authorization': 'Bearer ' + accounts[winner]['token']}
            response = await client.post('/api/battle/' + room['id'] + '/move', headers=headers, json={'col': 3})
            assert response.status_code == 200
            assert response.json()['status'] == 'ended' and response.json()['winner'] == winner
            for role in ('host', 'guest'):
                uid = accounts[role]['user']['id']
                current = await server.db.users.find_one({'id': uid})
                won = role == winner
                assert current['xp'] == 100 + (win_xp if won else loss_xp)
                assert current['stats']['connect4'] == {'plays': 3, 'wins': 1 + int(won), 'best_score': 17}
                assert current['stats']['chess'] == before[role]['stats']['chess']
                assert (current['total_plays'], current['total_wins']) == (6, 3 + int(won))
                expected_badges = set(before[role]['badges']) | ({'battle_win'} if won else set())
                if streak >= 3:
                    expected_badges.add('streak_3')
                if streak >= 7:
                    expected_badges.add('streak_7')
                assert set(current['badges']) == expected_badges
                for key in ('daily', 'streak', 'streak_last_date', 'freezes_available', 'freezes_last_refill', 'processed_iap'):
                    assert current[key] == before[role][key]
                before[role] = current
            # A repeated final move must not pay either participant again.
            repeated = await client.post('/api/battle/' + room['id'] + '/move', headers=headers, json={'col': 3})
            assert repeated.status_code == 400
            for role in ('host', 'guest'):
                assert await server.db.users.find_one({'id': accounts[role]['user']['id']}) == before[role]
            # Existing battle route does not emit solo-score leaderboard events.
            assert await server.db.game_events.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('streak,winning_xp,losing_xp', [
    (0, 30, 5), (2, 30, 5), (3, 45, 7), (6, 45, 7),
    (7, 60, 10), (29, 60, 10), (30, 90, 15), (99, 90, 15), (100, 150, 25),
])
@pytest.mark.parametrize('won', [False, True])
def test_battle_calculation_is_pure_and_preserves_reward_thresholds(server, streak, winning_xp, losing_xp, won):
    account = {'id': 'synthetic-calculation-account', 'xp': 101, 'streak': streak,
        'stats': {'connect4': {'plays': 4, 'wins': 1, 'best_score': 9},
                  'chess': {'plays': 5, 'wins': 3, 'best_score': 12}},
        'badges': ['first_win', 'chess_win', 'streak_100'],
        'daily': {'claimed': True}, 'freezes_available': 8,
        'processed_iap': ['synthetic-calculation-claim']}
    before = deepcopy(account)
    fields = server.calculate_battle_reward(account, won)
    assert account == before
    assert set(fields) == {'stats', 'total_wins', 'total_plays', 'xp', 'badges'}
    assert fields['xp'] == 101 + (winning_xp if won else losing_xp)
    assert fields['stats']['connect4'] == {'plays': 5, 'wins': 1 + int(won), 'best_score': 9}
    assert fields['stats']['chess'] == before['stats']['chess']
    assert (fields['total_plays'], fields['total_wins']) == (10, 4 + int(won))
    expected = set(before['badges']) | {'plays_10'}
    if won:
        expected |= {'wins_5', 'battle_win'}
    for threshold, badge in [(3, 'streak_3'), (7, 'streak_7'), (30, 'streak_30'), (100, 'streak_100')]:
        if streak >= threshold:
            expected.add(badge)
    assert set(fields['badges']) == expected
    # A future persistence adapter may alter its output without corrupting the
    # original snapshot used in a compare-and-set predicate.
    fields['stats']['connect4']['plays'] = 999
    fields['stats']['chess']['best_score'] = 999
    fields['badges'].append('synthetic-output-only')
    assert account == before


@pytest.mark.parametrize('legacy', [{}, {'stats': None, 'badges': None}, {'stats': {}, 'badges': []}])
def test_battle_calculation_handles_legacy_empty_progress(server, legacy):
    before = deepcopy(legacy)
    fields = server.calculate_battle_reward(legacy, False)
    assert legacy == before
    assert (fields['total_plays'], fields['total_wins'], fields['xp']) == (1, 0, 5)
    assert fields['stats']['connect4'] == {'plays': 1, 'wins': 0, 'best_score': None}
    assert fields['badges'] == []


# Staged writer acceptance: no battle route imports this component yet.
def test_staged_battle_reward_receipt_replay_and_identity_conflict(server):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users = server.db.users
        uid, completion = 'staged-reward-user', str(uuid.uuid4())
        original = {'id': uid, 'xp': 100, 'streak': 3,
            'stats': {'chess': {'plays': 1, 'wins': 1, 'best_score': 9}},
            'badges': ['historical-badge'], 'daily': {'claimed': True},
            'freezes_available': 4, 'processed_iap': ['synthetic-claim']}
        await users.insert_one(deepcopy(original))
        first = await commit_battle_reward(users, uid, completion, True, server.calculate_battle_reward, receipt_limit=1)
        assert first == {'status': 'awarded', 'receipt': {
            'version': 1, 'completion_id': completion, 'won': True, 'xp_gained': 45}}
        stored = await users.find_one({'id': uid})
        assert stored['xp'] == 145 and stored['total_plays'] == 2 and stored['total_wins'] == 2
        assert stored['stats']['chess'] == original['stats']['chess']
        for key in ('daily', 'freezes_available', 'processed_iap'):
            assert stored[key] == original[key]
        # Replays work even at capacity and never recalculate from a later balance.
        await users.update_one({'id': uid}, {'$set': {'xp': 999, 'streak': 100}})
        before = await users.find_one({'id': uid})
        replay = await commit_battle_reward(users, uid, completion, True, server.calculate_battle_reward, receipt_limit=1)
        assert replay == {'status': 'replayed', 'receipt': first['receipt']}
        replay['receipt']['xp_gained'] = 0
        conflict = await commit_battle_reward(users, uid, completion, False, server.calculate_battle_reward, receipt_limit=1)
        full = await commit_battle_reward(users, uid, str(uuid.uuid4()), False, server.calculate_battle_reward, receipt_limit=1)
        assert conflict == {'status': 'identity_conflict'} and full == {'status': 'capacity'}
        assert await users.find_one({'id': uid}) == before
    asyncio.run(run())


@pytest.mark.parametrize('state', ['missing', 'pending', 'null_receipts', 'bad_receipt'])
def test_staged_battle_reward_fails_closed_without_mutation(server, state):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, uid, completion = server.db.users, 'inactive-reward-user', str(uuid.uuid4())
        if state != 'missing':
            account = {'id': uid, 'xp': 0}
            if state == 'pending':
                account['account_deletion_pending'] = True
            else:
                account['battle_reward_receipts'] = None if state == 'null_receipts' else {completion: {'won': True}}
            await users.insert_one(account)
        before = await users.find_one({'id': uid})
        result = await commit_battle_reward(users, uid, completion, True, server.calculate_battle_reward, receipt_limit=4)
        assert result == {'status': 'inactive' if state in ('missing', 'pending') else 'corrupt_receipts'}
        assert await users.find_one({'id': uid}) == before
    asyncio.run(run())


@pytest.mark.parametrize('state', ['pending', 'deleted'])
def test_staged_battle_reward_deletion_at_write(server, monkeypatch, state):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, uid = server.db.users, 'deleting-reward-user'
        await users.insert_one({'id': uid, 'xp': 0})
        injected = False
        async def interleave(query, update, *args, **kwargs):
            nonlocal injected
            assert not injected
            injected = True
            if state == 'pending':
                await users.update_one({'id': uid}, {'$set': {'account_deletion_pending': True}})
            else:
                await users.delete_one({'id': uid})
            return await users.update_one(query, update, *args, **kwargs)
        install_score_update_hook(server, monkeypatch, interleave)
        result = await commit_battle_reward(server.db.users, uid, str(uuid.uuid4()), True, server.calculate_battle_reward, receipt_limit=4)
        assert injected and result == {'status': 'inactive'}
        current = await users.find_one({'id': uid})
        if state == 'pending':
            assert current['xp'] == 0 and 'battle_reward_receipts' not in current
        else:
            assert current is None
    asyncio.run(run())


@pytest.mark.parametrize('same_completion', [False, True])
def test_staged_battle_reward_two_writers_are_atomic(server, monkeypatch, same_completion):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, uid = server.db.users, 'two-writers-user'
        await users.insert_one({'id': uid, 'xp': 0})
        first_id = str(uuid.uuid4())
        second_id = first_id if same_completion else str(uuid.uuid4())
        arrivals, release = 0, asyncio.Event()
        async def interleave(query, update, *args, **kwargs):
            nonlocal arrivals
            arrivals += 1
            if arrivals <= 2:
                if arrivals == 2:
                    release.set()
                await asyncio.wait_for(release.wait(), timeout=2)
            return await users.update_one(query, update, *args, **kwargs)
        install_score_update_hook(server, monkeypatch, interleave)
        results = await asyncio.gather(*[
            commit_battle_reward(server.db.users, uid, cid, True, server.calculate_battle_reward, receipt_limit=4)
            for cid in (first_id, second_id)])
        assert sorted(r['status'] for r in results) == (['awarded', 'replayed'] if same_completion else ['awarded', 'awarded'])
        stored = await users.find_one({'id': uid})
        count = 1 if same_completion else 2
        assert stored['xp'] == 30 * count
        assert stored['stats']['connect4']['plays'] == count
        assert stored['total_wins'] == count and len(stored['battle_reward_receipts']) == count
    asyncio.run(run())


def test_staged_battle_reward_unknown_ack_recovers_original_receipt(server, monkeypatch):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, uid, completion = server.db.users, 'unknown-ack-user', str(uuid.uuid4())
        await users.insert_one({'id': uid, 'xp': 0})
        calls = 0
        async def interleave(query, update, *args, **kwargs):
            nonlocal calls
            calls += 1
            result = await users.update_one(query, update, *args, **kwargs)
            assert result.matched_count == 1
            raise RuntimeError('synthetic acknowledgment lost after commit')
        install_score_update_hook(server, monkeypatch, interleave)
        with pytest.raises(RuntimeError, match='acknowledgment lost'):
            await commit_battle_reward(server.db.users, uid, completion, False, server.calculate_battle_reward, receipt_limit=4)
        assert calls == 1  # no hidden retry after an unknown result
        before = await users.find_one({'id': uid})
        replay = await commit_battle_reward(server.db.users, uid, completion, False, server.calculate_battle_reward, receipt_limit=4)
        assert replay['status'] == 'replayed' and replay['receipt']['xp_gained'] == 5
        assert calls == 1 and before['xp'] == 5
        assert await users.find_one({'id': uid}) == before
    asyncio.run(run())


@pytest.mark.parametrize('order', ['score_first', 'battle_first'])
def test_staged_battle_reward_preserves_real_http_score_in_both_orders(server, monkeypatch, order):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            registration = await client.post('/api/auth/register', json=payload('staged-concurrent-fixture'))
            assert registration.status_code == 200
            account = registration.json()
            uid, users = account['user']['id'], server.db.users
            # Isolate reward math from whichever daily challenge rotates today.
            await users.update_one({'id': uid}, {'$set': {'daily': {'date': server.today_str(), 'claimed': True}, 'streak': 0}})
            completion, injected = str(uuid.uuid4()), False
            async def score():
                response = await client.post('/api/games/submit', headers={'Authorization': 'Bearer ' + account['token']},
                    json={'game_id': 'chess', 'won': True, 'score': 7})
                assert response.status_code == 200
            async def battle(collection):
                return await commit_battle_reward(collection, uid, completion, True, server.calculate_battle_reward, receipt_limit=4)
            async def interleave(query, update, *args, **kwargs):
                nonlocal injected
                is_battle = 'battle_reward_receipts' in update.get('$set', {})
                is_score = 'stats' in update.get('$set', {}) and not is_battle
                if not injected and ((order == 'score_first' and is_battle) or (order == 'battle_first' and is_score)):
                    injected = True
                    if order == 'score_first':
                        await score()
                    else:
                        assert (await battle(users))['status'] == 'awarded'
                return await users.update_one(query, update, *args, **kwargs)
            install_score_update_hook(server, monkeypatch, interleave)
            if order == 'score_first':
                assert (await battle(server.db.users))['status'] == 'awarded'
            else:
                await score()
            stored = await users.find_one({'id': uid})
            assert injected
            assert stored['stats']['chess']['wins'] == 1 and stored['stats']['connect4']['wins'] == 1
            assert stored['total_wins'] == 2 and stored['total_plays'] == 2 and stored['xp'] == 60
            assert {'battle_win', 'chess_win', 'first_win'} <= set(stored['badges'])
            assert len(stored['battle_reward_receipts']) == 1
    asyncio.run(run())


def test_staged_battle_reward_bounds_confirmed_conflicts(server, monkeypatch):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, uid = server.db.users, 'contended-user'
        await users.insert_one({'id': uid, 'xp': 0})
        calls = 0
        async def interleave(query, update, *args, **kwargs):
            nonlocal calls
            calls += 1
            await users.update_one({'id': uid}, {'$inc': {'xp': 1}})
            return await users.update_one(query, update, *args, **kwargs)
        install_score_update_hook(server, monkeypatch, interleave)
        result = await commit_battle_reward(server.db.users, uid, str(uuid.uuid4()), True, server.calculate_battle_reward, receipt_limit=4)
        assert result == {'status': 'contended'} and calls == 3
        stored = await users.find_one({'id': uid})
        assert stored['xp'] == 3 and 'battle_reward_receipts' not in stored and 'stats' not in stored
    asyncio.run(run())


@pytest.mark.parametrize('changes', [
    {'completion_id': 'unsafe.key'}, {'completion_id': str(uuid.uuid1())},
    {'won': 1}, {'receipt_limit': True}, {'receipt_limit': 0}, {'user_id': ' invalid '},
])
def test_staged_battle_reward_rejects_invalid_identity_before_io(server, changes):
    from battle_reward_persistence import commit_battle_reward
    args = {'user_id': 'valid-user', 'completion_id': str(uuid.uuid4()), 'won': True, 'receipt_limit': 4}
    args.update(changes)
    # No collection is provided: invalid input must be rejected before I/O.
    with pytest.raises(ValueError):
        asyncio.run(commit_battle_reward(None, calculate=server.calculate_battle_reward, **args))


@pytest.mark.parametrize('limit', [1, 2])
def test_staged_battle_reward_capacity_is_guarded_under_race(server, monkeypatch, limit):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, uid = server.db.users, 'capacity-race-user'
        await users.insert_one({'id': uid, 'xp': 0})
        outer_id, inner_id, injected = str(uuid.uuid4()), str(uuid.uuid4()), False
        async def interleave(query, update, *args, **kwargs):
            nonlocal injected
            if not injected:
                injected = True
                inner = await commit_battle_reward(users, uid, inner_id, False, server.calculate_battle_reward, receipt_limit=limit)
                assert inner['status'] == 'awarded'
            return await users.update_one(query, update, *args, **kwargs)
        install_score_update_hook(server, monkeypatch, interleave)
        outer = await commit_battle_reward(server.db.users, uid, outer_id, True, server.calculate_battle_reward, receipt_limit=limit)
        assert injected and outer['status'] == ('capacity' if limit == 1 else 'awarded')
        stored = await users.find_one({'id': uid})
        assert stored['xp'] == (5 if limit == 1 else 35)
        assert len(stored['battle_reward_receipts']) == limit
        assert (outer_id in stored['battle_reward_receipts']) == (limit == 2)
    asyncio.run(run())


def test_staged_battle_reward_partial_participant_retry_preserves_first_award(server):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, completion = server.db.users, str(uuid.uuid4())
        for uid in ('synthetic-host', 'synthetic-guest'):
            await users.insert_one({'id': uid, 'xp': 0})
        async def pay(collection, uid, won):
            return await commit_battle_reward(collection, uid, completion, won, server.calculate_battle_reward, receipt_limit=4)
        assert (await pay(users, 'synthetic-host', True))['status'] == 'awarded'
        host_before = await users.find_one({'id': 'synthetic-host'})
        class InterruptedGuest:
            async def find_one(self, query):
                return await users.find_one(query)
            async def update_one(self, *args, **kwargs):
                raise RuntimeError('synthetic interruption before guest commit')
        with pytest.raises(RuntimeError, match='before guest commit'):
            await pay(InterruptedGuest(), 'synthetic-guest', False)
        # Caller still has the SAME authorized identity. This demonstrates the
        # writer primitive, not restart-safe room storage or an HTTP retry path.
        assert (await pay(users, 'synthetic-host', True))['status'] == 'replayed'
        assert (await pay(users, 'synthetic-guest', False))['status'] == 'awarded'
        assert await users.find_one({'id': 'synthetic-host'}) == host_before
        guest = await users.find_one({'id': 'synthetic-guest'})
        assert guest['xp'] == 5 and guest['stats']['connect4']['plays'] == 1
        assert host_before['xp'] == 30
    asyncio.run(run())


@pytest.mark.parametrize('field,new_value', [('badges', ['concurrent-badge']), ('streak', 7)])
def test_staged_battle_reward_recomputes_changed_badges_and_streak(server, monkeypatch, field, new_value):
    from battle_reward_persistence import commit_battle_reward
    async def run():
        users, uid, injected = server.db.users, 'snapshot-change-user', False
        await users.insert_one({'id': uid, 'xp': 0, 'badges': None, 'streak': 0})
        async def interleave(query, update, *args, **kwargs):
            nonlocal injected
            if not injected:
                injected = True
                await users.update_one({'id': uid}, {'$set': {field: new_value}})
            return await users.update_one(query, update, *args, **kwargs)
        install_score_update_hook(server, monkeypatch, interleave)
        result = await commit_battle_reward(server.db.users, uid, str(uuid.uuid4()), True, server.calculate_battle_reward, receipt_limit=4)
        assert injected and result['status'] == 'awarded'
        stored = await users.find_one({'id': uid})
        assert stored['xp'] == (60 if field == 'streak' else 30)
        assert result['receipt']['xp_gained'] == stored['xp']
        if field == 'badges':
            assert 'concurrent-badge' in stored['badges']
        else:
            assert {'streak_3', 'streak_7'} <= set(stored['badges'])
    asyncio.run(run())


@pytest.mark.parametrize('winner', ['host', 'guest', None])
def test_staged_battle_completion_persists_outcome_and_recovers(server, winner):
    from battle_completion_recovery import record_completion, recover_completion
    async def run():
        completions, users = server.db.battle_completions, server.db.users
        cid = str(uuid.uuid4())
        for uid in ('host', 'guest'):
            await users.insert_one({'id': uid, 'xp': 0})
        assert (await record_completion(completions, cid, 'host', 'guest', winner, users=users)) == {'status': 'recorded', 'replayed': False}
        assert (await record_completion(completions, cid, 'host', 'guest', winner, users=users))['replayed'] is True
        assert (await record_completion(completions, cid, 'guest', 'host', winner, users=users))['status'] == 'identity_conflict'
        # Fresh collection handles, no in-memory room or caller outcome used.
        result = await recover_completion(server.db['battle_completions'], server.db['users'], cid,
            server.calculate_battle_reward, receipt_limit=4)
        assert result['status'] == 'resolved'
        before = {}
        for role in ('host', 'guest'):
            before[role] = await users.find_one({'id': role})
            assert before[role]['xp'] == (30 if winner == role else 5)
        result = await recover_completion(completions, users, cid, server.calculate_battle_reward, receipt_limit=4)
        assert all(x['status'] == 'replayed' for x in result['participants'].values())
        for role in ('host', 'guest'):
            assert await users.find_one({'id': role}) == before[role]
    asyncio.run(run())


def test_staged_battle_completion_recovers_partial_award_from_storage(server):
    from battle_completion_recovery import record_completion, recover_completion
    async def run():
        completions, users, cid = server.db.battle_completions, server.db.users, str(uuid.uuid4())
        for uid in ('host', 'guest'):
            await users.insert_one({'id': uid, 'xp': 0})
        await record_completion(completions, cid, 'host', 'guest', 'host', users=users)
        class InterruptedUsers:
            async def find_one(self, query):
                return await users.find_one(query)
            async def update_one(self, query, *args, **kwargs):
                if query['id'] == 'guest':
                    raise RuntimeError('synthetic interrupted guest')
                return await users.update_one(query, *args, **kwargs)
        with pytest.raises(RuntimeError, match='interrupted guest'):
            await recover_completion(completions, InterruptedUsers(), cid, server.calculate_battle_reward, receipt_limit=4)
        assert (await users.find_one({'id': 'host'}))['xp'] == 30
        assert (await users.find_one({'id': 'guest'}))['xp'] == 0
        recovered = await recover_completion(server.db['battle_completions'], users, cid, server.calculate_battle_reward, receipt_limit=4)
        assert recovered['status'] == 'resolved'
        assert recovered['participants']['host']['status'] == 'replayed'
        assert (await users.find_one({'id': 'host'}))['xp'] == 30
        assert (await users.find_one({'id': 'guest'}))['xp'] == 5
    asyncio.run(run())


@pytest.mark.parametrize('state', ['missing', 'corrupt', 'deleted', 'capacity'])
def test_staged_battle_completion_recovery_fails_closed(server, state):
    from battle_completion_recovery import record_completion, recover_completion
    async def run():
        completions, users, cid = server.db.battle_completions, server.db.users, str(uuid.uuid4())
        await users.insert_one({'id': 'host', 'xp': 0})
        await users.insert_one({'id': 'guest', 'xp': 0})
        if state != 'missing':
            await record_completion(completions, cid, 'host', 'guest', 'host', users=users)
        if state == 'deleted':
            await users.delete_one({'id': 'guest'})
        if state == 'corrupt':
            await completions.update_one({'_id': cid}, {'$set': {'version': 99}})
        if state == 'capacity':
            await users.update_one({'id': 'host'}, {'$set': {'battle_reward_receipts': {'occupied': {}}}})
        result = await recover_completion(completions, users, cid, server.calculate_battle_reward, receipt_limit=1)
        assert result['status'] == {'missing': 'missing', 'corrupt': 'corrupt_completion', 'deleted': 'resolved', 'capacity': 'incomplete'}[state]
        if state == 'deleted':
            assert result['participants']['guest']['status'] == 'inactive'
            assert await users.find_one({'id': 'guest'}) is None
        else:
            assert (await users.find_one({'id': 'host'}))['xp'] == 0
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
@pytest.mark.parametrize('phase', ['before_insert', 'after_insert', 'lost_ack', 'cleanup_retry'])
def test_battle_completion_record_racing_http_deletion_redacts_identity(server, role, phase):
    from battle_completion_recovery import record_completion, recover_completion
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = {}
            for player in ('host', 'guest'):
                r = await client.post('/api/auth/register', json=payload('completion-delete-fixture', player + '@example.com'))
                assert r.status_code == 200
                accounts[player] = r.json()
            uid = accounts[role]['user']['id']
            collection, users, cid = server.db.battle_completions, server.db.users, str(uuid.uuid4())
            async def delete():
                response = await client.request('DELETE', '/api/auth/account',
                    headers={'Authorization': 'Bearer ' + accounts[role]['token']},
                    json={'password': 'completion-delete-fixture'})
                assert response.status_code == 200
            cleanup_failed = False
            class RacingCollection:
                async def update_many(self, *args, **kwargs):
                    nonlocal cleanup_failed
                    if phase == 'cleanup_retry' and not cleanup_failed:
                        cleanup_failed = True
                        raise RuntimeError('synthetic late cleanup failure')
                    return await collection.update_many(*args, **kwargs)
                def __getattr__(self, name):
                    return getattr(collection, name)
                async def insert_one(self, doc):
                    if phase in ('before_insert', 'cleanup_retry'):
                        await delete()
                    result = await collection.insert_one(doc)
                    if phase not in ('before_insert', 'cleanup_retry'):
                        await delete()
                    if phase == 'lost_ack':
                        raise RuntimeError('synthetic lost completion acknowledgment')
                    return result
            args = (RacingCollection(), cid, accounts['host']['user']['id'], accounts['guest']['user']['id'], 'host')
            if phase == 'cleanup_retry':
                with pytest.raises(RuntimeError, match='late cleanup failure'):
                    await record_completion(*args, users=users)
                assert await users.find_one({'id': uid}) is None
                assert (await collection.find_one({'_id': cid}))[role + '_id'] == uid
                assert (await record_completion(*args, users=users))['status'] == 'inactive'
            elif phase == 'lost_ack':
                with pytest.raises(RuntimeError, match='lost completion acknowledgment'):
                    await record_completion(*args, users=users)
            else:
                assert (await record_completion(*args, users=users))['status'] == 'inactive'
            stored = await collection.find_one({'_id': cid})
            assert stored[role + '_id'] is None
            assert await collection.count_documents({'$or': [{'host_id': uid}, {'guest_id': uid}]}) == 0
            result = await recover_completion(collection, users, cid, server.calculate_battle_reward, receipt_limit=4)
            assert result['status'] == 'resolved' and result['participants'][role]['status'] == 'inactive'
            survivor = 'guest' if role == 'host' else 'host'
            assert (await users.find_one({'id': accounts[survivor]['user']['id']}))['xp'] == (30 if survivor == 'host' else 5)
            assert await users.find_one({'id': uid}) is None
            before = await collection.find_one({'_id': cid})
            assert (await record_completion(collection, cid, accounts['host']['user']['id'], accounts['guest']['user']['id'], 'host', users=users))['status'] == 'inactive'
            assert await collection.find_one({'_id': cid}) == before
    asyncio.run(run())


def test_battle_completion_cleanup_failure_keeps_http_deletion_retryable(server, monkeypatch):
    from battle_completion_recovery import record_completion
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            r = await client.post('/api/auth/register', json=payload('completion-cleanup-fixture'))
            assert r.status_code == 200
            account, db = r.json(), server.db
            uid = account['user']['id']
            await db.users.insert_one({'id': 'survivor', 'xp': 0})
            cid = str(uuid.uuid4())
            await record_completion(db.battle_completions, cid, uid, 'survivor', 'guest', users=db.users)
            failed = False
            class Completions:
                def __getattr__(self, name):
                    return getattr(db.battle_completions, name)
                async def update_many(self, *args, **kwargs):
                    nonlocal failed
                    if not failed:
                        failed = True
                        raise RuntimeError('synthetic completion cleanup failure')
                    return await db.battle_completions.update_many(*args, **kwargs)
            class Database:
                def __getattr__(self, name):
                    return Completions() if name == 'battle_completions' else getattr(db, name)
            monkeypatch.setattr(server, 'db', Database())
            async def delete():
                return await client.request('DELETE', '/api/auth/account',
                    headers={'Authorization': 'Bearer ' + account['token']},
                    json={'password': 'completion-cleanup-fixture'})
            with pytest.raises(RuntimeError, match='completion cleanup failure'):
                await delete()
            assert (await db.users.find_one({'id': uid}))['account_deletion_pending'] is True
            assert (await delete()).status_code == 200
            assert await db.users.find_one({'id': uid}) is None
            stored = await db.battle_completions.find_one({'_id': cid})
            assert stored['host_id'] is None and stored['guest_id'] == 'survivor'
    asyncio.run(run())


@pytest.mark.parametrize('launch_mode', ['package', 'flat'])
def test_account_deletion_in_fresh_runtime_import_modes(launch_mode):
    import os
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[2]
    # Fresh interpreter: the main HTTP fixture prepends backend/ and would mask
    # imports that fail when the browser runner launches backend.server.
    code = r'''
import asyncio, importlib, os, sys
from pathlib import Path
import dotenv, httpx, motor.motor_asyncio
from mongomock_motor import AsyncMongoMockClient
root, mode = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(root if mode == 'package' else root / 'backend'))
dotenv.load_dotenv = lambda *a, **k: False
motor.motor_asyncio.AsyncIOMotorClient = lambda *a, **k: AsyncMongoMockClient()
server = importlib.import_module('backend.server' if mode == 'package' else 'server')
async def run():
    await server.startup()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
        response = await client.post('/api/auth/register', json={
            'email': 'isolated-import@example.com', 'name': 'Import Fixture',
            'password': 'synthetic-import-password', 'accepted_terms': True})
        assert response.status_code == 200
        account = response.json()
        await server.db.battle_completions.insert_one({
            '_id': 'synthetic-import-completion', 'host_id': account['user']['id'], 'guest_id': 'survivor'})
        response = await client.request('DELETE', '/api/auth/account',
            headers={'Authorization': 'Bearer ' + account['token']},
            json={'password': 'synthetic-import-password'})
        assert response.status_code == 200
        assert await server.db.users.find_one({'id': account['user']['id']}) is None
        record = await server.db.battle_completions.find_one({'_id': 'synthetic-import-completion'})
        assert record['host_id'] is None and record['guest_id'] == 'survivor'
asyncio.run(run())
'''
    import tempfile
    with tempfile.TemporaryDirectory(prefix='rmc-import-test-') as isolated:
        result = subprocess.run([sys.executable, '-c', code, str(root), launch_mode],
            cwd=isolated, capture_output=True, text=True, timeout=30,
            env={'PATH': os.defpath, 'PYTHON_DOTENV_DISABLED': '1',
                 'MONGO_URL': 'mongodb://127.0.0.1:1', 'DB_NAME': 'synthetic_import_test',
                 'JWT_SECRET': 'synthetic-import-test-key-not-a-real-secret'})
    assert result.returncode == 0, result.stderr[-4000:]


def test_completion_cleanup_reconciles_without_original_request(server):
    from battle_completion_recovery import reconcile_completion_cleanup
    async def run():
        c, users = server.db.battle_completions, server.db.users
        await users.insert_one({'id': 'active', 'xp': 7})
        await users.insert_one({'id': 'pending', 'xp': 9, 'account_deletion_pending': True})
        ids = sorted(str(uuid.uuid4()) for _ in range(3))
        for cid, host in zip(ids, ('missing', 'pending', 'active')):
            await c.insert_one({'_id': cid, 'version': 1, 'host_id': host, 'guest_id': 'other-missing', 'winner': 'host'})
        before = list(await users.find({}).to_list(length=10))
        first = await reconcile_completion_cleanup(c, users, limit=1)
        assert first == {'checked': 1, 'invalid': 0, 'next_cursor': ids[0], 'pass_complete': False}
        # Shared inactive participants must not expand this batch's writes.
        for cid, host in zip(ids[1:], ('pending', 'active')):
            assert await c.find_one({'_id': cid}) == {
                '_id': cid, 'version': 1, 'host_id': host,
                'guest_id': 'other-missing', 'winner': 'host'}
        # Fresh handles resume from only the returned cursor, no room/request.
        second = await reconcile_completion_cleanup(server.db['battle_completions'], users, limit=2, after_id=first['next_cursor'])
        assert second == {'checked': 2, 'invalid': 0, 'next_cursor': None, 'pass_complete': True}
        for i, cid in enumerate(ids):
            doc = await c.find_one({'_id': cid})
            assert doc['host_id'] == ('active' if i == 2 else None)
            assert doc['guest_id'] is None and doc['winner'] == 'host'
        assert await users.find({}).to_list(length=10) == before
        again = await reconcile_completion_cleanup(c, users, limit=3)
        assert again['checked'] == 3 and again['pass_complete']
        assert await c.count_documents({}) == 3
    asyncio.run(run())


def test_completion_cleanup_failed_batch_retries_without_cursor_advance(server):
    from battle_completion_recovery import reconcile_completion_cleanup
    async def run():
        c, users = server.db.battle_completions, server.db.users
        cid = str(uuid.uuid4())
        await c.insert_one({'_id': cid, 'version': 1, 'host_id': 'missing', 'guest_id': 'also-missing', 'winner': None})
        class Interrupted:
            def __getattr__(self, name):
                return getattr(c, name)
            async def update_one(self, *args, **kwargs):
                await c.update_one(*args, **kwargs)
                raise RuntimeError('synthetic cleanup acknowledgment lost')
        with pytest.raises(RuntimeError, match='acknowledgment lost'):
            await reconcile_completion_cleanup(Interrupted(), users, limit=1)
        result = await reconcile_completion_cleanup(server.db['battle_completions'], users, limit=1)
        assert result['pass_complete'] and result['checked'] == 1
        doc = await c.find_one({'_id': cid})
        assert doc['host_id'] is None and doc['guest_id'] is None
    asyncio.run(run())


def test_completion_cleanup_new_pass_catches_late_insert_behind_cursor(server):
    from battle_completion_recovery import reconcile_completion_cleanup
    async def run():
        c, users = server.db.battle_completions, server.db.users
        ids = sorted(str(uuid.uuid4()) for _ in range(3))
        def doc(cid):
            return {'_id': cid, 'version': 1, 'host_id': 'deleted', 'guest_id': 'deleted-too', 'winner': None}
        await c.insert_many([doc(ids[1]), doc(ids[2])])
        result = await reconcile_completion_cleanup(c, users, limit=1)
        await c.insert_one(doc(ids[0]))
        await reconcile_completion_cleanup(c, users, limit=1, after_id=result['next_cursor'])
        assert (await c.find_one({'_id': ids[0]}))['host_id'] == 'deleted'
        await reconcile_completion_cleanup(c, users, limit=3)
        assert (await c.find_one({'_id': ids[0]}))['host_id'] is None
    asyncio.run(run())


@pytest.mark.parametrize('limit,after_id', [(0, None), (101, None), (True, None), (1, 'bad-cursor')])
def test_completion_cleanup_rejects_invalid_bounds_before_io(limit, after_id, server):
    from battle_completion_recovery import reconcile_completion_cleanup
    with pytest.raises(ValueError):
        asyncio.run(reconcile_completion_cleanup(None, None, limit=limit, after_id=after_id))


def test_completion_cleanup_empty_and_corrupt_records_are_explicit(server):
    from battle_completion_recovery import reconcile_completion_cleanup
    async def run():
        c, users = server.db.battle_completions, server.db.users
        assert await reconcile_completion_cleanup(c, users, limit=2) == {'checked': 0, 'invalid': 0, 'next_cursor': None, 'pass_complete': True}
        doc = {'_id': str(uuid.uuid4()), 'version': 99, 'host_id': 'unknown'}
        await c.insert_one(doc)
        result = await reconcile_completion_cleanup(c, users, limit=2)
        assert result['invalid'] == 1 and result['checked'] == 0
        assert await c.find_one({'_id': doc['_id']}) == doc
    asyncio.run(run())


@pytest.mark.parametrize('replacement', [None, 'active-replacement'])
def test_completion_cleanup_preserves_concurrent_participant_changes(server, replacement):
    from battle_completion_recovery import reconcile_completion_cleanup
    async def run():
        c, users = server.db.battle_completions, server.db.users
        cid = str(uuid.uuid4())
        await users.insert_one({'id': 'active-guest'})
        await users.insert_one({'id': 'active-replacement'})
        await c.insert_one({'_id': cid, 'version': 1, 'host_id': 'missing',
                            'guest_id': 'active-guest', 'winner': 'host'})
        writes = []
        class RacingCollection:
            def __getattr__(self, name):
                return getattr(c, name)
            async def update_one(self, query, update, *args, **kwargs):
                writes.append((query, update))
                await c.update_one({'_id': cid}, {'$set': {'host_id': replacement}})
                return await c.update_one(query, update, *args, **kwargs)
        result = await reconcile_completion_cleanup(RacingCollection(), users, limit=1)
        assert result['pass_complete'] and result['checked'] == 1
        assert writes == [({'_id': cid, 'host_id': 'missing'}, {'$set': {'host_id': None}})]
        assert await c.find_one({'_id': cid}) == {
            '_id': cid, 'version': 1, 'host_id': replacement,
            'guest_id': 'active-guest', 'winner': 'host'}
    asyncio.run(run())


@pytest.mark.parametrize('failure', ['cleanup_ack', 'before_checkpoint', 'checkpoint_ack'])
def test_completion_checkpoint_recovers_interrupted_batch(server, failure):
    from battle_completion_recovery import checkpoint_completion_cleanup
    async def run():
        c, users, states = server.db.battle_completions, server.db.users, server.db.cleanup_checkpoints
        ids = sorted(str(uuid.uuid4()) for _ in range(2))
        for cid in ids:
            await c.insert_one({'_id': cid, 'version': 1, 'host_id': 'gone', 'guest_id': 'gone-too', 'winner': None})
        class Interrupted:
            def __init__(self, collection, phase):
                self.collection, self.phase = collection, phase
            def __getattr__(self, name):
                return getattr(self.collection, name)
            async def update_one(self, *args, **kwargs):
                if self.phase != 'before_checkpoint':
                    await self.collection.update_one(*args, **kwargs)
                raise RuntimeError('synthetic interruption')
        with pytest.raises(RuntimeError, match='synthetic interruption'):
            await checkpoint_completion_cleanup(
                Interrupted(c, failure) if failure == 'cleanup_ack' else c, users,
                states if failure == 'cleanup_ack' else Interrupted(states, failure), limit=1)
        state = await states.find_one({})
        assert state['revision'] == (1 if failure == 'checkpoint_ack' else 0)
        assert state['cursor'] == (ids[0] if failure == 'checkpoint_ack' else None)
        # Discard caller state: new invocation resumes only from stored state.
        result = await checkpoint_completion_cleanup(server.db['battle_completions'],
            server.db['users'], server.db['cleanup_checkpoints'], limit=1)
        assert result['status'] == 'checkpointed'
        if failure != 'checkpoint_ack':
            assert not result['pass_complete']
            result = await checkpoint_completion_cleanup(c, users, states, limit=1)
        assert result['pass_complete']
        assert (await states.find_one({}))['cursor'] is None
        assert await c.count_documents({'host_id': None, 'guest_id': None}) == 2
        assert await users.count_documents({}) == 0
    asyncio.run(run())


def test_completion_checkpoint_rejects_stale_writer_after_full_pass(server):
    from battle_completion_recovery import checkpoint_completion_cleanup
    async def run():
        c, users, states = server.db.battle_completions, server.db.users, server.db.cleanup_checkpoints
        cid = str(uuid.uuid4())
        await c.insert_one({'_id': cid, 'version': 1, 'host_id': 'gone', 'guest_id': None, 'winner': None})
        competing = []
        class CompetingCheckpoint:
            def __getattr__(self, name):
                return getattr(states, name)
            async def update_one(self, *args, **kwargs):
                competing.append(await checkpoint_completion_cleanup(c, users, states, limit=1))
                return await states.update_one(*args, **kwargs)
        result = await checkpoint_completion_cleanup(c, users, CompetingCheckpoint(), limit=1)
        assert competing[0]['status'] == 'checkpointed'
        assert result['status'] == 'checkpoint_conflict'
        state = await states.find_one({})
        assert state['revision'] == 1 and state['cursor'] is None
        # Cursor resets do not permit stale revisions, and new passes see late inserts.
        late = str(uuid.uuid4())
        await c.insert_one({'_id': late, 'version': 1, 'host_id': 'gone', 'guest_id': None, 'winner': None})
        assert (await checkpoint_completion_cleanup(c, users, states, limit=2))['status'] == 'checkpointed'
        assert (await c.find_one({'_id': late}))['host_id'] is None
        assert (await states.find_one({}))['revision'] == 2
    asyncio.run(run())


def test_completion_checkpoint_corruption_does_not_advance(server):
    from battle_completion_recovery import checkpoint_completion_cleanup
    async def run():
        c, users, states = server.db.battle_completions, server.db.users, server.db.cleanup_checkpoints
        await c.insert_one({'_id': str(uuid.uuid4()), 'version': 99})
        result = await checkpoint_completion_cleanup(c, users, states, limit=1)
        assert result['status'] == 'blocked_corrupt_records' and result['invalid'] == 1
        state = await states.find_one({})
        assert state['revision'] == 0 and state['cursor'] is None
        await states.update_one({'_id': state['_id']}, {'$set': {'revision': True}})
        with pytest.raises(ValueError, match='Corrupt completion cleanup checkpoint'):
            await checkpoint_completion_cleanup(c, users, states, limit=1)
        assert await c.count_documents({}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('status,code', [('checkpointed', 0), ('checkpoint_conflict', 2), ('blocked_corrupt_records', 3)])
def test_completion_command_reports_bounded_result(server, monkeypatch, capsys, status, code):
    import completion_cleanup_command as command
    result = {'status': status, 'checked': 1, 'invalid': 0, 'pass_complete': True,
              'next_cursor': 'private-cursor'}
    monkeypatch.setattr(command, 'checkpoint_completion_cleanup', AsyncMock(return_value=result))
    class Client:
        closed = False
        def __getitem__(self, name):
            return server.db
        def close(self):
            self.closed = True
    client = Client()
    monkeypatch.setattr(command, 'AsyncIOMotorClient', lambda *a, **k: client)
    assert command.main(['--execute', '--limit', '1']) == code
    output = capsys.readouterr().out
    assert status in output and 'private-cursor' not in output
    assert 'mongodb' not in output and client.closed


@pytest.mark.parametrize('error', [RuntimeError('mongodb://secret-credential'), asyncio.TimeoutError()])
def test_completion_command_failure_is_redacted_and_closes_client(server, monkeypatch, capsys, error):
    import completion_cleanup_command as command
    class Client:
        closed = False
        def __getitem__(self, name): return server.db
        def close(self): self.closed = True
    client = Client()
    monkeypatch.setattr(command, 'AsyncIOMotorClient', lambda *a, **k: client)
    monkeypatch.setattr(command, 'checkpoint_completion_cleanup', AsyncMock(side_effect=error))
    assert command.main(['--execute', '--limit', '1']) == 1
    output = capsys.readouterr().out
    assert 'unverified_failure' in output and 'secret-credential' not in output
    assert client.closed


@pytest.mark.parametrize('arguments,database', [(['--limit', '1'], 'safe'),
    (['--execute', '--limit', '0'], 'safe'), (['--execute', '--limit', '101'], 'safe'),
    (['--execute', '--limit', '1'], 'admin'), (['--execute', '--limit', '1'], '')])
def test_completion_command_rejects_unsafe_invocation_before_io(server, monkeypatch, arguments, database):
    import completion_cleanup_command as command
    monkeypatch.setenv('DB_NAME', database)
    def forbidden(*args, **kwargs): raise AssertionError('Database accessed before validation')
    monkeypatch.setattr(command, 'AsyncIOMotorClient', forbidden)
    with pytest.raises(SystemExit) as exc:
        command.main(arguments)
    assert exc.value.code == 2


@pytest.mark.parametrize('journal', ['completion', 'admission'])
def test_completion_command_executes_one_real_helper_batch(server, monkeypatch, journal):
    import completion_cleanup_command as command
    ids = sorted(str(uuid.uuid4()) for _ in range(2))
    owner_loop = []
    class Client:
        closed = False
        def __getitem__(self, name):
            # Mock Mongo does not enforce Motor's event-loop ownership.
            assert asyncio.get_running_loop() is owner_loop[0]
            return server.db
        def close(self): self.closed = True
    client = Client()
    monkeypatch.setattr(command, 'AsyncIOMotorClient', lambda *a, **k: client)
    async def run():
        # The fixture's Motor client must remain on one loop for setup,
        # command I/O and assertions. CLI parsing/exit codes are tested above.
        owner_loop.append(asyncio.get_running_loop())
        collection = server.db['battle_' + ('completions' if journal == 'completion' else 'admissions')]
        for cid in ids:
            await collection.insert_one({'_id': cid, 'version': 1,
                'host_id': 'deleted', 'guest_id': None,
                **({'winner': None} if journal == 'completion' else {'status': 'cancelled'})})
        result = await command.run_batch('mongodb://127.0.0.1:1', 'synthetic', 1, journal)
        assert result == {'status': 'checkpointed', 'checked': 1,
                          'invalid': 0, 'pass_complete': False}
        assert client.closed
        assert (await collection.find_one({'_id': ids[0]}))['host_id'] is None
        assert (await collection.find_one({'_id': ids[1]}))['host_id'] == 'deleted'
        state = await server.db.cleanup_checkpoints.find_one({})
        assert state['cursor'] == ids[0] and state['revision'] == 1
        assert state['_id'] == 'battle-' + journal + '-privacy-v1'
    asyncio.run(run())


@pytest.mark.parametrize('rematch', [False, True])
@pytest.mark.parametrize('exhausted', [False, True])
def test_battle_identity_collision_never_overwrites_room(server, monkeypatch, rematch, exhausted):
    from unittest.mock import Mock
    occupied = {'id': 'ABCDEF', 'sentinel': 'existing game'}
    server._battle_rooms['ABCDEF'] = occupied
    old = {'id': 'OLD123', 'host_id': 'host', 'host_name': 'Host',
           'guest_id': 'guest', 'guest_name': 'Guest', 'status': 'ended', 'winner': 'host'}
    server._battle_rooms['OLD123'] = old
    collision = uuid.UUID('abcdef00-0000-4000-8000-000000000000')
    available = uuid.UUID('12345600-0000-4000-8000-000000000000')
    allocator = Mock(side_effect=[collision] * 8 if exhausted else [collision, available])
    original_uuid4 = uuid.uuid4
    # Patch the app's reference only. PyMongo also uses uuid.uuid4 for sessions,
    # including fixture cleanup after this finite allocator has been exhausted.
    from types import SimpleNamespace
    monkeypatch.setattr(server, 'uuid', SimpleNamespace(uuid4=allocator))
    assert uuid.uuid4 is original_uuid4, 'Battle mocks must not replace database-driver UUID generation'
    monkeypatch.setattr(server, 'broadcast_battle_state', AsyncMock())
    before = deepcopy(server._battle_rooms)
    async def run():
        call = server.rematch_battle('OLD123', {'id': 'host'}) if rematch else server.create_battle({'id': 'host', 'name': 'Host'})
        if exhausted:
            with pytest.raises(server.HTTPException) as exc:
                await call
            assert exc.value.status_code == 503
            assert server._battle_rooms == before
            assert allocator.call_count == 8
            server.broadcast_battle_state.assert_not_awaited()
            return
        result = await call
        assert result['id'] == '123456' and 'completion_id' not in result
        assert server._battle_rooms['ABCDEF'] is occupied
        room = server._battle_rooms['123456']
        assert room['completion_id'] == str(available)
        assert allocator.call_count == 2
        if rematch:
            retry = await server.rematch_battle('OLD123', {'id': 'guest'})
            assert retry == result and allocator.call_count == 2
            assert room['completion_id'] == str(available)
        else:
            assert 'rematch_id' not in old
    asyncio.run(run())


def test_battle_rematch_has_distinct_private_completion_identity(server, monkeypatch):
    monkeypatch.setattr(server, 'broadcast_battle_state', AsyncMock())
    async def run():
        public = await server.create_battle({'id': 'host', 'name': 'Host'})
        old = server._battle_rooms[public['id']]
        original = old['completion_id']
        assert uuid.UUID(original).version == 4 and 'completion_id' not in public
        old.update(status='ended', winner='draw')
        new = await server.rematch_battle(old['id'], {'id': 'host'})
        new_id = server._battle_rooms[new['id']]['completion_id']
        assert uuid.UUID(new_id).version == 4 and new_id != original
        assert old['completion_id'] == original and 'completion_id' not in new
    asyncio.run(run())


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
                # Interleave immediately before the battle reward write.
                if query.get('id') == uid and 'stats' in update.get('$set', {}) and not interrupted:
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



def test_battle_reward_conflicts_are_bounded(server, monkeypatch):
    async def run():
        users = server.db.users
        await users.insert_one({'id': 'contended-player', 'xp': 0})
        original = users.update_one
        calls = 0
        async def conflict(query, update, *args, **kwargs):
            nonlocal calls
            if 'stats' in update.get('$set', {}):
                calls += 1
                await original({'id': 'contended-player'}, {'$inc': {'xp': 1}})
            return await original(query, update, *args, **kwargs)
        install_score_update_hook(server, monkeypatch, conflict)
        with pytest.raises(server.HTTPException) as exc:
            await server._award_battle_result({'host_id': 'contended-player', 'winner': 'host'})
        assert exc.value.status_code == 503 and calls == 3
        stored = await users.find_one({'id': 'contended-player'})
        assert stored['xp'] == 3 and 'stats' not in stored
    asyncio.run(run())


@pytest.mark.parametrize('column', [True, False, '1', 1.0, 1.9, None, [], {}, 'invalid'])
def test_battle_http_rejects_noninteger_columns_without_mutation(server, monkeypatch, column):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            registered = await client.post('/api/auth/register', json=payload('column-validation-fixture', 'column@example.com'))
            assert registered.status_code == 200
            account = registered.json()
            uid = account['user']['id']
            room = playing_room()
            room.update(host_id=uid, guest_id='synthetic-guest')
            server._battle_rooms[room['id']] = room
            before_room = deepcopy(room)
            before_user = await server.db.users.find_one({'id': uid})
            monkeypatch.setattr(server, 'broadcast_battle_state', AsyncMock())
            response = await client.post('/api/battle/' + room['id'] + '/move',
                headers={'Authorization': 'Bearer ' + account['token']}, json={'col': column})
            assert response.status_code == 422
            assert room == before_room
            assert await server.db.users.find_one({'id': uid}) == before_user
            server.broadcast_battle_state.assert_not_awaited()
            # Rejection must leave the same player able to make a valid move.
            valid = await client.post('/api/battle/' + room['id'] + '/move',
                headers={'Authorization': 'Bearer ' + account['token']}, json={'col': 0})
            assert valid.status_code == 200 and room['moves'] == before_room['moves'] + 1
            assert room['board'][5][0] == 1 and room['turn'] == 'guest'
            server.broadcast_battle_state.assert_awaited_once()
    asyncio.run(run())


@pytest.mark.parametrize('status', ['waiting', 'playing', 'ended'])
def test_battle_http_read_requires_membership(server, status):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = {}
            for role in ('host', 'guest', 'outsider'):
                response = await client.post('/api/auth/register', json=payload('private-room-fixture', role + '@example.com'))
                assert response.status_code == 200
                accounts[role] = response.json()
            room = playing_room()
            room.update(host_id=accounts['host']['user']['id'],
                        guest_id=None if status == 'waiting' else accounts['guest']['user']['id'], status=status)
            server._battle_rooms[room['id']] = room
            before = deepcopy(room)
            for role in ('host', 'guest', 'outsider'):
                response = await client.get('/api/battle/' + room['id'].lower(),
                    headers={'Authorization': 'Bearer ' + accounts[role]['token']})
                allowed = role == 'host' or (role == 'guest' and status != 'waiting')
                assert response.status_code == (200 if allowed else 403)
                if allowed:
                    assert response.json()['id'] == room['id']
                else:
                    assert response.json() == {'detail': 'Not a player in this battle'}
                assert room == before
            if status == 'waiting':
                headers = {'Authorization': 'Bearer ' + accounts['guest']['token']}
                joined = await client.post('/api/battle/' + room['id'] + '/join', headers=headers)
                assert joined.status_code == 200
                polled = await client.get('/api/battle/' + room['id'], headers=headers)
                assert polled.status_code == 200 and polled.json()['guest_id'] == accounts['guest']['user']['id']
    asyncio.run(run())


def test_reward_reservation_preserves_capacity_through_award(server):
    from battle_reward_persistence import reserve_battle_reward, commit_battle_reward
    async def run():
        users, uid, cid = server.db.users, 'reservation-player', str(uuid.uuid4())
        await users.insert_one({'id': uid, 'xp': 0})
        assert await reserve_battle_reward(users, uid, cid, receipt_limit=1) == {'status': 'reserved', 'replayed': False}
        before = await users.find_one({'id': uid})
        assert before['xp'] == 0 and 'stats' not in before
        assert await reserve_battle_reward(users, uid, cid, receipt_limit=1) == {'status': 'reserved', 'replayed': True}
        assert (await reserve_battle_reward(users, uid, str(uuid.uuid4()), receipt_limit=1))['status'] == 'capacity'
        award = await commit_battle_reward(users, uid, cid, True, server.calculate_battle_reward, receipt_limit=1)
        assert award['status'] == 'awarded'
        after = await users.find_one({'id': uid})
        assert after['xp'] == 30 and len(after['battle_reward_receipts']) == 1
        assert (await reserve_battle_reward(users, uid, cid, receipt_limit=1))['status'] == 'awarded'
        assert (await commit_battle_reward(users, uid, cid, True, server.calculate_battle_reward, receipt_limit=1))['status'] == 'replayed'
        assert await users.find_one({'id': uid}) == after
    asyncio.run(run())


@pytest.mark.parametrize('same_id', [False, True])
def test_reward_reservation_concurrent_admission_is_bounded(server, monkeypatch, same_id):
    from battle_reward_persistence import reserve_battle_reward
    async def run():
        users, uid = server.db.users, 'reservation-race'
        await users.insert_one({'id': uid, 'xp': 7})
        first = str(uuid.uuid4())
        second = first if same_id else str(uuid.uuid4())
        arrivals, released = 0, asyncio.Event()
        async def interleave(query, update, *args, **kwargs):
            nonlocal arrivals
            arrivals += 1
            if arrivals <= 2:
                if arrivals == 2:
                    released.set()
                await asyncio.wait_for(released.wait(), 2)
            return await users.update_one(query, update, *args, **kwargs)
        install_score_update_hook(server, monkeypatch, interleave)
        results = await asyncio.gather(*[reserve_battle_reward(server.db.users, uid, cid, receipt_limit=1) for cid in (first, second)])
        assert sorted(r['status'] for r in results) == (['reserved', 'reserved'] if same_id else ['capacity', 'reserved'])
        saved = await users.find_one({'id': uid})
        assert len(saved['battle_reward_receipts']) == 1 and saved['xp'] == 7
    asyncio.run(run())


@pytest.mark.parametrize('interruption', ['unknown_ack', 'pending_deletion', 'deleted'])
def test_reward_reservation_interruption_is_safe(server, monkeypatch, interruption):
    from battle_reward_persistence import reserve_battle_reward
    async def run():
        users, uid, cid = server.db.users, 'reservation-interrupted', str(uuid.uuid4())
        await users.insert_one({'id': uid, 'xp': 7})
        calls = 0
        async def interleave(query, update, *args, **kwargs):
            nonlocal calls
            calls += 1
            if interruption == 'pending_deletion':
                await users.update_one({'id': uid}, {'$set': {'account_deletion_pending': True}})
            elif interruption == 'deleted':
                await users.delete_one({'id': uid})
            result = await users.update_one(query, update, *args, **kwargs)
            if interruption == 'unknown_ack':
                raise RuntimeError('synthetic lost reservation acknowledgment')
            return result
        install_score_update_hook(server, monkeypatch, interleave)
        if interruption == 'unknown_ack':
            with pytest.raises(RuntimeError, match='lost reservation'):
                await reserve_battle_reward(server.db.users, uid, cid, receipt_limit=1)
            assert calls == 1
            retry = await reserve_battle_reward(server.db.users, uid, cid, receipt_limit=1)
            assert retry == {'status': 'reserved', 'replayed': True} and calls == 1
            saved = await users.find_one({'id': uid})
            assert saved['xp'] == 7 and len(saved['battle_reward_receipts']) == 1
        else:
            assert (await reserve_battle_reward(server.db.users, uid, cid, receipt_limit=1))['status'] == 'inactive'
            saved = await users.find_one({'id': uid})
            assert saved is None if interruption == 'deleted' else 'battle_reward_receipts' not in saved
    asyncio.run(run())


@pytest.mark.parametrize('stored', [None, [], {'version': True, 'status': 'reserved'}, {'status': 'reserved'}])
def test_reward_reservation_rejects_corrupt_slot(server, stored):
    from battle_reward_persistence import reserve_battle_reward
    async def run():
        cid = str(uuid.uuid4())
        await server.db.users.insert_one({'id': 'corrupt-reservation', 'battle_reward_receipts': {cid: stored}, 'xp': 7})
        before = await server.db.users.find_one({'id': 'corrupt-reservation'})
        assert (await reserve_battle_reward(server.db.users, 'corrupt-reservation', cid, receipt_limit=1))['status'] == 'corrupt_receipts'
        assert await server.db.users.find_one({'id': 'corrupt-reservation'}) == before
    asyncio.run(run())


def test_battle_admission_resumes_partial_capacity_without_new_identity(server):
    from battle_admission import admit_battle
    async def run():
        users, journal, cid = server.db.users, server.db.battle_admissions, str(uuid.uuid4())
        await users.insert_many([{'id': 'admit-host', 'xp': 0}, {'id': 'admit-guest', 'xp': 0, 'battle_reward_receipts': {str(uuid.uuid4()): {}}}])
        result = await admit_battle(journal, users, cid, 'admit-host', 'admit-guest', receipt_limit=1)
        assert result == {'status': 'incomplete', 'reason': 'capacity'}
        assert (await journal.find_one({'_id': cid}))['status'] == 'admitting'
        host_before = await users.find_one({'id': 'admit-host'})
        assert len(host_before['battle_reward_receipts']) == 1 and host_before['xp'] == 0
        # Explicit capacity increase in synthetic test; no reservation pruning.
        assert await admit_battle(journal, users, cid, 'admit-host', 'admit-guest', receipt_limit=2) == {'status': 'admitted'}
        assert await admit_battle(journal, users, cid, 'admit-host', 'admit-guest', receipt_limit=2) == {'status': 'admitted'}
        assert await users.find_one({'id': 'admit-host'}) == host_before
        assert await journal.count_documents({}) == 1
        await users.insert_one({'id': 'different-guest'})
        assert await admit_battle(journal, users, cid, 'admit-host', 'different-guest', receipt_limit=2) == {'status': 'identity_conflict'}
        assert 'battle_reward_receipts' not in await users.find_one({'id': 'different-guest'})
    asyncio.run(run())


@pytest.mark.parametrize('phase', ['journal_insert', 'guest_reservation', 'admitted_write'])
def test_battle_admission_recovers_lost_acknowledgment(server, monkeypatch, phase):
    from battle_admission import admit_battle
    async def run():
        users, journal, cid = server.db.users, server.db.battle_admissions, str(uuid.uuid4())
        await users.insert_many([{'id': 'ack-host', 'xp': 0}, {'id': 'ack-guest', 'xp': 0}])
        class Journal:
            async def find_one(self, *a, **k): return await journal.find_one(*a, **k)
            async def insert_one(self, *a, **k):
                result = await journal.insert_one(*a, **k)
                if phase == 'journal_insert': raise RuntimeError('synthetic lost ack')
                return result
            async def update_one(self, *a, **k):
                result = await journal.update_one(*a, **k)
                if phase == 'admitted_write': raise RuntimeError('synthetic lost ack')
                return result
        async def interleave(query, update, *a, **k):
            result = await users.update_one(query, update, *a, **k)
            if phase == 'guest_reservation' and query.get('id') == 'ack-guest':
                raise RuntimeError('synthetic lost ack')
            return result
        install_score_update_hook(server, monkeypatch, interleave)
        with pytest.raises(RuntimeError, match='lost ack'):
            await admit_battle(Journal(), server.db.users, cid, 'ack-host', 'ack-guest', receipt_limit=1)
        assert await admit_battle(journal, users, cid, 'ack-host', 'ack-guest', receipt_limit=1) == {'status': 'admitted'}
        assert await journal.count_documents({}) == 1
        for uid in ('ack-host', 'ack-guest'):
            saved = await users.find_one({'id': uid})
            assert saved['xp'] == 0 and list(saved['battle_reward_receipts']) == [cid]
    asyncio.run(run())


@pytest.mark.parametrize('phase', ['insert', 'admitted'])
def test_battle_admission_deletion_cancels_and_redacts(server, phase):
    from battle_admission import admit_battle
    async def run():
        users, journal, cid = server.db.users, server.db.battle_admissions, str(uuid.uuid4())
        await users.insert_many([{'id': 'delete-host', 'xp': 0}, {'id': 'keep-guest', 'xp': 0}])
        class Journal:
            async def find_one(self, *a, **k): return await journal.find_one(*a, **k)
            async def insert_one(self, *a, **k):
                if phase == 'insert': await users.delete_one({'id': 'delete-host'})
                return await journal.insert_one(*a, **k)
            async def update_one(self, query, update, *a, **k):
                if phase == 'admitted' and update.get('$set', {}).get('status') == 'admitted':
                    await users.delete_one({'id': 'delete-host'})
                return await journal.update_one(query, update, *a, **k)
        result = await admit_battle(Journal(), users, cid, 'delete-host', 'keep-guest', receipt_limit=1)
        assert result['status'] != 'admitted'
        saved = await journal.find_one({'_id': cid})
        assert saved['host_id'] is None and saved['guest_id'] == 'keep-guest' and saved['status'] == 'cancelled'
        assert await users.find_one({'id': 'delete-host'}) is None
        assert (await users.find_one({'id': 'keep-guest'}))['xp'] == 0
        assert (await admit_battle(journal, users, cid, 'delete-host', 'keep-guest', receipt_limit=1))['status'] == 'inactive'
    asyncio.run(run())


def test_battle_admission_concurrent_identity_conflict(server):
    from battle_admission import admit_battle
    async def run():
        users, journal, cid = server.db.users, server.db.battle_admissions, str(uuid.uuid4())
        await users.insert_many([{'id': uid} for uid in ('shared-host', 'guest-one', 'guest-two')])
        arrivals, release = 0, asyncio.Event()
        class Journal:
            async def find_one(self, *a, **k): return await journal.find_one(*a, **k)
            async def update_one(self, *a, **k): return await journal.update_one(*a, **k)
            async def insert_one(self, *a, **k):
                nonlocal arrivals
                arrivals += 1
                if arrivals == 2: release.set()
                await asyncio.wait_for(release.wait(), 2)
                return await journal.insert_one(*a, **k)
        results = await asyncio.gather(*[admit_battle(Journal(), users, cid, 'shared-host', uid, receipt_limit=1) for uid in ('guest-one', 'guest-two')])
        assert sorted(r['status'] for r in results) == ['admitted', 'identity_conflict']
        saved = await journal.find_one({'_id': cid})
        loser = 'guest-two' if saved['guest_id'] == 'guest-one' else 'guest-one'
        assert 'battle_reward_receipts' not in await users.find_one({'id': loser})
        assert await journal.count_documents({}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
@pytest.mark.parametrize('lost_ack', [False, True])
def test_admission_http_deletion_retry_and_late_insert_cleanup(server, monkeypatch, role, lost_ack):
    from battle_admission import admit_battle, checkpoint_admission_cleanup
    async def run():
        await server.startup()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            response = await client.post('/api/auth/register', json=payload('admission-delete-fixture'))
            assert response.status_code == 200
            account, db = response.json(), server.db
            uid = account['user']['id']
            await db.users.insert_one({'id': 'survivor', 'xp': 17})
            host, guest = (uid, 'survivor') if role == 'host' else ('survivor', uid)
            cid = str(uuid.uuid4())
            assert (await admit_battle(db.battle_admissions, db.users, cid, host, guest, receipt_limit=2))['status'] == 'admitted'
            survivor_before = await db.users.find_one({'id': 'survivor'})
            failed = False
            class Admissions:
                def __getattr__(self, name): return getattr(db.battle_admissions, name)
                async def update_many(self, *args, **kwargs):
                    nonlocal failed
                    if not failed and role + '_id' in args[0]:
                        failed = True
                        if lost_ack:
                            await db.battle_admissions.update_many(*args, **kwargs)
                        raise RuntimeError('synthetic admission cleanup interruption')
                    return await db.battle_admissions.update_many(*args, **kwargs)
            class Database:
                def __getattr__(self, name):
                    return Admissions() if name == 'battle_admissions' else getattr(db, name)
            monkeypatch.setattr(server, 'db', Database())
            async def delete():
                return await client.request('DELETE', '/api/auth/account',
                    headers={'Authorization': 'Bearer ' + account['token']},
                    json={'password': 'admission-delete-fixture'})
            with pytest.raises(RuntimeError, match='admission cleanup interruption'):
                await delete()
            assert (await db.users.find_one({'id': uid}))['account_deletion_pending'] is True
            assert (await delete()).status_code == 200
            assert await db.users.find_one({'id': uid}) is None
            stored = await db.battle_admissions.find_one({'_id': cid})
            assert stored[role + '_id'] is None and stored['status'] == 'cancelled'
            survivor_role = 'guest' if role == 'host' else 'host'
            assert stored[survivor_role + '_id'] == 'survivor'
            # Simulate a process that exits immediately after a late insert,
            # bypassing admit_battle's finally. No original request is resumed.
            late = str(uuid.uuid4())
            await db.battle_admissions.insert_one({'_id': late, 'version': 1,
                'host_id': host, 'guest_id': guest, 'status': 'admitting'})
            result = await checkpoint_admission_cleanup(db.battle_admissions, db.users, db.cleanup_checkpoints, limit=2)
            assert result['status'] == 'checkpointed' and result['pass_complete']
            assert await db.battle_admissions.count_documents({role + '_id': uid}) == 0
            assert await db.battle_admissions.count_documents({'status': 'cancelled'}) == 2
            assert (await admit_battle(db.battle_admissions, db.users, cid, host, guest, receipt_limit=2))['status'] == 'inactive'
            assert await db.users.find_one({'id': 'survivor'}) == survivor_before
            assert await db.users.count_documents({}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('failure', ['cleanup_ack', 'before_checkpoint', 'checkpoint_ack'])
def test_admission_cleanup_resumes_interruption_and_late_insert(server, failure):
    from battle_admission import checkpoint_admission_cleanup
    async def run():
        c, users, states = server.db.battle_admissions, server.db.users, server.db.cleanup_checkpoints
        ids = sorted(str(uuid.uuid4()) for _ in range(3))
        survivor = {'id': 'survivor', 'xp': 11, 'battle_reward_receipts': {ids[1]: {
            'version': 1, 'completion_id': ids[1], 'status': 'reserved'}}}
        await users.insert_one(survivor.copy())
        original = await users.find_one({'id': 'survivor'})
        for cid in ids[1:]:
            await c.insert_one({'_id': cid, 'version': 1, 'host_id': 'gone',
                               'guest_id': 'survivor', 'status': 'admitting'})
        class Interrupted:
            def __init__(self, collection, phase): self.collection, self.phase = collection, phase
            def __getattr__(self, name): return getattr(self.collection, name)
            async def update_one(self, *args, **kwargs):
                if self.phase != 'before_checkpoint':
                    await self.collection.update_one(*args, **kwargs)
                raise RuntimeError('synthetic interruption')
        with pytest.raises(RuntimeError, match='synthetic interruption'):
            await checkpoint_admission_cleanup(
                Interrupted(c, failure) if failure == 'cleanup_ack' else c, users,
                states if failure == 'cleanup_ack' else Interrupted(states, failure), limit=1)
        state = await states.find_one({'_id': 'battle-admission-privacy-v1'})
        assert state['revision'] == (1 if failure == 'checkpoint_ack' else 0)
        assert (await c.find_one({'_id': ids[2]}))['host_id'] == 'gone'  # look-ahead untouched
        result = await checkpoint_admission_cleanup(c, users, states, limit=1)
        if not result['pass_complete']:
            result = await checkpoint_admission_cleanup(c, users, states, limit=1)
        assert result['pass_complete']
        # A late UUID behind the previous cursor is found on the next pass.
        await c.insert_one({'_id': ids[0], 'version': 1, 'host_id': 'gone',
                           'guest_id': 'survivor', 'status': 'admitted'})
        assert (await checkpoint_admission_cleanup(c, users, states, limit=1))['checked'] == 1
        assert (await c.find_one({'_id': ids[0]}))['status'] == 'cancelled'
        assert await c.count_documents({'host_id': None, 'status': 'cancelled'}) == 3
        assert await users.find_one({'id': 'survivor'}) == original
        assert await states.count_documents({'_id': 'battle-completion-privacy-v1'}) == 0
    asyncio.run(run())


def test_admission_cleanup_checkpoint_conflict_and_corruption(server):
    from battle_admission import checkpoint_admission_cleanup
    async def run():
        c, users, states = server.db.battle_admissions, server.db.users, server.db.cleanup_checkpoints
        cid = str(uuid.uuid4())
        await c.insert_one({'_id': cid, 'version': 1, 'host_id': 'gone', 'guest_id': 'gone-too', 'status': 'admitted'})
        class Competing:
            def __getattr__(self, name): return getattr(states, name)
            async def update_one(self, *args, **kwargs):
                assert (await checkpoint_admission_cleanup(c, users, states, limit=1))['status'] == 'checkpointed'
                return await states.update_one(*args, **kwargs)
        assert (await checkpoint_admission_cleanup(c, users, Competing(), limit=1))['status'] == 'checkpoint_conflict'
        before = await states.find_one({'_id': 'battle-admission-privacy-v1'})
        assert before['revision'] == 1 and before['cursor'] is None
        await c.update_one({'_id': cid}, {'$set': {'status': 'unexpected'}})
        result = await checkpoint_admission_cleanup(c, users, states, limit=1)
        assert result['status'] == 'blocked_corrupt_records' and result['invalid'] == 1
        assert await states.find_one({'_id': before['_id']}) == before
    asyncio.run(run())


@pytest.mark.parametrize('phase', ['before_insert', 'before_reservation', 'before_admitted'])
def test_admission_cancellation_fences_inflight_start(server, phase):
    from battle_admission import admit_battle, cancel_battle_admission
    async def run():
        c, users, cid = server.db.battle_admissions, server.db.users, str(uuid.uuid4())
        await users.insert_many([{'id': uid, 'xp': 7} for uid in ('host', 'guest')])
        cancelled = False
        async def cancel():
            nonlocal cancelled
            if not cancelled:
                cancelled = True
                assert (await cancel_battle_admission(c, users, cid, 'host', 'guest'))['status'] == 'cancelled'
        class Journal:
            def __getattr__(self, name): return getattr(c, name)
            async def insert_one(self, doc):
                if phase == 'before_insert': await cancel()
                return await c.insert_one(doc)
            async def update_one(self, query, update, *a, **k):
                if phase == 'before_admitted' and update.get('$set', {}).get('status') == 'admitted':
                    await cancel()
                return await c.update_one(query, update, *a, **k)
        class Users:
            def __getattr__(self, name): return getattr(users, name)
            async def update_one(self, *a, **k):
                if phase == 'before_reservation': await cancel()
                return await users.update_one(*a, **k)
        assert (await admit_battle(Journal(), Users(), cid, 'host', 'guest', receipt_limit=1))['status'] != 'admitted'
        assert cancelled and (await c.find_one({'_id': cid}))['status'] == 'cancelled'
        before = [await users.find_one({'id': uid}) for uid in ('host', 'guest')]
        for _ in range(2):
            assert (await admit_battle(c, users, cid, 'host', 'guest', receipt_limit=1))['status'] == 'cancelled'
            assert (await cancel_battle_admission(c, users, cid, 'host', 'guest'))['status'] == 'cancelled'
        assert [await users.find_one({'id': uid}) for uid in ('host', 'guest')] == before
        assert all(u['xp'] == 7 for u in before)
        assert await c.count_documents({}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('phase', ['insert_ack', 'update_ack', 'admitted_race', 'deleted'])
def test_admission_cancellation_recovers_without_releasing_capacity(server, phase):
    from battle_admission import admit_battle, cancel_battle_admission
    async def run():
        c, users, cid = server.db.battle_admissions, server.db.users, str(uuid.uuid4())
        await users.insert_many([{'id': uid, 'xp': 9} for uid in ('host', 'guest')])
        if phase != 'insert_ack':
            await c.insert_one({'_id': cid, 'version': 1, 'host_id': 'host', 'guest_id': 'guest', 'status': 'admitting'})
        if phase == 'deleted':
            await users.delete_one({'id': 'host'})
        class Journal:
            def __getattr__(self, name): return getattr(c, name)
            async def insert_one(self, doc):
                result = await c.insert_one(doc)
                if phase == 'insert_ack': raise RuntimeError('synthetic lost acknowledgment')
                return result
            async def update_one(self, query, update, *a, **k):
                if phase == 'admitted_race':
                    assert (await admit_battle(c, users, cid, 'host', 'guest', receipt_limit=1))['status'] == 'admitted'
                result = await c.update_one(query, update, *a, **k)
                if phase == 'update_ack': raise RuntimeError('synthetic lost acknowledgment')
                return result
        if phase.endswith('_ack'):
            with pytest.raises(RuntimeError, match='lost acknowledgment'):
                await cancel_battle_admission(Journal(), users, cid, 'host', 'guest')
        else:
            result = await cancel_battle_admission(Journal(), users, cid, 'host', 'guest')
            assert result['status'] == ('already_admitted' if phase == 'admitted_race' else 'cancelled')
        expected = 'already_admitted' if phase == 'admitted_race' else 'cancelled'
        before = [await users.find_one({'id': uid}) for uid in ('host', 'guest')]
        assert (await cancel_battle_admission(c, users, cid, 'host', 'guest'))['status'] == expected
        assert [await users.find_one({'id': uid}) for uid in ('host', 'guest')] == before
        doc = await c.find_one({'_id': cid})
        assert doc['status'] == ('admitted' if phase == 'admitted_race' else 'cancelled')
        if phase == 'deleted': assert doc['host_id'] is None
        assert (await cancel_battle_admission(c, users, cid, 'host', 'wrong-guest'))['status'] == 'identity_conflict'
    asyncio.run(run())


def test_durable_battle_moves_reconstruct_outcome_and_retry(server):
    from battle_admission import admit_battle
    from battle_game_state import persist_battle_move, replay_moves
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 3} for uid in ('host', 'guest', 'outsider')])
        assert (await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1))['status'] == 'admitted'
        args = (db.battle_game_states, db.battle_admissions, db.users, cid)
        assert (await persist_battle_move(*args, 'outsider', 0, 0))['status'] == 'inactive'
        assert (await persist_battle_move(*args, 'guest', 0, 0))['status'] == 'wrong_turn'
        moves = [0, 1, 0, 1, 0, 1, 0]
        for revision, col in enumerate(moves):
            uid = 'host' if revision % 2 == 0 else 'guest'
            assert (await persist_battle_move(*args, uid, revision, col))['status'] == 'persisted'
            assert (await persist_battle_move(*args, uid, revision, col))['status'] == 'replayed'
        # Reconstruct solely from storage; no room/global cache participates.
        stored = await db.battle_game_states.find_one({'_id': cid})
        state = replay_moves(stored['moves'])
        assert state['winner'] == 'host' and state['status'] == 'ended' and state['revision'] == 7
        assert (await persist_battle_move(*args, 'guest', 7, 2))['status'] == 'ended'
        assert (await persist_battle_move(*args, 'host', 0, 2))['status'] == 'revision_conflict'
        assert await db.battle_game_states.find_one({'_id': cid}) == stored
        assert set(stored) == {'_id', 'version', 'moves'}
        assert await db.users.count_documents({'xp': 3}) == 3
        assert await db.battle_completions.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('phase', ['lost_ack', 'competing_move', 'deletion'])
def test_durable_battle_move_interruption_and_races(server, phase):
    from battle_admission import admit_battle, redact_admission_participant
    from battle_game_state import persist_battle_move
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
        await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1)
        c = db.battle_game_states
        args = (db.battle_admissions, db.users, cid, 'host', 0)
        class State:
            def __getattr__(self, name): return getattr(c, name)
            async def update_one(self, *a, **k):
                if phase == 'competing_move':
                    assert (await persist_battle_move(c, *args, 2))['status'] == 'persisted'
                if phase == 'deletion':
                    await db.users.delete_one({'id': 'host'})
                    await redact_admission_participant(db.battle_admissions, 'host')
                saved = await c.update_one(*a, **k)
                if phase == 'lost_ack': raise RuntimeError('synthetic lost move acknowledgment')
                return saved
        if phase == 'lost_ack':
            with pytest.raises(RuntimeError, match='lost move acknowledgment'):
                await persist_battle_move(State(), *args, 0)
            assert (await persist_battle_move(c, *args, 0))['status'] == 'replayed'
        else:
            result = await persist_battle_move(State(), *args, 0)
            assert result['status'] == ('revision_conflict' if phase == 'competing_move' else 'inactive')
        assert (await c.find_one({'_id': cid}))['moves'] == ([2] if phase == 'competing_move' else [0])
        assert await db.users.count_documents({'xp': {'$ne': 0}}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('moves', [[True], [7], [0]*7, [0,1,0,1,0,1,0,2], 'bad', [0]*43])
def test_durable_battle_rejects_corrupt_histories(moves):
    from battle_game_state import replay_moves
    with pytest.raises(ValueError): replay_moves(moves)


def test_durable_battle_replay_matches_existing_rules(server):
    import random
    from battle_game_state import replay_moves
    rng = random.Random(9814)
    winners = set()
    for _ in range(100):
        board, moves = server._empty_board(), []
        for index in range(42):
            col = rng.choice([c for c in range(7) if board[0][c] == 0])
            marker = 1 + index % 2
            assert server._c4_drop(board, col, marker) is not None
            moves.append(col)
            state = replay_moves(moves)
            win = server._c4_win(board, marker)
            assert state['board'] == board and state['revision'] == len(moves)
            assert state['winner'] == (('host' if marker == 1 else 'guest') if win else None)
            assert (state['status'] == 'ended') == bool(win or server._c4_full(board))
            if state['status'] == 'ended':
                winners.add(state['winner'])
                break
    assert {'host', 'guest'} <= winners


@pytest.mark.parametrize('failure', ['none', 'outcome_ack', 'guest_write', 'guest_ack', 'delete_host', 'block_host', 'block_guest'])
def test_durable_battle_finalization_recovers_partial_awards(server, failure):
    from battle_admission import admit_battle, redact_admission_participant
    from battle_completion_recovery import redact_completion_participant
    from battle_game_state import persist_battle_move, finalize_battle
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest', 'outsider')])
        await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1)
        for revision, col in enumerate([0,1,0,1,0,1,0]):
            assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users,
                cid, 'host' if revision % 2 == 0 else 'guest', revision, col))['status'] == 'persisted'
        class Outcomes:
            def __getattr__(self, name): return getattr(db.battle_completions, name)
            async def insert_one(self, document):
                result = await db.battle_completions.insert_one(document)
                if failure == 'outcome_ack': raise RuntimeError('synthetic interruption')
                return result
        class Users:
            def __getattr__(self, name): return getattr(db.users, name)
            async def update_one(self, query, update, *a, **k):
                if query.get('id') == 'guest' and 'xp' in update.get('$set', {}):
                    if failure == 'guest_ack':
                        await db.users.update_one(query, update, *a, **k)
                    if failure == 'delete_host':
                        await db.users.delete_one({'id': 'host'})
                        await redact_completion_participant(db.battle_completions, 'host')
                        await redact_admission_participant(db.battle_admissions, 'host')
                    if failure in ('block_host', 'block_guest'):
                        actor = 'host' if failure == 'block_host' else 'guest'
                        target = 'guest' if actor == 'host' else 'host'
                        await server.block_user(target, await db.users.find_one({'id': actor}))
                    if failure in ('guest_write', 'guest_ack', 'delete_host', 'block_host', 'block_guest'):
                        raise RuntimeError('synthetic interruption')
                return await db.users.update_one(query, update, *a, **k)
        args = (db.battle_game_states, db.battle_admissions, Outcomes(), Users(), cid, 'host', server.calculate_battle_reward)
        if failure != 'none':
            with pytest.raises(RuntimeError, match='synthetic interruption'):
                await finalize_battle(*args, receipt_limit=1, decisions=db.battle_outcome_decisions)
        else:
            assert (await finalize_battle(*args, receipt_limit=1, decisions=db.battle_outcome_decisions))['status'] == 'resolved'
        if failure in ('block_host', 'block_guest'):
            assert (await db.battle_admissions.find_one({'_id': cid}))['status'] == 'cancelled'
            assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users, cid, 'host', 0, 0))['status'] == 'inactive'
        # Discard the request/wrappers and recover using stored state only.
        async def resume(uid):
            return await finalize_battle(db['battle_game_states'], db['battle_admissions'],
                db['battle_completions'], db['users'], cid, uid, server.calculate_battle_reward, receipt_limit=1, decisions=db.battle_outcome_decisions)
        assert (await resume('outsider'))['status'] == 'inactive'
        assert (await resume('guest'))['status'] == 'resolved'
        first = [await db.users.find_one({'id': uid}) for uid in ('host', 'guest')]
        assert first[1]['xp'] == 5 and first[1]['total_plays'] == 1
        if failure == 'delete_host':
            assert first[0] is None
            assert (await db.battle_completions.find_one({'_id': cid}))['host_id'] is None
        else:
            assert first[0]['xp'] == 30 and first[0]['total_wins'] == 1 and first[0]['total_plays'] == 1
        assert (await resume('guest'))['status'] == 'resolved'
        assert [await db.users.find_one({'id': uid}) for uid in ('host', 'guest')] == first
        assert await db.battle_completions.count_documents({}) == 1
        if failure in ('block_host', 'block_guest'):
            actor = 'host' if failure == 'block_host' else 'guest'
            target = 'guest' if actor == 'host' else 'host'
            await server.unblock_user(target, await db.users.find_one({'id': actor}))
            assert (await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1))['status'] == 'cancelled'
            assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users, cid, 'host', 0, 0))['status'] == 'inactive'
    asyncio.run(run())


@pytest.mark.parametrize('case', ['not_ended', 'corrupt_state', 'missing_state', 'cancelled', 'conflict', 'participant_conflict'])
def test_durable_battle_finalization_rejects_unproven_outcomes(server, case):
    from battle_admission import admit_battle
    from battle_game_state import finalize_battle
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
        await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1)
        if case != 'missing_state':
            await db.battle_game_states.insert_one({'_id': cid, 'version': 1,
                'moves': [] if case == 'not_ended' else [True] if case == 'corrupt_state' else [0,1,0,1,0,1,0]})
        if case == 'cancelled':
            await db.battle_admissions.update_one({'_id': cid}, {'$set': {'status': 'cancelled'}})
        if case in ('conflict', 'participant_conflict'):
            await db.battle_completions.insert_one({'_id': cid, 'version': 1, 'host_id': 'host',
                'guest_id': 'wrong-guest' if case == 'participant_conflict' else 'guest',
                'winner': 'host' if case == 'participant_conflict' else 'guest'})
        before = [await db.users.find_one({'id': uid}) for uid in ('host', 'guest')]
        result = await finalize_battle(db.battle_game_states, db.battle_admissions, db.battle_completions,
            db.users, cid, 'host', server.calculate_battle_reward, receipt_limit=1, decisions=db.battle_outcome_decisions)
        assert result['status'] == {'cancelled': 'inactive', 'conflict': 'identity_conflict', 'participant_conflict': 'identity_conflict'}.get(case, case)
        assert [await db.users.find_one({'id': uid}) for uid in ('host', 'guest')] == before
        assert await db.battle_completions.count_documents({}) == (1 if case in ('conflict', 'participant_conflict') else 0)
    asyncio.run(run())


@pytest.mark.parametrize('revision, status', [(0, 409), (3, 409), (True, 422), ('2', 422), (2.0, 422), (None, 422), (-1, 422), (42, 422)])
def test_battle_http_revision_rejects_stale_or_invalid_moves(server, monkeypatch, revision, status):
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            registered = await client.post('/api/auth/register', json=payload('revision-fixture', 'revision@example.com'))
            account = registered.json()
            uid = account['user']['id']
            room = playing_room()
            room.update(host_id=uid, guest_id='synthetic-guest', moves=2)
            room['board'][5][:2] = [1, 2]
            server._battle_rooms[room['id']] = room
            before = deepcopy(room)
            before_user = await server.db.users.find_one({'id': uid})
            monkeypatch.setattr(server, 'broadcast_battle_state', AsyncMock())
            monkeypatch.setattr(server, '_award_battle_result', AsyncMock())
            url = '/api/battle/' + room['id'] + '/move'
            headers = {'Authorization': 'Bearer ' + account['token']}
            response = await client.post(url, headers=headers, json={'col': 0, 'expected_revision': revision})
            assert response.status_code == status
            assert room == before
            assert await server.db.users.find_one({'id': uid}) == before_user
            server.broadcast_battle_state.assert_not_awaited()
            server._award_battle_result.assert_not_awaited()
            valid = await client.post(url, headers=headers, json={'col': 0, 'expected_revision': 2})
            assert valid.status_code == 200 and room['moves'] == 3
            assert room['board'][4][0] == 1
            duplicate = await client.post(url, headers=headers, json={'col': 0, 'expected_revision': 2})
            assert duplicate.status_code == 409 and room['moves'] == 3
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
@pytest.mark.parametrize('phase', ['before_admission', 'during_admission', 'before_move', 'during_move'])
def test_durable_battle_block_fences_admission_and_moves(server, role, phase):
    from battle_admission import admit_battle
    from battle_game_state import persist_battle_move, finalize_battle
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
        other = 'guest' if role == 'host' else 'host'
        async def block():
            await db.users.update_one({'id': role}, {'$addToSet': {'blocked_user_ids': other}})
        class Admissions:
            def __getattr__(self, key): return getattr(db.battle_admissions, key)
            async def update_one(self, query, update, *a, **k):
                result = await db.battle_admissions.update_one(query, update, *a, **k)
                if phase == 'during_admission' and update.get('$set', {}).get('status') == 'admitted':
                    await block()
                return result
        class States:
            def __getattr__(self, key): return getattr(db.battle_game_states, key)
            async def update_one(self, query, update, *a, **k):
                result = await db.battle_game_states.update_one(query, update, *a, **k)
                if phase == 'during_move': await block()
                return result
        if phase == 'before_admission': await block()
        result = await admit_battle(Admissions(), db.users, cid, 'host', 'guest', receipt_limit=1)
        if 'admission' in phase:
            assert result['status'] == 'blocked'
            journal = await db.battle_admissions.find_one({'_id': cid})
            if phase == 'before_admission':
                assert journal is None
                assert await db.users.count_documents({'battle_reward_receipts': {'$exists': True}}) == 0
            else:
                assert journal['status'] == 'cancelled'
                # Unblocking cannot revive a permanently cancelled game identity.
                await db.users.update_one({'id': role}, {'$set': {'blocked_user_ids': []}})
                assert (await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1))['status'] == 'cancelled'
        else:
            assert result['status'] == 'admitted'
            if phase == 'before_move': await block()
            moved = await persist_battle_move(States(), db.battle_admissions, db.users, cid, 'host', 0, 0)
            assert moved['status'] == 'inactive'
            stored = await db.battle_game_states.find_one({'_id': cid})
            assert stored is None if phase == 'before_move' else stored['moves'] == [0]
            # No new outcome may be materialized for a blocked relationship.
            await db.battle_game_states.replace_one({'_id': cid}, {'_id': cid, 'version': 1, 'moves': [0, 1, 0, 1, 0, 1, 0]}, upsert=True)
            result = await finalize_battle(db.battle_game_states, db.battle_admissions, db.battle_completions, db.users, cid, 'host', server.calculate_battle_reward, receipt_limit=1, decisions=db.battle_outcome_decisions)
            assert result['status'] == 'inactive'
        assert await db.users.count_documents({'xp': 0}) == 2
        assert await db.battle_completions.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('action', ['block', 'unblock'])
@pytest.mark.parametrize('after_write', [False, True])
@pytest.mark.parametrize('reverse', [False, True])
@pytest.mark.parametrize('fault_stage', ['bulk', 'decision'])
def test_http_block_cancels_durable_battles_before_unblock(server, monkeypatch, action, after_write, reverse, fault_stage):
    from pymongo.errors import AutoReconnect
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app, raise_app_exceptions=False), base_url='http://test') as client:
            accounts = [(await client.post('/api/auth/register', json=payload('cancel-fixture', f'cancel-{i}@example.com'))).json() for i in range(2)]
            actor, target = [a['user']['id'] for a in accounts]
            headers = {'Authorization': 'Bearer ' + accounts[0]['token']}
            original = server.db
            host, guest = (target, actor) if reverse else (actor, target)
            ids = [str(uuid.uuid4()) for _ in range(3)]
            docs = [{'_id': ids[i], 'version': 1, 'host_id': host, 'guest_id': guest if i < 2 else 'other', 'status': status}
                    for i, status in enumerate(['admitting', 'admitted', 'admitted'])]
            await original.battle_admissions.insert_many(deepcopy(docs))
            receipt = {ids[0]: {'version': 1, 'completion_id': ids[0], 'status': 'reserved'}}
            await original.users.update_one({'id': actor}, {'$set': {'battle_reward_receipts': receipt}})
            if action == 'unblock':
                await original.users.update_one({'id': actor}, {'$addToSet': {'blocked_user_ids': target}})
            failed = False
            class Admissions:
                def __getattr__(self, key): return getattr(original.battle_admissions, key)
                async def update_many(self, query, update, *a, **k):
                    nonlocal failed
                    if fault_stage == 'bulk' and not failed:
                        failed = True
                        if after_write: await original.battle_admissions.update_many(query, update, *a, **k)
                        raise AutoReconnect('synthetic cancellation acknowledgment failure')
                    return await original.battle_admissions.update_many(query, update, *a, **k)
            class Decisions:
                def __getattr__(self, key): return getattr(original.battle_outcome_decisions, key)
                async def insert_one(self, document):
                    nonlocal failed
                    if fault_stage == 'decision' and not failed:
                        failed = True
                        if after_write: await original.battle_outcome_decisions.insert_one(document)
                        raise AutoReconnect('synthetic terminal cancellation acknowledgment failure')
                    return await original.battle_outcome_decisions.insert_one(document)
            class Database:
                battle_admissions = Admissions()
                battle_outcome_decisions = Decisions()
                def __getattr__(self, key): return getattr(original, key)
            monkeypatch.setattr(server, 'db', Database())
            server._battle_rooms['CANCEL'] = {'host_id': host, 'guest_id': guest}
            request = client.post if action == 'block' else client.delete
            response = await request('/api/safety/block/' + target, headers=headers)
            assert response.status_code == 500 and failed
            assert 'CANCEL' not in server._battle_rooms
            assert target in (await original.users.find_one({'id': actor}))['blocked_user_ids']
            response = await request('/api/safety/block/' + target, headers=headers)
            assert response.status_code == 200
            assert (await client.delete('/api/safety/block/' + target, headers=headers)).status_code == 200
            for i in range(2):
                assert await original.battle_admissions.find_one({'_id': ids[i]}) == {**docs[i], 'status': 'cancelled'}
                assert (await original.battle_outcome_decisions.find_one({'_id': ids[i]}))['status'] == 'cancelled'
            assert await original.battle_admissions.find_one({'_id': ids[2]}) == docs[2]
            assert await original.battle_outcome_decisions.count_documents({}) == 2
            account = await original.users.find_one({'id': actor})
            assert target not in account.get('blocked_user_ids', [])
            assert account['battle_reward_receipts'] == receipt
            assert await original.battle_completions.count_documents({}) == 0
            if action == 'block': assert await original.safety_reports.count_documents({'context': 'block'}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
@pytest.mark.parametrize('lost_ack', [False, True])
@pytest.mark.parametrize('legacy', [False, True])
def test_durable_admission_remembers_block_after_late_insert(server, role, lost_ack, legacy):
    from pymongo.errors import AutoReconnect
    from battle_admission import admit_battle
    from battle_game_state import persist_battle_move, finalize_battle
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest', 'other')])
        other = 'guest' if role == 'host' else 'host'
        unrelated = str(uuid.uuid4())
        assert (await admit_battle(db.battle_admissions, db.users, unrelated, role, 'other', receipt_limit=4))['status'] == 'admitted'
        unavailable = False
        class Users:
            def __getattr__(self, key): return getattr(db.users, key)
            async def find_one(self, *a, **k):
                if unavailable: raise AutoReconnect('synthetic process unavailable during cleanup')
                return await db.users.find_one(*a, **k)
        class Admissions:
            def __getattr__(self, key): return getattr(db.battle_admissions, key)
            async def insert_one(self, document, *a, **k):
                nonlocal unavailable
                # Both cancellation scans miss this not-yet-inserted identity.
                await server.block_user(other, await db.users.find_one({'id': role}))
                await server.unblock_user(other, await db.users.find_one({'id': role}))
                if legacy:
                    document = {key: value for key, value in document.items() if not key.endswith('_safety_token')}
                    document['version'] = 1
                result = await db.battle_admissions.insert_one(document, *a, **k)
                if lost_ack:
                    unavailable = True
                    raise AutoReconnect('synthetic unknown insert acknowledgment')
                return result
        if lost_ack:
            with pytest.raises(AutoReconnect):
                await admit_battle(Admissions(), Users(), cid, 'host', 'guest', receipt_limit=4)
        else:
            assert (await admit_battle(Admissions(), Users(), cid, 'host', 'guest', receipt_limit=4))['status'] == 'blocked'
        # Fresh collection handles model restart: no in-memory snapshot survives.
        for _ in range(2):
            assert (await admit_battle(db['battle_admissions'], db['users'], cid, 'host', 'guest', receipt_limit=4))['status'] in ('blocked', 'cancelled')
        assert (await db.battle_admissions.find_one({'_id': cid}))['status'] == 'cancelled'
        assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users, cid, 'host', 0, 0))['status'] == 'inactive'
        await db.battle_game_states.insert_one({'_id': cid, 'version': 1, 'moves': [0, 1, 0, 1, 0, 1, 0]})
        assert (await finalize_battle(db.battle_game_states, db.battle_admissions, db.battle_completions, db.users, cid, 'host', server.calculate_battle_reward, receipt_limit=4, decisions=db.battle_outcome_decisions))['status'] == 'inactive'
        assert await db.battle_completions.count_documents({}) == 0
        assert await db.users.count_documents({'xp': 0}) == 3
        # The fence is pair-specific, and new server-owned games remain possible.
        assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users, unrelated, role, 0, 0))['status'] == 'persisted'
        fresh = str(uuid.uuid4())
        assert (await admit_battle(db.battle_admissions, db.users, fresh, 'host', 'guest', receipt_limit=4))['status'] == 'admitted'
        assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users, fresh, 'host', 0, 0))['status'] == 'persisted'
    asyncio.run(run())


def test_battle_safety_token_private_retry_stable_and_deleted(server):
    from battle_admission import safety_token_key
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = [(await client.post('/api/auth/register', json=payload('safety-token', f'token-{i}@example.com'))).json() for i in range(3)]
            actor, target, other = [a['user']['id'] for a in accounts]
            headers = {'Authorization': 'Bearer ' + accounts[0]['token']}
            url = '/api/safety/block/' + target
            assert (await client.post(url, headers=headers)).status_code == 200
            tokens = (await server.db.users.find_one({'id': actor}))['battle_safety_tokens']
            first = tokens[safety_token_key(target)]
            assert (await client.post(url, headers=headers)).status_code == 200
            assert (await client.delete(url, headers=headers)).status_code == 200
            assert (await server.db.users.find_one({'id': actor}))['battle_safety_tokens'] == tokens
            profile = await client.get('/api/auth/me', headers=headers)
            assert profile.status_code == 200
            assert 'battle_safety_tokens' not in profile.text and first not in profile.text
            assert (await client.post(url, headers=headers)).status_code == 200
            assert (await server.db.users.find_one({'id': actor}))['battle_safety_tokens'][safety_token_key(target)] != first
            assert (await client.post('/api/safety/block/' + other, headers=headers)).status_code == 200
            other_token = (await server.db.users.find_one({'id': actor}))['battle_safety_tokens'][safety_token_key(other)]
            response = await client.request('DELETE', '/api/auth/account',
                headers={'Authorization': 'Bearer ' + accounts[1]['token']},
                json={'password': 'safety-token'})
            assert response.status_code == 200
            assert (await server.db.users.find_one({'id': actor}))['battle_safety_tokens'] == {safety_token_key(other): other_token}
    asyncio.run(run())


@pytest.mark.parametrize('case', ['account_map', 'account_token', 'missing_token', 'invalid_token', 'extra_field', 'legacy_extra'])
def test_durable_admission_safety_corruption_fails_closed(server, case):
    from battle_admission import admit_battle, safety_token_key
    from battle_game_state import persist_battle_move
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
        assert (await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1))['status'] == 'admitted'
        if case.startswith('account_'):
            tokens = [] if case == 'account_map' else {safety_token_key('guest'): 'invalid'}
            await db.users.update_one({'id': 'host'}, {'$set': {'battle_safety_tokens': tokens}})
        else:
            update = {'missing_token': {'$unset': {'host_safety_token': ''}},
                      'invalid_token': {'$set': {'host_safety_token': 7}},
                      'extra_field': {'$set': {'unexpected': True}},
                      'legacy_extra': {'$set': {'version': 1}}}[case]
            await db.battle_admissions.update_one({'_id': cid}, update)
        assert (await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1))['status'] == ('corrupt_safety' if case.startswith('account_') else 'corrupt_admission')
        assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users, cid, 'host', 0, 0))['status'] == 'inactive'
        assert await db.battle_game_states.count_documents({}) == 0
        assert await db.users.count_documents({'xp': 0}) == 2
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
def test_durable_move_checks_safety_binding_independently_of_cleanup(server, role):
    from battle_admission import admit_battle
    from battle_game_state import persist_battle_move, finalize_battle
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
        await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1)
        old = await db.battle_admissions.find_one({'_id': cid})
        other = 'guest' if role == 'host' else 'host'
        await server.block_user(other, await db.users.find_one({'id': role}))
        await server.unblock_user(other, await db.users.find_one({'id': role}))
        # Model an admitted record arriving after the bulk scans, without retrying
        # admission first. Each gameplay/finalization gate must inspect the token.
        await db.battle_admissions.replace_one({'_id': cid}, old)
        assert (await persist_battle_move(db.battle_game_states, db.battle_admissions, db.users, cid, 'host', 0, 0))['status'] == 'inactive'
        await db.battle_game_states.insert_one({'_id': cid, 'version': 1, 'moves': [0, 1, 0, 1, 0, 1, 0]})
        assert (await finalize_battle(db.battle_game_states, db.battle_admissions, db.battle_completions, db.users, cid, 'host', server.calculate_battle_reward, receipt_limit=1, decisions=db.battle_outcome_decisions))['status'] == 'inactive'
        assert await db.battle_completions.count_documents({}) == 0
        assert await db.users.count_documents({'xp': 0}) == 2
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
@pytest.mark.parametrize('unblock', [False, True])
def test_battle_finalization_rechecks_admission_after_history_read(server, role, unblock):
    from battle_admission import admit_battle
    from battle_game_state import finalize_battle
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        await db.users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'guest')])
        await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1)
        await db.battle_game_states.insert_one({'_id': cid, 'version': 1, 'moves': [0, 1, 0, 1, 0, 1, 0]})
        other = 'guest' if role == 'host' else 'host'
        class States:
            async def find_one(self, query):
                document = await db.battle_game_states.find_one(query)
                # Cancellation completes after the entry gate, before history
                # returns. It must not authorize a new immutable outcome.
                await server.block_user(other, await db.users.find_one({'id': role}))
                if unblock:
                    await server.unblock_user(other, await db.users.find_one({'id': role}))
                return document
        result = await finalize_battle(States(), db.battle_admissions, db.battle_completions, db.users,
            cid, 'host', server.calculate_battle_reward, receipt_limit=1, decisions=db.battle_outcome_decisions)
        assert result['status'] == 'inactive'
        assert await db.battle_completions.count_documents({}) == 0
        for _ in range(2):
            assert (await finalize_battle(db.battle_game_states, db.battle_admissions, db.battle_completions,
                db.users, cid, 'host', server.calculate_battle_reward, receipt_limit=1, decisions=db.battle_outcome_decisions))['status'] == 'inactive'
        assert await db.users.count_documents({'xp': 0}) == 2
        assert (await db.battle_admissions.find_one({'_id': cid}))['status'] == 'cancelled'
    asyncio.run(run())


@pytest.mark.parametrize('first', ['cancelled', 'completed'])
@pytest.mark.parametrize('failure', ['none', 'before_write', 'after_write'])
def test_outcome_decision_orders_concurrency_and_unknown_ack(server, first, failure):
    from pymongo.errors import AutoReconnect
    from battle_outcome_decision import cancel_outcome, commit_outcome
    async def run():
        collection, cid = server.db.battle_outcome_decisions, str(uuid.uuid4())
        history = [0, 1, 0, 1, 0, 1, 0]
        entered, resume = asyncio.Event(), asyncio.Event()
        class Delayed:
            def __getattr__(self, key): return getattr(collection, key)
            async def insert_one(self, document):
                entered.set()
                await asyncio.wait_for(resume.wait(), 5)
                return await collection.insert_one(document)
        class Interrupted:
            def __getattr__(self, key): return getattr(collection, key)
            async def insert_one(self, document):
                if failure == 'before_write': raise AutoReconnect('synthetic before decision')
                result = await collection.insert_one(document)
                if failure == 'after_write': raise AutoReconnect('synthetic unknown decision ack')
                return result
        async def invoke(c, status):
            return await cancel_outcome(c, cid) if status == 'cancelled' else await commit_outcome(c, cid, history)
        other = 'completed' if first == 'cancelled' else 'cancelled'
        loser = asyncio.create_task(invoke(Delayed(), other))
        try:
            await asyncio.wait_for(entered.wait(), 5)
            if failure == 'none':
                assert (await invoke(Interrupted(), first))['status'] == first
            else:
                with pytest.raises(AutoReconnect): await invoke(Interrupted(), first)
        finally:
            resume.set()
        expected = other if failure == 'before_write' else first
        assert (await asyncio.wait_for(loser, 5))['status'] == expected
        saved = await collection.find_one({'_id': cid})
        # Fresh collection handles recover only the stored decision. Repeated
        # opposite requests must never overwrite the winner or change history.
        for status in (first, other, first):
            assert (await invoke(server.db['battle_outcome_decisions'], status))['status'] == expected
            assert await collection.find_one({'_id': cid}) == saved
        assert await collection.count_documents({}) == 1
        assert await server.db.users.count_documents({}) == 0
        assert await server.db.battle_completions.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('case', ['conflict', 'corrupt', 'missing', 'unended', 'invalid_move'])
def test_outcome_decision_rejects_unproven_results(server, case):
    from battle_outcome_decision import cancel_outcome, commit_outcome
    from pymongo.errors import DuplicateKeyError
    async def run():
        c, cid = server.db.battle_outcome_decisions, str(uuid.uuid4())
        history = [0, 1, 0, 1, 0, 1, 0]
        if case in ('unended', 'invalid_move'):
            with pytest.raises(ValueError):
                await commit_outcome(c, cid, [0] if case == 'unended' else [True])
            assert await c.count_documents({}) == 0
            return
        if case == 'missing':
            class Missing:
                async def insert_one(self, document): raise DuplicateKeyError('synthetic missing receipt')
                async def find_one(self, query): return None
            assert (await cancel_outcome(Missing(), cid))['status'] == 'corrupt_decision'
            return
        await commit_outcome(c, cid, history)
        if case == 'corrupt': await c.update_one({'_id': cid}, {'$set': {'winner': 'guest'}})
        saved = await c.find_one({'_id': cid})
        result = await commit_outcome(c, cid, [2, 3, 2, 3, 2, 3, 2])
        assert result['status'] == ('identity_conflict' if case == 'conflict' else 'corrupt_decision')
        assert await c.find_one({'_id': cid}) == saved
    asyncio.run(run())


@pytest.mark.parametrize('role', ['host', 'guest'])
@pytest.mark.parametrize('phase', ['cancel_first', 'complete_first', 'unknown_ack', 'delete_after_decision'])
def test_finalization_terminal_decision_controls_awards(server, role, phase):
    from battle_admission import admit_battle
    from battle_game_state import finalize_battle
    from pymongo.errors import AutoReconnect
    async def run():
        db, cid = server.db, str(uuid.uuid4())
        password = 'decision-deletion-fixture'
        await db.users.insert_many([{'id': uid, 'xp': 0, 'password_hash': server.hash_password(password)} for uid in ('host', 'guest')])
        await admit_battle(db.battle_admissions, db.users, cid, 'host', 'guest', receipt_limit=1)
        await db.battle_game_states.insert_one({'_id': cid, 'version': 1, 'moves': [0,1,0,1,0,1,0]})
        other = 'guest' if role == 'host' else 'host'
        async def block():
            await server.block_user(other, await db.users.find_one({'id': role}))
            await server.unblock_user(other, await db.users.find_one({'id': role}))
        class Decisions:
            def __getattr__(self, key): return getattr(db.battle_outcome_decisions, key)
            async def insert_one(self, document):
                if phase == 'cancel_first': await block()
                result = await db.battle_outcome_decisions.insert_one(document)
                if phase in ('complete_first', 'unknown_ack'): await block()
                if phase == 'delete_after_decision':
                    await server.delete_account(server.AccountDeletionIn(password=password), await db.users.find_one({'id': role}))
                if phase in ('unknown_ack', 'delete_after_decision'):
                    raise AutoReconnect('synthetic decision committed before materialization')
                return result
        async def finish(decisions, requester='host'):
            return await finalize_battle(db.battle_game_states, db.battle_admissions, db.battle_completions,
                db.users, cid, requester, server.calculate_battle_reward, receipt_limit=1, decisions=decisions)
        if phase in ('unknown_ack', 'delete_after_decision'):
            with pytest.raises(AutoReconnect): await finish(Decisions())
            assert await db.battle_completions.count_documents({}) == 0
        else:
            assert (await finish(Decisions()))['status'] == ('inactive' if phase == 'cancel_first' else 'resolved')
        requester = other if phase == 'delete_after_decision' else 'host'
        for _ in range(2):
            result = await finish(db['battle_outcome_decisions'], requester)
            assert result['status'] == ('inactive' if phase == 'cancel_first' else 'resolved')
        for uid, xp in (('host', 30), ('guest', 5)):
            account = await db.users.find_one({'id': uid})
            if phase == 'delete_after_decision' and uid == role:
                assert account is None
                assert (await db.battle_completions.find_one({'_id': cid}))[role + '_id'] is None
            else:
                assert account['xp'] == (0 if phase == 'cancel_first' else xp)
                if phase != 'cancel_first': assert account['total_plays'] == 1
        assert await db.battle_completions.count_documents({}) == (0 if phase == 'cancel_first' else 1)
    asyncio.run(run())


@pytest.mark.parametrize('ack', ['normal', 'before', 'after'])
def test_durable_room_binding_collision_and_retry(server, ack):
    from battle_room_identity import bind_battle_room
    from pymongo.errors import AutoReconnect
    async def run():
        bindings = server.db.battle_room_bindings
        cid = 'abcdef00-0000-4000-8000-000000000001'
        other = 'abcdef00-0000-4000-8000-000000000002'
        class Interrupted:
            async def insert_one(self, doc):
                if ack == 'before':
                    raise AutoReconnect('synthetic before write')
                await bindings.insert_one(doc)
                raise AutoReconnect('synthetic lost acknowledgment')
        if ack != 'normal':
            with pytest.raises(AutoReconnect):
                await bind_battle_room(Interrupted(), cid)
        result = await bind_battle_room(bindings, cid)
        assert result == {'status': 'bound', 'room_id': 'ABCDEF', 'replayed': ack == 'after'}
        snapshot = await bindings.find_one({'_id': 'ABCDEF'})
        assert (await bind_battle_room(bindings, cid))['replayed'] is True
        assert await bind_battle_room(bindings, other) == {'status': 'collision'}
        assert await bindings.find_one({'_id': 'ABCDEF'}) == snapshot
        assert await bindings.count_documents({}) == 1
        assert await server.db.battle_admissions.count_documents({}) == 0
        assert await server.db.battle_completions.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('gate', ['active', 'stranger', 'missing', 'cancelled', 'deleted', 'pending', 'blocked', 'token_changed', 'corrupt'])
def test_durable_room_resolution_requires_current_membership(server, gate):
    from battle_room_identity import bind_battle_room, resolve_battle_room
    from battle_admission import safety_token_key
    async def run():
        db = server.db
        cid = 'abcdef00-0000-4000-8000-000000000001'
        await bind_battle_room(db.battle_room_bindings, cid)
        await db.users.insert_many([{'id': 'host'}, {'id': 'guest'}])
        await db.battle_admissions.insert_one({'_id': cid, 'version': 1, 'host_id': 'host', 'guest_id': 'guest', 'status': 'admitted'})
        uid = 'stranger' if gate == 'stranger' else 'guest'
        if gate == 'missing':
            await db.battle_admissions.delete_one({'_id': cid})
        elif gate == 'cancelled':
            await db.battle_admissions.update_one({'_id': cid}, {'$set': {'status': 'cancelled'}})
        elif gate == 'deleted':
            await db.users.delete_one({'id': 'host'})
        elif gate == 'pending':
            await db.users.update_one({'id': 'host'}, {'$set': {'account_deletion_pending': True}})
        elif gate == 'blocked':
            await db.users.update_one({'id': 'host'}, {'$set': {'blocked_user_ids': ['guest']}})
        elif gate == 'token_changed':
            await db.users.update_one({'id': 'host'}, {'$set': {'battle_safety_tokens': {safety_token_key('guest'): str(uuid.uuid4())}}})
        elif gate == 'corrupt':
            await db.battle_room_bindings.update_one({'_id': 'ABCDEF'}, {'$set': {'version': True}})
        result = await resolve_battle_room(db.battle_room_bindings, db.battle_admissions, db.users, 'abcdef', uid)
        assert result == ({'status': 'resolved', 'completion_id': cid} if gate == 'active' else {'status': 'unavailable'})
        if gate == 'corrupt':
            assert await bind_battle_room(db.battle_room_bindings, cid) == {'status': 'corrupt_binding'}
        assert await db.battle_completions.count_documents({}) == 0
        assert await db.battle_room_bindings.count_documents({}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('cid', [None, 1, '', 'ABCDEF00-0000-4000-8000-000000000001', 'abcdef00-0000-1000-8000-000000000001'])
def test_durable_room_binding_rejects_noncanonical_identity(server, cid):
    from battle_room_identity import bind_battle_room
    async def run():
        with pytest.raises((ValueError, TypeError)):
            await bind_battle_room(server.db.battle_room_bindings, cid)
        assert await server.db.battle_room_bindings.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('collision', [False, True])
def test_durable_room_binding_concurrent_allocators(server, collision):
    from battle_room_identity import bind_battle_room
    async def run():
        bindings = server.db.battle_room_bindings
        first = 'abcdef00-0000-4000-8000-000000000001'
        second = 'abcdef00-0000-4000-8000-000000000002' if collision else first
        results = await asyncio.gather(*(bind_battle_room(bindings, cid) for cid in [first, second] * 4))
        assert sum(r.get('replayed') is False for r in results) == 1
        assert sum(r['status'] == 'collision' for r in results) == (4 if collision else 0)
        assert await bindings.count_documents({}) == 1
        stored = await bindings.find_one({'_id': 'ABCDEF'})
        assert stored['completion_id'] in (first, second)
        assert set(stored) == {'_id', 'version', 'completion_id'}
    asyncio.run(run())

from test_battle_bound_admission import (
    test_bound_admission_recovers_same_identity,
    test_bound_admission_failures_preserve_identity,
    test_bound_admission_concurrent_start,
)

from test_battle_waiting_room import (
    test_waiting_room_recovery_and_cancellation,
    test_waiting_room_identity_is_not_reassigned,
    test_waiting_cancellation_does_not_retain_deleted_host,
)


@pytest.mark.parametrize('failure', ['none', 'before', 'after'])
def test_http_deletion_redacts_waiting_room_ownership(server, monkeypatch, failure):
    from pymongo.errors import AutoReconnect
    from battle_waiting_room import create_waiting_room
    async def run():
        db = server.db
        password = 'waiting-deletion-test-password'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            registered = await client.post('/api/auth/register', json=payload(password))
            assert registered.status_code == 200
            account = registered.json()
            uid = account['user']['id']
            cid = str(uuid.uuid4())
            other = str(uuid.uuid4())
            assert (await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms, db.users, cid, uid))['status'] == 'waiting'
            await db.battle_waiting_rooms.insert_one({'_id': other, 'version': 1, 'host_id': 'unrelated', 'status': 'waiting'})
            binding = await db.battle_room_bindings.find_one({'completion_id': cid})
            original = server.redact_waiting_host
            interrupted = False
            async def cleanup(rooms, host_id):
                nonlocal interrupted
                if not interrupted and failure != 'none':
                    interrupted = True
                    if failure == 'before': raise AutoReconnect('synthetic before cleanup')
                    await original(rooms, host_id)
                    raise AutoReconnect('synthetic lost cleanup acknowledgment')
                return await original(rooms, host_id)
            monkeypatch.setattr(server, 'redact_waiting_host', cleanup)
            headers = {'Authorization': 'Bearer ' + account['token']}
            async def delete():
                return await client.request('DELETE', '/api/auth/account', headers=headers, json={'password': password})
            if failure != 'none':
                with pytest.raises(AutoReconnect): await delete()
                assert (await db.users.find_one({'id': uid}))['account_deletion_pending'] is True
                assert (await client.post('/api/battle/create', headers=headers)).status_code == 401
            response = await delete()
            assert response.status_code == 200
            assert await db.users.find_one({'id': uid}) is None
            assert await db.battle_waiting_rooms.find_one({'_id': cid}) == {'_id': cid, 'version': 1, 'host_id': None, 'status': 'cancelled'}
            assert (await db.battle_waiting_rooms.find_one({'_id': other}))['host_id'] == 'unrelated'
            assert await db.battle_room_bindings.find_one({'_id': binding['_id']}) == binding
            assert (await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms, db.users, cid, uid))['status'] == 'inactive'
    asyncio.run(run())

from test_battle_waiting_room import test_waiting_cleanup_is_bounded_and_resumes

from test_battle_waiting_room import test_waiting_join_selects_one_durable_pair

from test_battle_room_controller import test_room_controller_reconnect_and_move



@pytest.mark.parametrize('case', ['normal', 'unauthenticated', 'forged_join', 'forged_move',
    'bool_column', 'string_revision', 'pending', 'stranger', 'blocked', 'malformed_code'])
def test_recovery_router_authenticated_boundary(server, case):
    from battle_recovery_routes import recovery_router
    from battle_waiting_room import create_waiting_room
    async def run():
        # Factory is test-mounted only: production server must not expose it yet.
        assert not any('/battle/recovery/' in r.path for r in server.app.routes)
        server.app.include_router(recovery_router(server.db, server.get_active_user, receipt_limit=2, allocation_limit=2, calculate_reward=server.calculate_battle_reward), prefix='/api')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = []
            for role in ('host','guest','stranger'):
                registered = await client.post('/api/auth/register', json=payload('recovery-http-fixture', role+'@example.com'))
                assert registered.status_code == 200
                accounts.append(registered.json())
            host, guest, stranger = accounts
            headers = lambda a: {'Authorization': 'Bearer '+a['token']}
            cid = 'abcdef00-0000-4000-8000-000000000001'
            await create_waiting_room(server.db.battle_room_bindings, server.db.battle_waiting_rooms,
                server.db.users, cid, host['user']['id'])
            path = '/api/battle/recovery/abcdef'
            if case == 'unauthenticated':
                for method, suffix, body in [('GET','',None),('POST','/join',{}),('POST','/moves',{'revision':0,'col':3})]:
                    assert (await client.request(method,path+suffix,json=body)).status_code == 401
                assert await server.db.battle_admissions.count_documents({}) == 0
                return
            if case == 'forged_join':
                assert (await client.post(path+'/join',headers=headers(stranger),json={'user_id':guest['user']['id']})).status_code == 422
                assert await server.db.battle_admissions.count_documents({}) == 0
                return
            assert (await client.post(path+'/join',headers=headers(guest),json={})).status_code == 200
            if case == 'pending':
                await server.db.users.update_one({'id':host['user']['id']},{'$set':{'account_deletion_pending':True}})
            if case == 'blocked':
                await server.db.users.update_one({'id':host['user']['id']},{'$set':{'blocked_user_ids':[guest['user']['id']]}})
            body = {'revision':0,'col':3}
            if case == 'forged_move': body['user_id'] = host['user']['id']
            if case == 'bool_column': body['col'] = True
            if case == 'string_revision': body['revision'] = '0'
            if case == 'malformed_code': path = '/api/battle/recovery/not-a-code'
            actor = stranger if case == 'stranger' else host
            moved = await client.post(path+'/moves',headers=headers(actor),json=body)
            expected = 200 if case == 'normal' else 401 if case == 'pending' else 404 if case in ('stranger','blocked') else 422
            assert moved.status_code == expected
            if case != 'normal':
                assert await server.db.battle_game_states.count_documents({}) == 0
                return
            assert moved.json() == {'status':'persisted'}
            assert (await client.post(path+'/moves',headers=headers(host),json=body)).json() == {'status':'replayed'}
            assert (await client.post(path+'/moves',headers=headers(host),json={'revision':0,'col':2})).status_code == 409
            resumed = await client.get(path,headers=headers(guest))
            assert resumed.status_code == 200
            data = resumed.json()
            assert data['role'] == 'guest' and data['state']['revision'] == 1
            assert data['state']['board'][5][3] == 1
            assert all(identity not in resumed.text for identity in [cid,host['user']['id'],guest['user']['id']])
            assert (await client.get(path,headers=headers(stranger))).status_code == 404
            assert await server.db.battle_completions.count_documents({}) == 0
    asyncio.run(run())


@pytest.mark.parametrize('case', ['normal','forged','stranger','unfinished','unauthenticated',
    'pending','block_before','block_after','lost_response'])
def test_recovery_http_completion_is_private_and_idempotent(server, monkeypatch, case):
    import battle_recovery_routes as routes
    from battle_waiting_room import create_waiting_room
    from pymongo.errors import AutoReconnect
    async def run():
        server.app.include_router(routes.recovery_router(server.db, server.get_active_user,
            receipt_limit=2, allocation_limit=2, calculate_reward=server.calculate_battle_reward), prefix='/api')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = []
            for role in ('host','guest','stranger'):
                r = await client.post('/api/auth/register',json=payload('completion-http-fixture',role+'@example.com'))
                assert r.status_code == 200
                accounts.append(r.json())
            host, guest, stranger = accounts
            headers = lambda a: {'Authorization':'Bearer '+a['token']}
            cid = 'abcdef00-0000-4000-8000-000000000001'
            await create_waiting_room(server.db.battle_room_bindings,server.db.battle_waiting_rooms,server.db.users,cid,host['user']['id'])
            path = '/api/battle/recovery/ABCDEF'
            assert (await client.post(path+'/join',headers=headers(guest),json={})).status_code == 200
            for rev,col in enumerate([0,1,0,1,0,1,0] if case != 'unfinished' else [0]):
                assert (await client.post(path+'/moves',headers=headers(accounts[rev%2]),json={'revision':rev,'col':col})).status_code == 200
            before = [await server.db.users.find_one({'id':a['user']['id']}) for a in accounts]
            if case == 'pending': await server.db.users.update_one({'id':host['user']['id']},{'$set':{'account_deletion_pending':True}})
            if case == 'block_before': await server.db.users.update_one({'id':host['user']['id']},{'$set':{'blocked_user_ids':[guest['user']['id']]}})
            if case == 'lost_response':
                original = routes.finalize_battle
                interrupted = False
                async def finalize(*args, **kwargs):
                    nonlocal interrupted
                    result = await original(*args, **kwargs)
                    if not interrupted:
                        interrupted = True
                        raise AutoReconnect('synthetic response lost after settlement')
                    return result
                monkeypatch.setattr(routes,'finalize_battle',finalize)
                with pytest.raises(AutoReconnect):
                    await client.post(path+'/complete',headers=headers(host),json={})
            actor = stranger if case == 'stranger' else host
            hdr = {} if case == 'unauthenticated' else headers(actor)
            body = {'winner':'host','xp':9999} if case == 'forged' else {}
            response = await client.post(path+'/complete',headers=hdr,json=body)
            expected = 422 if case == 'forged' else 401 if case in ('unauthenticated','pending') else 404 if case in ('stranger','block_before') else 409 if case == 'unfinished' else 200
            assert response.status_code == expected
            if expected != 200:
                assert await server.db.battle_completions.count_documents({}) == 0
                for a,old in zip(accounts,before):
                    assert (await server.db.users.find_one({'id':a['user']['id']}))['xp'] == old['xp']
                return
            assert response.json() == {'status':'resolved'}
            settled = [await server.db.users.find_one({'id':a['user']['id']}) for a in accounts]
            assert settled[0]['xp'] > before[0]['xp']
            assert settled[2] == before[2]
            if case == 'block_after':
                await server.db.users.update_one({'id':host['user']['id']},{'$set':{'blocked_user_ids':[guest['user']['id']]}})
                assert (await client.get(path,headers=headers(host))).status_code == 404
            for _ in range(2):
                replay = await client.post(path+'/complete',headers=headers(guest),json={})
                assert replay.status_code == 200 and replay.json() == {'status':'resolved'}
            for a,old in zip(accounts,settled):
                current = await server.db.users.find_one({'id':a['user']['id']})
                assert current['xp'] == old['xp']
                assert current.get('battle_reward_receipts') == old.get('battle_reward_receipts')
            assert await server.db.battle_completions.count_documents({}) == 1
            assert (await client.post(path+'/complete',headers=headers(stranger),json={})).status_code == 404
    asyncio.run(run())


@pytest.mark.parametrize('case', ['normal', 'stranger', 'forged', 'unauthenticated',
    'pending', 'binding_only', 'claimed', 'admitted', 'lost_response', 'join_wins',
    'claim_interrupted', 'concurrent'])
def test_recovery_http_waiting_cancellation_and_claim_recovery(server, monkeypatch, case):
    import battle_recovery_routes as routes
    import battle_room_identity as identity
    from battle_waiting_room import create_waiting_room
    from pymongo.errors import AutoReconnect
    async def run():
        db = server.db
        assert not any('/battle/recovery/' in r.path for r in server.app.routes)
        server.app.include_router(routes.recovery_router(db, server.get_active_user,
            receipt_limit=2, allocation_limit=2, calculate_reward=server.calculate_battle_reward), prefix='/api')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = []
            for role in ('host', 'guest', 'stranger'):
                response = await client.post('/api/auth/register', json=payload('cancel-http-fixture', role+'@example.com'))
                assert response.status_code == 200
                accounts.append(response.json())
            host, guest, stranger = accounts
            headers = lambda a: {'Authorization': 'Bearer '+a['token']}
            cid = 'abcdef00-0000-4000-8000-000000000001'
            path = '/api/battle/recovery/abcdef'
            if case == 'binding_only':
                await identity.bind_battle_room(db.battle_room_bindings, cid)
            else:
                assert (await create_waiting_room(db.battle_room_bindings, db.battle_waiting_rooms,
                    db.users, cid, host['user']['id']))['status'] == 'waiting'
            async def join(actor=guest):
                return await client.post(path+'/join', headers=headers(actor), json={})
            async def cancel():
                actor = stranger if case in ('stranger', 'binding_only') else host
                hdr = {} if case == 'unauthenticated' else headers(actor)
                body = {'host_id': 'forged-host'} if case == 'forged' else {}
                return await client.post(path+'/cancel', headers=hdr, json=body)
            if case == 'pending':
                await db.users.update_one({'id':host['user']['id']}, {'$set':{'account_deletion_pending':True}})
            if case == 'claimed':
                await db.battle_waiting_rooms.update_one({'_id':cid}, {'$set':{'status':'claimed'}})
            if case == 'admitted':
                assert (await join()).status_code == 200
            if case == 'claim_interrupted':
                original = identity.admit_bound_battle
                interrupted = False
                async def admission(*args, **kwargs):
                    nonlocal interrupted
                    if not interrupted:
                        interrupted = True
                        raise AutoReconnect('synthetic interruption after claim before admission')
                    return await original(*args, **kwargs)
                monkeypatch.setattr(identity, 'admit_bound_battle', admission)
                with pytest.raises(AutoReconnect):
                    await join()
                assert (await db.battle_waiting_rooms.find_one({'_id':cid}))['status'] == 'claimed'
                assert await db.battle_admissions.count_documents({}) == 0
                assert (await cancel()).status_code == 409
                assert (await join()).status_code == 200
                saved = await db.battle_admissions.find_one({'_id':cid})
                assert saved['guest_id'] == guest['user']['id'] and saved['status'] == 'admitted'
                users_before = [await db.users.find_one({'id':a['user']['id']}) for a in accounts]
                assert (await join()).status_code == 200
                assert (await join(stranger)).status_code == 409
                assert await db.battle_admissions.find_one({'_id':cid}) == saved
                assert [await db.users.find_one({'id':a['user']['id']}) for a in accounts] == users_before
                assert await db.battle_completions.count_documents({}) == 0
                return
            if case in ('join_wins', 'lost_response'):
                original = routes.cancel_waiting_room
                intercepted = False
                async def cancellation(*args, **kwargs):
                    nonlocal intercepted
                    if not intercepted:
                        intercepted = True
                        if case == 'join_wins':
                            assert (await join()).status_code == 200
                        else:
                            assert (await original(*args, **kwargs))['status'] == 'cancelled'
                            raise AutoReconnect('synthetic lost cancellation response')
                    return await original(*args, **kwargs)
                monkeypatch.setattr(routes, 'cancel_waiting_room', cancellation)
                if case == 'lost_response':
                    with pytest.raises(AutoReconnect):
                        await cancel()
            if case == 'concurrent':
                cancelled, joined = await asyncio.gather(cancel(), join())
                if cancelled.status_code == 200:
                    assert joined.status_code == 404
                    assert await db.battle_admissions.count_documents({}) == 0
                    assert (await db.battle_waiting_rooms.find_one({'_id':cid}))['status'] == 'cancelled'
                else:
                    assert cancelled.status_code == 409 and joined.status_code == 200
                    assert (await db.battle_waiting_rooms.find_one({'_id':cid}))['status'] == 'claimed'
                    assert (await db.battle_admissions.find_one({'_id':cid}))['status'] == 'admitted'
                assert await db.battle_completions.count_documents({}) == 0
                return
            before = await db.battle_waiting_rooms.find_one({'_id':cid})
            admission_before = await db.battle_admissions.find_one({'_id':cid})
            response = await cancel()
            expected = 404 if case in ('stranger','binding_only') else 422 if case == 'forged' else 401 if case in ('unauthenticated','pending') else 409 if case in ('claimed','admitted','join_wins') else 200
            assert response.status_code == expected
            assert all(value not in response.text for value in [cid]+[a['user']['id'] for a in accounts])
            if expected == 200:
                assert response.json() == {'status':'cancelled'}
                assert (await cancel()).json() == {'status':'cancelled'}
                assert (await join()).status_code == 404
                assert (await create_waiting_room(db.battle_room_bindings,db.battle_waiting_rooms,
                    db.users,cid,host['user']['id'])) == {'status':'cancelled'}
                assert (await db.battle_waiting_rooms.find_one({'_id':cid}))['status'] == 'cancelled'
                assert await db.battle_admissions.count_documents({}) == 0
            elif case == 'join_wins':
                assert (await db.battle_waiting_rooms.find_one({'_id':cid}))['status'] == 'claimed'
                assert (await db.battle_admissions.find_one({'_id':cid}))['status'] == 'admitted'
            else:
                assert await db.battle_waiting_rooms.find_one({'_id':cid}) == before
                assert await db.battle_admissions.find_one({'_id':cid}) == admission_before
            assert await db.battle_game_states.count_documents({}) == 0
            assert await db.battle_completions.count_documents({}) == 0
            assert await db.battle_room_bindings.count_documents({}) == 1
    asyncio.run(run())


@pytest.mark.parametrize('case', ['normal', 'before', 'after', 'concurrent', 'capacity',
    'pending', 'deleted', 'corrupt', 'deletion_race'])
def test_server_owned_game_identity_allocation(server, monkeypatch, case):
    from battle_identity_allocation import allocate_battle_identity
    from pymongo.errors import AutoReconnect
    from uuid import UUID
    async def run():
        users = server.db.users
        await users.insert_many([{'id': uid, 'xp': 0} for uid in ('host', 'other')])
        request_id = 'abcdef00-0000-4000-8000-000000000001'
        second_request = 'abcdef00-0000-4000-8000-000000000002'
        if case == 'pending':
            await users.update_one({'id':'host'}, {'$set':{'account_deletion_pending':True}})
        elif case == 'deleted': await users.delete_one({'id':'host'})
        elif case == 'corrupt':
            await users.update_one({'id':'host'}, {'$set':{'battle_create_requests':{request_id:{'version':True,'completion_id':second_request}}}})
        original = users.update_one
        intercepted = False
        async def update(query, changes, **kwargs):
            nonlocal intercepted
            if not intercepted and 'battle_create_requests' in changes.get('$set', {}):
                intercepted = True
                if case == 'before': raise AutoReconnect('synthetic before allocation')
                if case == 'after':
                    await original(query, changes, **kwargs)
                    raise AutoReconnect('synthetic lost allocation acknowledgment')
                if case == 'deletion_race': await users.delete_one({'id':'host'})
            return await original(query, changes, **kwargs)
        monkeypatch.setattr(users, 'update_one', update)
        async def allocate(key=request_id, uid='host'):
            return await allocate_battle_identity(users, uid, key, allocation_limit=1)
        if case in ('before','after'):
            with pytest.raises(AutoReconnect): await allocate()
        if case == 'capacity':
            results = await asyncio.gather(allocate(), allocate(second_request))
            assert sorted(r['status'] for r in results) == ['allocated', 'capacity']
            winner = request_id if results[0]['status'] == 'allocated' else second_request
            saved = await users.find_one({'id':'host'})
            assert len(saved['battle_create_requests']) == 1
            assert (await allocate(winner))['replayed'] is True
            assert await users.find_one({'id':'host'}) == saved
            return
        if case == 'concurrent':
            results = await asyncio.gather(*[allocate() for _ in range(8)])
            assert len({r['completion_id'] for r in results}) == 1
            assert sum(r['replayed'] is False for r in results) == 1
        result = await allocate()
        if case in ('pending','deleted','deletion_race','corrupt'):
            assert result == {'status':'corrupt_allocations' if case == 'corrupt' else 'inactive'}
            return
        assert result['status'] == 'allocated'
        cid = result['completion_id']
        assert UUID(cid).version == 4 and cid not in (request_id, second_request)
        if case == 'after': assert result['replayed'] is True
        saved = await users.find_one({'id':'host'})
        assert saved['battle_create_requests'] == {request_id:{'version':1,'completion_id':cid}}
        assert await allocate() == {'status':'allocated','completion_id':cid,'replayed':True}
        assert await allocate(second_request) == {'status':'capacity'}
        assert await users.find_one({'id':'host'}) == saved
        other = await allocate(uid='other')
        assert other['completion_id'] != cid
        assert await server.db.battle_waiting_rooms.count_documents({}) == 0
        assert await server.db.battle_admissions.count_documents({}) == 0
        assert await server.db.battle_completions.count_documents({}) == 0
        await users.delete_one({'id':'host'})
        assert await allocate() == {'status':'inactive'}
        assert await users.find_one({'id':'host'}) is None
    asyncio.run(run())


@pytest.mark.parametrize('case', ['normal', 'forged', 'invalid_key', 'unauthenticated',
    'pending', 'binding_lost', 'room_lost', 'claimed', 'cancelled'])
def test_recovery_http_create_retry_and_private_journal(server, monkeypatch, case):
    import battle_recovery_routes as routes
    import battle_waiting_room as waiting
    from pymongo.errors import AutoReconnect
    async def run():
        db = server.db
        server.app.include_router(routes.recovery_router(db, server.get_active_user,
            receipt_limit=2, allocation_limit=1, calculate_reward=server.calculate_battle_reward), prefix='/api')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url='http://test') as client:
            accounts = []
            for role in ('host', 'guest'):
                r = await client.post('/api/auth/register',json=payload('create-http-password',role+'@example.com'))
                assert r.status_code == 200
                accounts.append(r.json())
            host, guest = accounts
            headers = lambda a: {'Authorization':'Bearer '+a['token']}
            key = 'abcdef00-0000-4000-8000-000000000001'
            body = {'request_id': key}
            if case == 'forged': body['completion_id'] = key
            if case == 'invalid_key': body['request_id'] = 'not-a-uuid'
            if case == 'pending': await db.users.update_one({'id':host['user']['id']},{'$set':{'account_deletion_pending':True}})
            async def create(data=body):
                return await client.post('/api/battle/recovery/create',json=data,
                    headers={} if case == 'unauthenticated' else headers(host))
            if case in ('binding_lost','room_lost'):
                module = waiting if case == 'binding_lost' else routes
                name = 'bind_battle_room' if case == 'binding_lost' else 'create_waiting_room'
                original = getattr(module,name)
                interrupted = False
                async def interrupt(*args,**kwargs):
                    nonlocal interrupted
                    result = await original(*args,**kwargs)
                    if not interrupted:
                        interrupted = True
                        raise AutoReconnect('synthetic lost create acknowledgment')
                    return result
                monkeypatch.setattr(module,name,interrupt)
                with pytest.raises(AutoReconnect): await create()
            response = await create()
            expected = 422 if case in ('forged','invalid_key') else 401 if case in ('unauthenticated','pending') else 200
            assert response.status_code == expected
            if expected != 200:
                assert await db.battle_room_bindings.count_documents({}) == 0
                assert 'battle_create_requests' not in (await db.users.find_one({'id':host['user']['id']}))
                return
            code = response.json()['room_id']
            saved = await db.users.find_one({'id':host['user']['id']})
            cid = saved['battle_create_requests'][key]['completion_id']
            assert response.json() == {'status':'waiting','room_id':code}
            assert (await create()).json() == response.json()
            assert (await create({'request_id':str(uuid.uuid4())})).status_code == 409
            if case == 'claimed':
                assert (await client.post('/api/battle/recovery/'+code+'/join',headers=headers(guest),json={})).status_code == 200
                assert (await create()).json() == {'status':'claimed','room_id':code}
            if case == 'cancelled':
                assert (await client.post('/api/battle/recovery/'+code+'/cancel',headers=headers(host),json={})).status_code == 200
                assert (await create()).status_code == 409
            # Exercise both owner and other-player responses with real journal data.
            responses = [response, await client.get('/api/auth/me',headers=headers(host)),
                await client.post('/api/auth/login',json={'email':'host@example.com','password':'create-http-password','accepted_terms':True}),
                await client.get('/api/games/leaderboard'),
                await client.post('/api/friends/add',headers=headers(guest),json={'email':'host@example.com'}),
                await client.get('/api/friends',headers=headers(guest))]
            for r in responses:
                assert r.status_code == 200
                assert all(private not in r.text for private in (key,cid,'battle_create_requests','completion_id'))
            assert await db.battle_room_bindings.count_documents({}) == 1
            assert await db.battle_waiting_rooms.count_documents({}) == 1
            deleted = await client.request('DELETE','/api/auth/account',headers=headers(host),json={'password':'create-http-password'})
            assert deleted.status_code == 200
            assert await db.users.find_one({'id':host['user']['id']}) is None
            assert (await create()).status_code == 401
    asyncio.run(run())


@pytest.mark.parametrize('case', ['waiting','claimed','cancelled','guest','stranger',
    'unauthenticated','pending','deleted','deletion_race','cancel_race'])
def test_recovery_http_host_waiting_reconnect(server, monkeypatch, case):
    from battle_recovery_routes import recovery_router
    async def run():
        db = server.db
        server.app.include_router(recovery_router(db, server.get_active_user,
            receipt_limit=2, allocation_limit=1, calculate_reward=server.calculate_battle_reward), prefix='/api')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
            accounts = []
            for role in ('host','guest','stranger'):
                r = await client.post('/api/auth/register',json=payload('waiting-reconnect-fixture',role+'@example.com'))
                assert r.status_code == 200
                accounts.append(r.json())
            host, guest, stranger = accounts
            headers = lambda a: {'Authorization':'Bearer '+a['token']}
            created = await client.post('/api/battle/recovery/create',headers=headers(host),json={'request_id':str(uuid.uuid4())})
            assert created.status_code == 200
            code = created.json()['room_id']
            path = '/api/battle/recovery/'+code
            if case in ('claimed','guest'):
                assert (await client.post(path+'/join',headers=headers(guest),json={})).status_code == 200
            if case == 'cancelled':
                assert (await client.post(path+'/cancel',headers=headers(host),json={})).status_code == 200
            if case == 'pending': await db.users.update_one({'id':host['user']['id']},{'$set':{'account_deletion_pending':True}})
            if case == 'deleted': await db.users.delete_one({'id':host['user']['id']})
            if case in ('deletion_race','cancel_race'):
                import battle_recovery_routes as routes
                original = routes.read_owned_waiting_room
                interrupted = False
                class Rooms:
                    def __init__(self, collection): self.collection = collection
                    async def find_one(self, *args, **kwargs):
                        nonlocal interrupted
                        room = await self.collection.find_one(*args,**kwargs)
                        if not interrupted:
                            interrupted = True
                            if case == 'deletion_race':
                                await db.users.update_one({'id':host['user']['id']},{'$set':{'account_deletion_pending':True}})
                            else:
                                await self.collection.update_one({'_id':room['_id']},{'$set':{'status':'cancelled'}})
                        return room
                async def read(bindings, rooms, users, code, uid):
                    return await original(bindings, Rooms(rooms), users, code, uid)
                monkeypatch.setattr(routes,'read_owned_waiting_room',read)
            actor = guest if case == 'guest' else stranger if case == 'stranger' else host
            response = await client.get(path+'/waiting',headers={} if case == 'unauthenticated' else headers(actor))
            expected = 200 if case in ('waiting','claimed','cancelled') else 401 if case in ('unauthenticated','pending','deleted') else 404
            assert response.status_code == expected
            if expected == 200:
                assert response.json() == {'status':case,'room_id':code}
                assert (await client.get(path+'/waiting',headers=headers(host))).json() == response.json()
            assert all(a['user']['id'] not in response.text for a in accounts)
            assert await db.battle_waiting_rooms.count_documents({}) == 1
            assert await db.battle_room_bindings.count_documents({}) == 1
            assert await db.battle_game_states.count_documents({}) == 0
            assert await db.battle_completions.count_documents({}) == 0
            if case in ('deletion_race','cancel_race'):
                assert interrupted
            if case == 'cancel_race':
                assert (await client.get(path+'/waiting',headers=headers(host))).json() == {'status':'cancelled','room_id':code}
    asyncio.run(run())


@pytest.mark.parametrize('case', ['normal','concurrent','guest_wins','not_ended','stranger',
    'unauthenticated','forged','pending','deleted','blocked','unblocked','capacity',
    'collision','corrupt','journal_ack','consent_ack','admission_ack','block_before_admit',
    'block_after_insert','delete_after_insert'])
def test_recovery_http_durable_rematch_consent(server, monkeypatch, case):
    import battle_recovery_routes as routes
    import battle_rematch as rematch
    from battle_admission import safety_token_key
    from pymongo.errors import AutoReconnect
    async def run():
        db = server.db
        limit = 1 if case == 'capacity' else 3
        server.app.include_router(routes.recovery_router(db, server.get_active_user,
            receipt_limit=limit, allocation_limit=1, calculate_reward=server.calculate_battle_reward), prefix='/api')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
            accounts = []
            for role in ('host','guest') + (('stranger',) if case == 'stranger' else ()):
                r = await client.post('/api/auth/register',json=payload('rematch-consent-fixture',role+'@example.com'))
                assert r.status_code == 200
                accounts.append(r.json())
            host, guest = accounts[:2]
            hid, gid = host['user']['id'], guest['user']['id']
            headers = lambda a: {'Authorization':'Bearer '+a['token']}
            created = await client.post('/api/battle/recovery/create',headers=headers(host),json={'request_id':str(uuid.uuid4())})
            assert created.status_code == 200
            code = created.json()['room_id']
            path = '/api/battle/recovery/'+code
            assert (await client.post(path+'/join',headers=headers(guest),json={})).status_code == 200
            cid = (await db.battle_room_bindings.find_one({'_id':code}))['completion_id']
            moves = [0,1,0,1,2,1,2,1] if case == 'guest_wins' else [0,1,0,1,0,1,0]
            if case != 'not_ended':
                for revision, col in enumerate(moves):
                    response = await client.post(path+'/moves',json={'revision':revision,'col':col},
                        headers=headers(host if revision % 2 == 0 else guest))
                    assert response.status_code == 200
            async def request(actor=host, body=None):
                return await client.post(path+'/rematch',json={} if body is None else body,
                    headers={} if actor is None else headers(actor))
            interrupted = False
            async def change_safety():
                await db.users.update_one({'id':hid},{'$set':{
                    'battle_safety_tokens.'+safety_token_key(gid):str(uuid.uuid4())}})
            if case in ('journal_ack','consent_ack'):
                original = routes.request_rematch
                class Rematches:
                    def __init__(self, collection): self.collection = collection
                    def __getattr__(self,name): return getattr(self.collection,name)
                    async def insert_one(self,*args,**kwargs):
                        nonlocal interrupted
                        result = await self.collection.insert_one(*args,**kwargs)
                        if case == 'journal_ack' and not interrupted:
                            interrupted = True
                            raise AutoReconnect('synthetic rematch insert acknowledgment loss')
                        return result
                    async def update_one(self,*args,**kwargs):
                        nonlocal interrupted
                        result = await self.collection.update_one(*args,**kwargs)
                        if case == 'consent_ack' and not interrupted:
                            interrupted = True
                            raise AutoReconnect('synthetic consent acknowledgment loss')
                        return result
                async def inject(bindings,journals,*args,**kwargs):
                    return await original(bindings,Rematches(journals),*args,**kwargs)
                monkeypatch.setattr(routes,'request_rematch',inject)
                with pytest.raises(AutoReconnect): await request()
            if case == 'collision':
                fixed = uuid.UUID(cid[:8]+'-0000-4000-8000-000000000099')
                monkeypatch.setattr(rematch.uuid,'uuid4',lambda:fixed)
            if case in ('not_ended','stranger','unauthenticated','forged'):
                actor = accounts[-1] if case == 'stranger' else None if case == 'unauthenticated' else host
                response = await request(actor, {'completion_id':cid} if case == 'forged' else None)
                assert response.status_code == {'not_ended':409,'stranger':404,'unauthenticated':401,'forged':422}[case]
                assert await db.battle_rematches.count_documents({}) == 0
                return
            if case == 'concurrent':
                responses = await asyncio.gather(*[request(actor) for actor in [host,guest]*4])
                assert all(r.status_code == 200 for r in responses)
            else:
                assert (await request()).json() == {'status':'waiting'}
                assert (await request()).json() == {'status':'waiting'}
                # One player cannot start a successor or consume reward capacity.
                assert await db.battle_admissions.count_documents({}) == 1
                assert await db.battle_room_bindings.count_documents({}) == 1
            proposal = await db.battle_rematches.find_one({'_id':cid})
            successor = proposal['completion_id']
            assert successor != cid and uuid.UUID(successor).version == 4
            assert set(proposal) == {'_id','version','completion_id','host_consent','guest_consent'}
            if case == 'pending': await db.users.update_one({'id':hid},{'$set':{'account_deletion_pending':True}})
            if case == 'deleted':
                response = await client.request('DELETE','/api/auth/account',headers=headers(host),json={'password':'rematch-consent-fixture'})
                assert response.status_code == 200
            if case == 'blocked': await db.users.update_one({'id':hid},{'$set':{'blocked_user_ids':[gid]}})
            if case == 'unblocked': await change_safety()
            if case == 'corrupt': await db.battle_rematches.update_one({'_id':cid},{'$set':{'guest_consent':1}})
            if case in ('admission_ack','block_before_admit','block_after_insert','delete_after_insert'):
                original = rematch.admit_bound_battle
                class Admissions:
                    def __init__(self, collection): self.collection = collection
                    def __getattr__(self,name): return getattr(self.collection,name)
                    async def insert_one(self,*args,**kwargs):
                        nonlocal interrupted
                        result = await self.collection.insert_one(*args,**kwargs)
                        if not interrupted:
                            interrupted = True
                            if case == 'delete_after_insert': await db.users.delete_one({'id':hid})
                            else: await change_safety()
                        return result
                async def interrupt(bindings, admissions, *args, **kwargs):
                    nonlocal interrupted
                    if case == 'block_before_admit' and not interrupted:
                        interrupted = True
                        await change_safety()
                    if case in ('block_after_insert','delete_after_insert'): admissions = Admissions(admissions)
                    result = await original(bindings, admissions, *args, **kwargs)
                    if case == 'admission_ack' and not interrupted:
                        interrupted = True
                        raise AutoReconnect('synthetic admitted rematch acknowledgment loss')
                    return result
                monkeypatch.setattr(rematch,'admit_bound_battle',interrupt)
                if case == 'admission_ack':
                    with pytest.raises(AutoReconnect): await request(guest)
            response = await request(guest)
            expected = 404 if case in ('pending','deleted','blocked','unblocked','block_before_admit','block_after_insert','delete_after_insert') else 409 if case in ('capacity','collision') else 503 if case == 'corrupt' else 200
            assert response.status_code == expected, response.text
            again = await request(guest)
            assert again.status_code == expected and again.json() == response.json()
            assert (await db.battle_rematches.find_one({'_id':cid}))['completion_id'] == successor
            assert await db.battle_rematches.count_documents({}) == 1
            assert await db.battle_completions.count_documents({}) == 0
            assert await db.battle_game_states.count_documents({}) == 1
            assert all(private not in response.text for private in (cid,successor,hid,gid,'consent','safety_token'))
            if case in ('journal_ack','consent_ack','admission_ack','block_before_admit','block_after_insert','delete_after_insert'):
                assert interrupted
            if expected == 200:
                newcode = response.json()['room_id']
                assert newcode != code and response.json()['status'] == 'admitted'
                assert await db.battle_admissions.count_documents({}) == 2
                new = await db.battle_admissions.find_one({'_id':successor})
                assert new['host_id'] == (gid if case == 'guest_wins' else hid)
                for account in (host,guest):
                    read = await client.get('/api/battle/recovery/'+newcode,headers=headers(account))
                    assert read.status_code == 200 and read.json()['state']['revision'] == 0
                    saved = await db.users.find_one({'id':account['user']['id']})
                    assert set(saved['battle_reward_receipts']) == {cid,successor}
                starter = guest if case == 'guest_wins' else host
                other = host if case == 'guest_wins' else guest
                moved = await client.post('/api/battle/recovery/'+newcode+'/moves',
                    headers=headers(other),json={'revision':0,'col':0})
                assert moved.status_code == 409
                moved = await client.post('/api/battle/recovery/'+newcode+'/moves',
                    headers=headers(starter),json={'revision':0,'col':0})
                assert moved.status_code == 200
                # Settling the previous match does not grant a second rematch,
                # reset successor history, or mistake its reservation for XP.
                settled = await client.post(path+'/complete',headers=headers(host),json={})
                assert settled.status_code == 200
                before = [await db.users.find_one({'id':uid}) for uid in (hid,gid)]
                assert (await request(guest)).json() == response.json()
                assert (await client.post(path+'/complete',headers=headers(guest),json={})).status_code == 200
                assert [await db.users.find_one({'id':uid}) for uid in (hid,gid)] == before
                assert (await db.battle_game_states.find_one({'_id':successor}))['moves'] == [0]
            if case in ('block_after_insert','delete_after_insert'):
                new = await db.battle_admissions.find_one({'_id':successor})
                assert new['status'] == 'cancelled'
                if case == 'delete_after_insert': assert new['host_id'] is None
                read = await client.get('/api/battle/recovery/'+successor.replace('-','')[:6],headers=headers(guest))
                assert read.status_code == 404
    asyncio.run(run())


@pytest.mark.parametrize('case', ['waiting','cancelled','ended','playing','stranger','missing','corrupt','pending'])
def test_recovery_create_request_retirement_proof(server, case):
    from battle_recovery_routes import recovery_router
    async def run():
        db=server.db
        server.app.include_router(recovery_router(db,server.get_active_user,receipt_limit=3,
            allocation_limit=3,calculate_reward=server.calculate_battle_reward),prefix='/api')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
            people=[]
            for role in ('host','guest'):
                r=await client.post('/api/auth/register',json=payload('retirement-fixture',role+'@example.com'))
                assert r.status_code==200
                people.append(r.json())
            host,guest=people
            headers=lambda p:{'Authorization':'Bearer '+p['token']}
            key=str(uuid.uuid4())
            created=await client.post('/api/battle/recovery/create',headers=headers(host),json={'request_id':key})
            assert created.status_code==200
            code=created.json()['room_id'];path='/api/battle/recovery/'+code
            if case=='cancelled': assert (await client.post(path+'/cancel',headers=headers(host),json={})).status_code==200
            if case in ('ended','playing'):
                assert (await client.post(path+'/join',headers=headers(guest),json={})).status_code==200
                for revision,col in enumerate([0,1,0,1,0,1,0] if case=='ended' else [0]):
                    r=await client.post(path+'/moves',headers=headers(host if revision%2==0 else guest),json={'revision':revision,'col':col})
                    assert r.status_code==200
            if case=='corrupt': await db.users.update_one({'id':host['user']['id']},{'$set':{'battle_create_requests':{key:{'version':True,'completion_id':key}}}})
            if case=='pending': await db.users.update_one({'id':host['user']['id']},{'$set':{'account_deletion_pending':True}})
            before=await db.users.find_one({'id':host['user']['id']})
            r=await client.get('/api/battle/recovery/requests/'+(str(uuid.uuid4()) if case=='missing' else key),headers=headers(guest if case=='stranger' else host))
            expected=404 if case in ('stranger','missing') else 503 if case=='corrupt' else 401 if case=='pending' else 200
            assert r.status_code==expected,r.text
            if expected==200: assert r.json()=={'status':'retirable' if case in ('ended','cancelled') else 'pending'}
            assert key not in r.text and host['user']['id'] not in r.text
            assert await db.users.find_one({'id':host['user']['id']})==before
            assert await db.battle_completions.count_documents({})==0
    asyncio.run(run())

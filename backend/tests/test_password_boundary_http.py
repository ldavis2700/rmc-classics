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

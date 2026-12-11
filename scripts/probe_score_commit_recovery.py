"""Manual synthetic diagnostic, not release acceptance or a production repair.

Run: python -m pytest -q -s scripts/probe_score_commit_recovery.py
Reuses the isolated in-memory fixture: no .env, live records or provider calls.
A passing probe means observation completed, NOT that replay is safe. Do not
add unsafe observed outcomes as permanent acceptance requirements.
"""
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "tests"))
import httpx
import pytest
from test_password_boundary_http import server, payload


@pytest.mark.parametrize("failure", ["before_event", "after_event", "none"])
def test_observe_score_commit_recovery(server, monkeypatch, failure):
    async def run():
        await server.startup()
        monkeypatch.setattr(server, "get_todays_challenge", lambda: {"type": "plays", "goal": 999})
        transport = httpx.ASGITransport(app=server.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/api/auth/register", json=payload("synthetic-score-probe"))
            assert response.status_code == 200
            account = response.json()
            uid = account["user"]["id"]
            headers = {"Authorization": "Bearer " + account["token"]}
            args = {"headers": headers, "json": {"game_id": "chess", "won": False, "score": 1}}
            original_db = server.db
            events = original_db.game_events
            injected = False

            async def insert(document, *a, **kw):
                nonlocal injected
                if injected or failure == "none":
                    return await events.insert_one(document, *a, **kw)
                injected = True
                if failure == "after_event":
                    await events.insert_one(document, *a, **kw)
                raise RuntimeError("Synthetic event storage interruption")

            class Events:
                insert_one = staticmethod(insert)
                def __getattr__(self, name):
                    return getattr(events, name)

            class Database:
                game_events = Events()
                def __getattr__(self, name):
                    return getattr(original_db, name)

            monkeypatch.setattr(server, "db", Database())

            async def snapshot():
                refreshed = await client.get("/api/auth/me", headers=headers)
                assert refreshed.status_code == 200
                user = refreshed.json()["user"]
                return {"plays": user.get("total_plays", 0), "xp": user.get("xp", 0),
                        "events": await events.count_documents({"user_id": uid})}

            before = await snapshot()
            first = await client.post("/api/games/submit", **args)
            after_failure = await snapshot()
            # Repeated reads must be safe even when the first write's reply failed.
            assert await snapshot() == after_failure
            assert injected == (failure != "none")
            # Deliberate synthetic replay to measure risk, never a client retry rule.
            replay = await client.post("/api/games/submit", **args)
            after_replay = await snapshot()
            print(json.dumps({"failure": failure, "first_status": first.status_code,
                              "before": before, "after_first_and_refresh": after_failure,
                              "replay_status": replay.status_code, "after_replay": after_replay}))
    asyncio.run(run())

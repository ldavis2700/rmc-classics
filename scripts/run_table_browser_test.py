"""Run the production browser bundle against a real API and disposable local DB.

Only a loopback MongoDB test server is accepted. This script creates a fresh
database, supplies an isolated signing secret, and drops only that database.
No production credentials, store calls or external application are used.
"""
import os
import importlib.util
import json
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, build_opener
import uuid

from pymongo import MongoClient
from pymongo.uri_parser import parse_uri

from browser_acceptance import Acceptance

ROOT = Path(__file__).resolve().parents[1]


def main():
    mongo_url = os.environ.get("RMC_TEST_MONGO_URL", "")
    if not mongo_url.startswith("mongodb://"):
        raise SystemExit("Supply RMC_TEST_MONGO_URL for a disposable loopback MongoDB server")
    hosts = parse_uri(mongo_url)["nodelist"]
    if not hosts or any(host not in {"127.0.0.1", "localhost", "::1"} for host, _ in hosts):
        raise SystemExit("Refusing non-loopback MongoDB; this runner is test-only")
    if not (ROOT / "frontend/build/index.html").is_file():
        raise SystemExit("Build frontend first with REACT_APP_BACKEND_URL unset")
    acceptance = Acceptance(ROOT, os.environ)
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    db_name = "rmc_browser_test_" + uuid.uuid4().hex
    assert db_name not in client.list_database_names()
    # Synthetic pre-existing records must survive API startup and game activity.
    preserved = {
        "users": {"_id": "preserve-user", "id": "preserve-user",
                  "name": "Preservation Fixture",
                  "email": "release-preservation@example.com", "password_hash": "fixture-only",
                  "xp": 500, "total_plays": 20, "total_wins": 12, "freezes_available": 7,
                  "stats": {"dominoes": {"plays": 8, "wins": 3},
                            "chess": {"plays": 12, "wins": 9}}},
        "game_events": {"_id": "preserve-progress", "user_id": "preserve-user", "score": 3},
        "iap_events": {"_id": "preserve-purchase", "event_id": "preserve-purchase",
                       "user_id": "preserve-user", "product_id": "rmc.freeze.pack5"},
    }
    for collection, record in preserved.items():
        client[db_name][collection].insert_one(record)
    # Reserve a loopback port and pass the bound socket to uvicorn; no port race.
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    process = None
    with tempfile.TemporaryDirectory(prefix="rmc-browser-") as temp:
        server_file = Path(temp) / "server.py"
        server_file.write_text('''import os, sys
from pathlib import Path
import uvicorn
sys.path.insert(0, os.environ["RMC_TEST_SOURCE_ROOT"])
from backend.server import app
from starlette.staticfiles import StaticFiles
from starlette.responses import FileResponse
from starlette.exceptions import HTTPException
build = Path(os.environ["RMC_TEST_SOURCE_ROOT"]) / "frontend/build"
class SPA(StaticFiles):
    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            # Unknown socket paths must fail the handshake, not enter HTTP static serving.
            await send({"type": "websocket.close", "code": 1008})
            return
        await super().__call__(scope, receive, send)

    async def get_response(self, path, scope):
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or path.startswith("api/"):
                raise
            return FileResponse(build / "index.html")
app.mount("/", SPA(directory=build, html=True))
uvicorn.run(app, fd=int(os.environ["RMC_TEST_LISTENER"]), ws="wsproto", log_level="warning")
''')
        # Do not inherit payment credentials or production API/DB settings.
        env = {key: value for key, value in os.environ.items()
               if not any(part in key.upper() for part in
                          ("REVENUECAT", "JWT", "MONGO", "DB_NAME", "BACKEND_URL", "ADMIN_"))}
        env.update(MONGO_URL=mongo_url, DB_NAME=db_name,
                   JWT_SECRET=secrets.token_urlsafe(48),
                   PYTHON_DOTENV_DISABLED="1",
                   RMC_TEST_SOURCE_ROOT=str(ROOT), RMC_TEST_LISTENER=str(listener.fileno()),
                   RMC_BROWSER_TEST_URL=f"http://127.0.0.1:{port}")
        acceptance.env = env
        try:
            process = subprocess.Popen([sys.executable, str(server_file)], env=env,
                                       cwd=ROOT, pass_fds=(listener.fileno(),))
            listener.close()
            opener = build_opener(ProxyHandler({}))
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Disposable API stopped before browser test")
                try:
                    with opener.open(env["RMC_BROWSER_TEST_URL"], timeout=0.5) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Disposable API did not become ready")
            spec = importlib.util.spec_from_file_location('release_identity', ROOT / 'backend/release_identity.py')
            identity = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(identity)
            with opener.open(env["RMC_BROWSER_TEST_URL"] + '/api/release', timeout=5) as response:
                actual = json.load(response)
            assert actual == {'app': 'RMC CLASSICS', 'scope': 'source-fingerprint-only',
                              'backend_source_sha256': identity.backend_source_fingerprint()}
            print("PASS: running API source fingerprint matches candidate backend", flush=True)
            from verify_frontend_release import verify, MAX_BYTES
            manifest = json.loads((ROOT / 'frontend/build/rmc-release.json').read_text())
            # Exercise the release verifier over actual disposable HTTP responses.
            # Its public origin remains HTTPS-only; this adapter is test-runner-only.
            def get_test_asset(url):
                prefix = 'https://rmcclassics.com/'
                assert url.startswith(prefix)
                with opener.open(env['RMC_BROWSER_TEST_URL'] + '/' + url[len(prefix):], timeout=5) as response:
                    return response.read(MAX_BYTES + 1)
            result = verify('https://rmcclassics.com', manifest, get_test_asset)
            print(f"PASS: deployed frontend bytes match {result['verified_files']} candidate HTML/JS/CSS assets", flush=True)
            # Full Spades matches: test-only CPU timer acceleration, real legal UI actions/API.
            acceptance.run("verify-computer-spades-browser.cjs", 150)
            # Legal computer Dominoes games exercise delayed saves across reset/exit.
            acceptance.run("verify-computer-dominoes-browser.cjs", 120)
            # Ludo board visibility and CPU lifecycle use legal UI moves and real clocks.
            acceptance.run("verify-scrabble-browser.cjs", 120)
            acceptance.run("verify-ludo-browser.cjs", 180)
            # Snakes uses actual CPU timers and UI actions, with a bounded smoke stage.
            acceptance.run("verify-snakes-browser.cjs", 120)
            # Actual Matter.js lifecycle smoke; resource observers do not change physics/timing.
            acceptance.run("verify-jenga-browser.cjs", 180)
            # Focused signed-in score cases have a separate two-minute ceiling.
            acceptance.run("verify-crazy8-browser.cjs", 120)
            # Full legal game/lifecycle cases include real CPU delays; retain a bounded
            # eight-minute ceiling as the suite now exceeds the former five minutes.
            acceptance.run("verify-table-browser.cjs", 480)
            if os.environ.get("RMC_NATIVE_LOGIN_RECEIPT"):
                subprocess.run(["node", "scripts/verify-native-login-browser.cjs"],
                               cwd=ROOT, env=env, check=True, timeout=120)
            for collection, record in preserved.items():
                assert client[db_name][collection].find_one({"_id": record["_id"]}) == record
            print("PASS: existing account, progress and purchase records preserved", flush=True)
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            listener.close()
            client.drop_database(db_name)
            assert db_name not in client.list_database_names()
            client.close()
            print("PASS: disposable browser database removed; production data untouched", flush=True)

    acceptance.finish()


if __name__ == "__main__":
    main()





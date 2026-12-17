"""Staged React recovery flow over real loopback HTTP; never production-mounted."""
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

import pytest
import uvicorn
from starlette.staticfiles import StaticFiles

from test_password_boundary_http import server as memory_server
from test_account_deletion_mongo_http import server as mongo_server


@pytest.mark.parametrize('database', ['memory_server', 'mongo_server'])
def test_staged_recovery_browser_http(request, database, tmp_path):
    server = request.getfixturevalue(database)
    from battle_recovery_routes import recovery_router
    root = Path(__file__).resolve().parents[2]
    # Browser children receive tools/cache locations, never provider credentials.
    allowed = ('PATH', 'HOME', 'LANG', 'TMPDIR', 'LD_LIBRARY_PATH',
               'CODEX_PRIMARY_RUNTIME_NODE_MODULES', 'PLAYWRIGHT_BROWSERS_PATH',
               'RMC_PLAYWRIGHT_MODULE', 'RMC_ESBUILD_MODULE', 'RMC_CHROMIUM_EXECUTABLE')
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env['RMC_RECOVERY_FIXTURE_DIR'] = str(tmp_path)
    subprocess.run(['node', 'scripts/verify-recovery-browser.cjs', '--build'],
                   cwd=root, env=env, check=True, timeout=30)
    server.app.include_router(recovery_router(server.db, server.get_active_user,
        receipt_limit=8, allocation_limit=8,
        calculate_reward=server.calculate_battle_reward), prefix='/api')
    server.app.mount('/', StaticFiles(directory=tmp_path, html=True))
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    env['RMC_BROWSER_TEST_URL'] = 'http://127.0.0.1:' + str(listener.getsockname()[1])
    runtime = uvicorn.Server(uvicorn.Config(server.app, log_level='error', access_log=False))
    worker = threading.Thread(target=lambda: runtime.run(sockets=[listener]), daemon=True)
    try:
        worker.start()
        deadline = time.monotonic() + 10
        while not runtime.started and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(.05)
        assert runtime.started, 'Disposable API did not start'
        subprocess.run(['node', 'scripts/verify-recovery-browser.cjs'], cwd=root,
                       env=env, check=True, timeout=90)
    finally:
        runtime.should_exit = True
        worker.join(timeout=10)
        listener.close()
        assert not worker.is_alive(), 'Disposable API did not stop'

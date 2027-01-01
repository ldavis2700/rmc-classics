"""Exercise the exact generated browser-server SPA against Starlette's ASGI client."""
import ast
from pathlib import Path
import tempfile
import unittest

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse
from starlette.routing import WebSocketRoute, Mount
from starlette.staticfiles import StaticFiles
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect


class BrowserSPATransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        build = Path(self.temp.name)
        (build / "index.html").write_text("SPA fixture")
        (build / "asset.txt").write_text("static fixture")
        runner = Path(__file__).resolve().parents[1] / "scripts/run_table_browser_test.py"
        tree = ast.parse(runner.read_text())
        # Read the generated child-server source without starting MongoDB or the browser.
        sources = [node.value for node in ast.walk(tree)
                   if isinstance(node, ast.Constant) and isinstance(node.value, str)
                   and "class SPA(StaticFiles):" in node.value]
        self.assertEqual(len(sources), 1)
        spa = next(node for node in ast.parse(sources[0]).body
                   if isinstance(node, ast.ClassDef) and node.name == "SPA")
        namespace = dict(StaticFiles=StaticFiles, FileResponse=FileResponse,
                         HTTPException=HTTPException, build=build)
        exec(compile(ast.Module(body=[spa], type_ignores=[]), str(runner), "exec"), namespace)

        async def known_socket(socket):
            await socket.accept()
            await socket.send_text("ready")
            await socket.close()

        self.client = TestClient(Starlette(routes=[
            WebSocketRoute("/api/ws/known", known_socket),
            Mount("/", app=namespace["SPA"](directory=build, html=True)),
        ]))
        self.addCleanup(self.client.close)

    def test_unknown_sockets_close_without_http_assertion(self):
        for path in ("/api/ws/disposable-recovery-unavailable", "/missing", "/"):
            with self.subTest(path=path):
                with self.assertRaises(WebSocketDisconnect) as error:
                    with self.client.websocket_connect(path):
                        self.fail("Unknown socket was accepted")
                self.assertEqual(error.exception.code, 1008)

    def test_known_socket_still_connects(self):
        with self.client.websocket_connect("/api/ws/known") as socket:
            self.assertEqual(socket.receive_text(), "ready")

    def test_http_static_and_spa_routes_still_work(self):
        for path, expected in (("/", "SPA fixture"), ("/battle/example", "SPA fixture"),
                               ("/asset.txt", "static fixture")):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.text, expected)

    def test_missing_api_is_not_spa_html(self):
        response = self.client.get("/api/missing")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("SPA fixture", response.text)


if __name__ == "__main__":
    unittest.main()

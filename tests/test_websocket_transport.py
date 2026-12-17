"""Real loopback upgrade/pong smoke for the production Uvicorn transport dependency."""
import base64
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest


class WebSocketTransportTest(unittest.TestCase):
    def test_pinned_wsproto_accepts_upgrade_and_ping(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = None
        with tempfile.TemporaryDirectory() as temp:
            script = Path(temp) / "server.py"
            script.write_text('''import sys, uvicorn
async def app(scope, receive, send):
    assert scope["type"] == "websocket"
    assert (await receive())["type"] == "websocket.connect"
    await send({"type": "websocket.accept"})
    while (await receive())["type"] != "websocket.disconnect":
        pass
uvicorn.run(app, fd=int(sys.argv[1]), ws="wsproto", lifespan="off", log_level="error")
''')
            try:
                server = subprocess.Popen([sys.executable, str(script), str(listener.fileno())],
                                          pass_fds=(listener.fileno(),), stdout=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE)
                listener.close()
                conn = None
                for _ in range(100):
                    if server.poll() is not None:
                        self.fail("WebSocket transport server exited: " + server.stderr.read().decode())
                    try:
                        conn = socket.create_connection(("127.0.0.1", port), timeout=0.2)
                        break
                    except OSError:
                        time.sleep(0.02)
                self.assertIsNotNone(conn, "Local transport failed to start")
                with conn:
                    conn.settimeout(3)
                    key = base64.b64encode(os.urandom(16)).decode()
                    conn.sendall((f"GET /transport HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                                  f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                                  "Sec-WebSocket-Version: 13\r\n\r\n").encode())
                    header = b""
                    while not header.endswith(b"\r\n\r\n"):
                        byte = conn.recv(1)
                        self.assertTrue(byte, "Upgrade closed prematurely")
                        header += byte
                        self.assertLess(len(header), 8192)
                    self.assertIn(b" 101 ", header.split(b"\r\n")[0])
                    expected = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
                    self.assertIn(b"sec-websocket-accept: " + expected.lower(), header.lower())
                    mask = b"abcd"
                    payload = b"rmc"
                    conn.sendall(b"\x89\x83" + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
                    pong = b""
                    while len(pong) < 5:
                        chunk = conn.recv(5 - len(pong))
                        self.assertTrue(chunk, "Pong closed prematurely")
                        pong += chunk
                    self.assertEqual(pong, b"\x8a\x03rmc")
            finally:
                listener.close()
                if server is not None:
                    server.terminate()
                    try:
                        server.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        server.kill()
                        server.wait(timeout=5)
                    server.stderr.close()


if __name__ == "__main__":
    unittest.main()

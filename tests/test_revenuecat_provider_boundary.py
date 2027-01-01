"""Exercise the exact RevenueCat lookup without importing provider-heavy server startup."""

import ast
import json
import os
from pathlib import Path
import sys
import types
from typing import Optional
import unittest
from unittest.mock import patch
from urllib.parse import quote


SERVER = Path(__file__).resolve().parents[1] / "backend/server.py"


class _Logger:
    def warning(self, *args):
        return None


class _HTTPError(Exception):
    pass


class _Response:
    def __init__(self, payload=None, *, content=None, status_code=200, chunks=None):
        self.payload = payload
        self.content = content if content is not None else json.dumps(payload).encode()
        self.status_code = status_code
        self.chunks = chunks
        self.reads = 0
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True

    async def aiter_bytes(self):
        for chunk in self.chunks if self.chunks is not None else [self.content]:
            self.reads += 1
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

class _Client:
    def __init__(self, state, response=None, error=None):
        self.state = state
        self.response = response
        self.error = error

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def stream(self, method, url, headers):
        assert method == "GET"
        self.state["url"] = url
        self.state["headers"] = headers
        if self.error:
            raise self.error
        return self.response


def _load_lookup():
    tree = ast.parse(SERVER.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "_rc_get_subscriber"
    )
    namespace = {
        "Optional": Optional,
        "REVENUECAT_API_BASE": "https://api.revenuecat.com/v1",
        "logger": _Logger(),
        "os": os,
        "quote": quote,
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(SERVER), "exec"), namespace)
    return namespace["_rc_get_subscriber"]


class RevenueCatProviderBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def _call(self, *, response=None, error=None, user_id="user-1", secret="secret"):
        state = {}
        httpx = types.ModuleType("httpx")
        httpx.HTTPError = _HTTPError
        httpx.AsyncClient = lambda timeout: _Client(
            state,
            response=response,
            error=error,
        )
        with patch.dict(os.environ, {"REVENUECAT_SECRET_KEY": secret}, clear=False):
            with patch.dict(sys.modules, {"httpx": httpx}):
                result = await _load_lookup()(user_id)
        return result, state

    async def test_valid_subscriber_is_url_encoded_and_returned(self):
        result, state = await self._call(
            response=_Response({"subscriber": {"non_subscriptions": {}}}),
            user_id="account/with space?alias=other",
        )
        self.assertEqual(result, {"non_subscriptions": {}})
        self.assertTrue(state["url"].endswith(
            "/subscribers/account%2Fwith%20space%3Falias%3Dother"
        ))
        self.assertEqual(state["headers"]["Authorization"], "Bearer secret")

    async def test_missing_secret_fails_closed(self):
        result, state = await self._call(
            response=_Response({"subscriber": {}}),
            secret="",
        )
        self.assertIsNone(result)
        self.assertEqual(state, {})

    async def test_malformed_or_failed_provider_responses_fail_closed(self):
        cases = (
            _Response([], content=b"[]"),
            _Response({"subscriber": []}, content=b'{"subscriber":[]}'),
            _Response(ValueError("invalid"), content=b"{"),
            _Response({"subscriber": {}}, content=b"x" * 2_000_001),
            _Response({}, status_code=503),
        )
        for response in cases:
            with self.subTest(response=response):
                result, _state = await self._call(response=response)
                self.assertIsNone(result)

    async def test_transport_failure_fails_closed(self):
        result, _state = await self._call(error=_HTTPError("network"))
        self.assertIsNone(result)

    async def test_deeply_nested_json_fails_closed_and_closes_stream(self):
        # Well below the byte limit, but exceeds the JSON decoder's nesting
        # capacity. Treat an unusable provider response as unavailable.
        response = _Response(content=(
            b'{"subscriber":' + b'[' * 10000 + b'0' + b']' * 10000 + b'}'
        ))
        result, _state = await self._call(response=response)
        self.assertIsNone(result)
        self.assertTrue(response.closed)

    async def test_oversized_stream_stops_before_reading_remainder(self):
        response = _Response(chunks=[
            b"x" * 1_000_000,
            b"x" * 1_000_001,
            AssertionError("must not read remainder"),
        ])
        result, _ = await self._call(response=response)
        self.assertIsNone(result)
        self.assertEqual(response.reads, 2)
        self.assertTrue(response.closed)

    async def test_non_success_status_does_not_read_body(self):
        response = _Response(
            status_code=503, chunks=[AssertionError("must not read error body")],
        )
        result, _ = await self._call(response=response)
        self.assertIsNone(result)
        self.assertEqual(response.reads, 0)
        self.assertTrue(response.closed)

    async def test_interrupted_stream_discards_partial_json(self):
        response = _Response(chunks=[b'{"subscriber":', _HTTPError("interrupted")])
        result, _ = await self._call(response=response)
        self.assertIsNone(result)
        self.assertTrue(response.closed)

    async def test_exact_size_limit_and_split_unicode_are_accepted(self):
        data = json.dumps({"subscriber": {"label": "café"}}, ensure_ascii=False).encode()
        data += b" " * (2_000_000 - len(data))
        split = data.index(b"\xc3") + 1
        response = _Response(chunks=[data[:split], data[split:]])
        result, _ = await self._call(response=response)
        self.assertEqual(result, {"label": "café"})
        self.assertTrue(response.closed)

    async def test_real_httpx_stream_closes_after_size_rejection(self):
        import httpx

        class Body(httpx.AsyncByteStream):
            closed = False
            reads = 0

            async def __aiter__(self):
                for chunk in (b"x" * 1_000_000, b"x" * 1_000_001):
                    self.reads += 1
                    yield chunk
                raise AssertionError("must not consume remaining provider response")

            async def aclose(self):
                self.closed = True

        body = Body()
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, stream=body)
        )
        client = httpx.AsyncClient(transport=transport, timeout=10)
        with patch.dict(os.environ, {"REVENUECAT_SECRET_KEY": "synthetic-secret"}):
            with patch.object(httpx, "AsyncClient", return_value=client):
                result = await _load_lookup()("synthetic-user")
        self.assertIsNone(result)
        self.assertEqual(body.reads, 2)
        self.assertTrue(body.closed)
        self.assertTrue(client.is_closed)


if __name__ == "__main__":
    unittest.main()


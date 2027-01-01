const { test } = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");
const { createNativeApiBridge } = require("../scripts/native-api-test-bridge.cjs");

test("rejects unsafe test backend configuration", () => {
  for (const base of ["https://127.0.0.1:80", "http://localhost:80", "http://example.com:80",
    "http://127.0.0.1", "http://user:pass@127.0.0.1:1234", "http://127.0.0.1:1234/path",
    "http://127.0.0.1:1234/?next=external", "http://127.0.0.1:1234/#fragment"]) {
    assert.throws(() => createNativeApiBridge(base), base);
  }
});

test("rejects non-API, alternate-host and credential-bearing requests before fetch", async () => {
  const bridge = createNativeApiBridge("http://127.0.0.1:1234");
  for (const url of ["https://rmcclassics.com/", "https://rmcclassics.com/api",
    "https://rmcclassics.com/api/../../outside", "https://rmcclassics.com.evil.invalid/api/auth/login",
    "https://other.invalid/api/auth/login", "http://rmcclassics.com/api/auth/login",
    "https://user:pass@rmcclassics.com/api/auth/login"]) {
    let aborted = false;
    await bridge({ request: () => ({ url: () => url }), abort: async () => { aborted = true; },
      fetch: async () => { assert.fail("Forbidden request reached network"); } });
    assert(aborted, url);
  }
});

test("real loopback transport preserves request data and never follows redirects", async t => {
  const seen = [];
  const server = http.createServer(async (req, res) => {
    let body = "";
    for await (const chunk of req) body += chunk;
    seen.push({ url: req.url, method: req.method, token: req.headers.authorization, body });
    if (req.url === "/api/redirect") {
      res.writeHead(302, { Location: "/must-not-follow" }); res.end();
    } else {
      res.writeHead(200, { "Content-Type": "application/json" }); res.end('{"fixture":true}');
    }
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(() => { server.closeAllConnections(); return new Promise(resolve => server.close(resolve)); });
  const bridge = createNativeApiBridge("http://127.0.0.1:" + server.address().port);
  async function exercise(path, method = "GET", body) {
    let aborted = false, fulfilled = false, disposed = false;
    await bridge({
      request: () => ({ url: () => "https://rmcclassics.com" + path }),
      abort: async () => { aborted = true; },
      fetch: async options => {
        assert.equal(options.maxRedirects, 0);
        assert.equal(options.timeout, 10000);
        const response = await fetch(options.url, { method, body, redirect: "manual",
          headers: { Authorization: "Bearer synthetic-only", "Content-Type": "application/json" } });
        return { status: () => response.status, headers: () => Object.fromEntries(response.headers),
          body: () => response.text(), dispose: async () => { disposed = true; } };
      },
      fulfill: async ({ response, headers }) => {
        fulfilled = true;
        assert.equal(await response.body(), '{"fixture":true}');
        assert.equal(headers["access-control-allow-origin"], "http://127.0.0.1:" + server.address().port);
      },
    });
    assert(disposed);
    return { aborted, fulfilled };
  }
  assert.deepEqual(await exercise("/api/auth/login?case=one", "POST", '{"email":"synthetic@example.invalid"}'),
    { aborted: false, fulfilled: true });
  assert.deepEqual(seen[0], { url: "/api/auth/login?case=one", method: "POST",
    token: "Bearer synthetic-only", body: '{"email":"synthetic@example.invalid"}' });
  assert.deepEqual(await exercise("/api/redirect"), { aborted: true, fulfilled: false });
  assert.equal(seen.length, 2);
  assert(!seen.some(request => request.url === "/must-not-follow"));
});

test("network failure aborts and remains a failing test", async () => {
  let aborted = false;
  const failure = new Error("disposable API unavailable");
  await assert.rejects(createNativeApiBridge("http://127.0.0.1:1234")({
    request: () => ({ url: () => "https://rmcclassics.com/api/auth/me" }),
    fetch: async () => { throw failure; }, abort: async () => { aborted = true; },
  }), failure);
  assert(aborted);
});

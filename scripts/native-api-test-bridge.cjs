/* Test-only HTTP bridge. No production connectivity or native-device claims. */
const assert = require("node:assert/strict");

function createNativeApiBridge(base) {
  const local = new URL(base);
  assert.equal(local.protocol, "http:");
  assert.equal(local.hostname, "127.0.0.1");
  assert(local.port && local.pathname === "/" && !local.search && !local.hash);
  assert(!local.username && !local.password);
  return async route => {
    const source = new URL(route.request().url());
    // Never let a route escape to the real provider, including redirects.
    if (source.origin !== "https://rmcclassics.com" ||
        source.username || source.password || !source.pathname.startsWith("/api/")) {
      await route.abort();
      return;
    }
    const target = new URL(local.origin);
    target.pathname = source.pathname;
    target.search = source.search;
    let response;
    try {
      response = await route.fetch({ url: target.href, maxRedirects: 0, timeout: 10000 });
      if (response.status() >= 300 && response.status() < 400) {
        await route.abort();
        return;
      }
      // Fulfillment simulates cross-origin transport only; not real provider CORS.
      await route.fulfill({ response, headers: {
        ...response.headers(),
        "access-control-allow-origin": local.origin,
        "access-control-allow-credentials": "true",
      } });
    } catch (error) {
      await route.abort();
      throw error;
    } finally {
      if (response) await response.dispose();
    }
  };
}

module.exports = { createNativeApiBridge };

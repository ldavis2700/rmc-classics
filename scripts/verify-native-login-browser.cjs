/* Native-configured web bytes in Chromium; never signed-device acceptance. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const { createNativeApiBridge } = require("./native-api-test-bridge.cjs");
const { chromium } = require(process.env.RMC_PLAYWRIGHT_MODULE ||
  path.join(process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES || "", "playwright"));
const base = process.env.RMC_BROWSER_TEST_URL;
const bridge = createNativeApiBridge(base);
const root = path.resolve(__dirname, "../frontend/build-native");
const receipt = process.env.RMC_NATIVE_LOGIN_RECEIPT;
assert(receipt, "Explicit native test receipt path required");
fs.rmSync(receipt, { force: true });
const digest = bytes => crypto.createHash("sha256").update(bytes).digest("hex");
const manifestBytes = fs.readFileSync(path.join(root, "rmc-release.json"));
const manifest = JSON.parse(manifestBytes);
for (const [name, hash] of Object.entries(manifest.files)) {
  const file = path.resolve(root, name);
  assert(file.startsWith(root + path.sep));
  assert.equal(digest(fs.readFileSync(file)), hash);
}
const main = Object.keys(manifest.files).find(name => /^static\/js\/main\..*\.js$/.test(name));
assert(main && fs.readFileSync(path.join(root, main), "utf8").includes("https://rmcclassics.com"));
const password = "NativeBundleFixture-2026!";
const email = "native-login-" + crypto.randomUUID() + "@example.com";
const requests = [], errors = [];

(async () => {
  let account, browser;
  try {
    const registered = await fetch(base + "/api/auth/register", { method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "Native Bundle Fixture", email, password, accepted_terms: true }) });
    assert.equal(registered.status, 200);
    account = await registered.json();
    browser = await chromium.launch({ headless: true });
    const context = await browser.newContext({ serviceWorkers: "block" });
    // This login/session test needs no sockets. Deny all, including external ones.
    await context.routeWebSocket("**/*", socket => socket.close());
    await context.route("**/*", async route => {
      const url = new URL(route.request().url());
      try {
        if (url.origin === "https://rmcclassics.com" && url.pathname.startsWith("/api/")) {
          requests.push({ path: url.pathname, method: route.request().method() });
          return await bridge(route);
        }
        if (url.origin !== new URL(base).origin) return await route.abort();
        assert(!url.pathname.startsWith("/api/"), "Compiled app unexpectedly used same-origin API");
        let file = path.resolve(root, "." + decodeURIComponent(url.pathname));
        assert(file === root || file.startsWith(root + path.sep));
        if (!fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(root, "index.html");
        await route.fulfill({ path: file });
      } catch (error) {
        errors.push(error.message);
        await route.abort().catch(() => {});
      }
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(base + "/login");
    await page.getByTestId("login-email").fill(email);
    await page.getByTestId("login-password").fill(password);
    await page.getByTestId("login-terms-checkbox").check();
    await page.getByTestId("login-submit").click();
    await page.waitForURL(base + "/profile");
    assert.equal(await page.getByTestId("profile-email").textContent(), email);
    const beforeReload = requests.length;
    await page.reload();
    await page.getByTestId("profile-email").filter({ hasText: email }).waitFor();
    assert(requests.slice(beforeReload).some(r => r.path === "/api/auth/me"));
    await page.getByTestId("profile-logout").click();
    await page.goto(base + "/profile");
    await page.waitForURL(url => url.pathname === "/login");
    assert.equal(requests.filter(r => r.path === "/api/auth/login" && r.method === "POST").length, 1);
    assert.deepEqual(errors, []);
  } finally {
    if (browser) await browser.close();
    if (account) {
      const deleted = await fetch(base + "/api/auth/account", { method: "DELETE",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + account.token },
        body: JSON.stringify({ password }) });
      assert.equal(deleted.status, 200, "Disposable native test account cleanup");
    }
  }
  fs.mkdirSync(path.dirname(receipt), { recursive: true });
  fs.writeFileSync(receipt, JSON.stringify({
    schema: 1, scope: "isolated-native-configured-web-login",
    candidate_commit: process.env.RMC_CAPTURE_CANDIDATE,
    run_id: process.env.GITHUB_RUN_ID, run_attempt: process.env.GITHUB_RUN_ATTEMPT,
    manifest_sha256: digest(manifestBytes), main_sha256: manifest.files[main],
    checks: ["login", "session-reload", "logout-protected-route", "account-cleanup"],
    signed_device_validation: false, production_deployment_verified: false,
    provider_cors_verified: false,
  }, null, 2) + "\n");
  console.log("PASS: native-configured web login, session reload, logout and cleanup; isolated API bridge only");
})().catch(error => { console.error(error); process.exitCode = 1; });

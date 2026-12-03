const test = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const path = require("node:path");
const { chromium } = require(process.env.RMC_PLAYWRIGHT_MODULE ||
  path.join(process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES, "playwright"));
const { captureTablePortraits } = require("../scripts/capture-table-portraits.cjs");

test("portrait capture sizes, hashes, isolation and viewport recovery", { timeout: 120000 }, async t => {
  const browser = await chromium.launch({ headless: true,
    ...(process.env.RMC_TEST_CHROMIUM ? { executablePath: process.env.RMC_TEST_CHROMIUM } : {}) });
  try {
    for (const scenario of ["success", "overflow", "screenshot failure", "remote origin"]) {
      await t.test(scenario, async () => {
        const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
        let requests = 0;
        try {
          await context.route("**/*", route => {
            requests++;
            return route.fulfill({ contentType: "text/html", body:
              '<meta name="viewport" content="width=device-width"><h1>ISOLATED FIXTURE</h1>' +
              '<div style="height:2500px">No RMC account or gameplay</div>' });
          });
          const page = await context.newPage();
          await page.goto("http://127.0.0.1:9999/table");
          await page.evaluate(() => { window.fixtureSentinel = "unchanged"; scrollTo(0, 100); });
          const initialRequests = requests;
          if (scenario === "overflow") await page.addStyleTag({ content: "body { min-width: 1600px }" });
          if (scenario === "screenshot failure") {
            const newSession = context.newCDPSession.bind(context);
            context.newCDPSession = async target => {
              const session = await newSession(target);
              const send = session.send.bind(session);
              session.send = async (method, params) => {
                if (method === "Page.captureScreenshot") throw Error("injected capture failure");
                return send(method, params);
              };
              return session;
            };
          }
          const result = captureTablePortraits(page,
            scenario === "remote origin" ? "https://example.invalid" : "http://127.0.0.1:9999", "fixture");
          if (scenario !== "success") await assert.rejects(result, scenario === "overflow"
            ? /must not overflow horizontally/ : scenario === "screenshot failure"
              ? /injected capture failure/ : /AssertionError/);
          else {
            const captures = await result;
            assert.equal(Object.keys(captures).length, 2);
            for (const [name, width, height] of [
              ["phone-tables/fixture.png", 1284, 2778], ["tablet-tables/fixture.png", 2064, 2752],
            ]) {
              const { bytes, metadata } = captures[name];
              assert.equal(bytes.readUInt32BE(16), width);
              assert.equal(bytes.readUInt32BE(20), height);
              assert.equal(metadata.sha256, crypto.createHash("sha256").update(bytes).digest("hex"));
              assert.equal(metadata.signed_device_validation, false);
              assert.equal(metadata.production_deployment_verified, false);
              assert.equal(metadata.resubmission_ready, false);
            }
          }
          assert.deepEqual(await page.evaluate(() => [innerWidth, innerHeight, devicePixelRatio, scrollY, fixtureSentinel]),
            [390, 844, 1, 100, "unchanged"]);
          assert.equal(requests, initialRequests, "Capture must not navigate or send requests");
        } finally { await context.close(); }
      });
    }
  } finally { await browser.close(); }
});

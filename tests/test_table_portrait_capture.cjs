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
    for (const scenario of ["success", "overflow", "screenshot failure", "remote origin", "bid focus", "hand focus", "focus overflow", "focus screenshot failure", "hand focus missing card", "hand focus overflow", "hand focus screenshot failure"]) {
      await t.test(scenario, async () => {
        const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
        let requests = 0;
        try {
          await context.route("**/*", route => {
            requests++;
            return route.fulfill({ contentType: "text/html", body:
              '<meta name="viewport" content="width=device-width"><h1>ISOLATED FIXTURE</h1>' +
              '<header style="position:fixed;top:0;height:64px;background:black;width:100%">Header</header>' +
              '<div style="height:1200px">No RMC account or gameplay</div>' +
              '<fieldset><legend>Your bid (0 = nil)</legend><button>Nil</button><button>13</button></fieldset>' +
              '<div data-testid="spades-hand" style="display:flex;flex-wrap:wrap;gap:8px">' +
              Array.from({ length: 13 }, (_, i) => '<button style="width:60px;height:80px">Card ' + i + '</button>').join("") + '</div>' +
              '<div data-testid="dominoes-hand"><button>Tile 0 2</button><button>Tile 3 5</button></div>' +
              '<div style="height:1200px"></div><nav style="position:fixed;bottom:0;height:66px;background:black;width:100%"><a data-testid="mobile-nav-home">Home</a></nav>' });
          });
          const page = await context.newPage();
          await page.goto("http://127.0.0.1:9999/table");
          await page.evaluate(() => { window.fixtureSentinel = "unchanged"; scrollTo(0, 100); });
          const initialRequests = requests;
          if (scenario === "overflow") await page.addStyleTag({ content: "body { min-width: 1600px }" });
          if (scenario === "focus overflow") await page.addStyleTag({ content: "fieldset { height: 1500px }" });
          if (scenario === "hand focus missing card") await page.getByTestId("spades-hand").locator("button").last().evaluate(el => el.remove());
          if (scenario === "hand focus overflow") await page.addStyleTag({ content: '[data-testid="spades-hand"] { min-height: 1500px }' });
          if (scenario.includes("screenshot failure")) {
            const newSession = context.newCDPSession.bind(context);
            context.newCDPSession = async target => {
              const session = await newSession(target);
              const send = session.send.bind(session);
              let screenshots = 0;
              session.send = async (method, params) => {
                if (method === "Page.captureScreenshot" && ++screenshots === (scenario === "screenshot failure" ? 1 : scenario === "hand focus screenshot failure" ? 3 : 2)) throw Error("injected capture failure");
                return send(method, params);
              };
              return session;
            };
          }
          const captureName = scenario === "hand focus" ? "11-dominoes-online-hand" :
            scenario.includes("focus") ? "09-spades-online-bidding" : "fixture";
          const result = captureTablePortraits(page,
            scenario === "remote origin" ? "https://example.invalid" : "http://127.0.0.1:9999", captureName);
          if (!["success", "bid focus", "hand focus"].includes(scenario)) await assert.rejects(result, scenario === "overflow"
            ? /must not overflow horizontally/ : scenario === "hand focus missing card" ? /all thirteen cards/ : scenario.endsWith("focus overflow") ? /Focused table controls/ : scenario.includes("screenshot failure")
              ? /injected capture failure/ : /AssertionError/);
          else {
            const captures = await result;
            assert.equal(Object.keys(captures).length, scenario === "success" ? 2 : scenario === "bid focus" ? 4 : 3);
            if (scenario !== "success") {
              const focused = captures[`phone-tables/${captureName}-controls.png`];
              assert.equal(focused.metadata.framing, "controls-centered-by-scrolling");
              assert.notDeepEqual(focused.bytes, captures[`phone-tables/${captureName}.png`].bytes);
              assert.equal(focused.metadata.sha256, crypto.createHash("sha256").update(focused.bytes).digest("hex"));
            }
            if (scenario === "bid focus") {
              const hand = captures["phone-tables/09-spades-online-bidding-hand.png"];
              assert.equal(hand.metadata.framing, "hand-centered-by-scrolling");
              assert.equal(hand.metadata.overview_file, "phone-tables/09-spades-online-bidding.png");
              assert.notDeepEqual(hand.bytes, captures["phone-tables/09-spades-online-bidding-controls.png"].bytes);
              assert.equal(hand.bytes.readUInt32BE(16), 1284);
              assert.equal(hand.bytes.readUInt32BE(20), 2778);
              assert.equal(hand.metadata.sha256, crypto.createHash("sha256").update(hand.bytes).digest("hex"));
              assert.equal(hand.metadata.resubmission_ready, false);
            }
            for (const [name, width, height] of [
              [`phone-tables/${captureName}.png`, 1284, 2778], [`tablet-tables/${captureName}.png`, 2064, 2752],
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


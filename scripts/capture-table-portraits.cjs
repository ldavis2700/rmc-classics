/* Chromium CI captures only; no navigation, authentication or game-state injection. */
const assert = require("node:assert/strict");
const crypto = require("node:crypto");

const PROFILES = [
  { folder: "phone-tables", width: 428, height: 926, deviceScaleFactor: 3 },
  { folder: "tablet-tables", width: 1032, height: 1376, deviceScaleFactor: 2 },
];

async function captureTablePortraits(page, base, name) {
  const origin = new URL(base).origin;
  assert(["127.0.0.1", "localhost"].includes(new URL(base).hostname));
  assert.equal(new URL(page.url()).origin, origin);
  assert(/^[a-z0-9-]+$/.test(name), "Safe capture name required");
  const original = await page.evaluate(() => ({
    width: innerWidth, height: innerHeight, deviceScaleFactor: devicePixelRatio,
    x: scrollX, y: scrollY,
  }));
  const viewport = page.viewportSize();
  assert(viewport, "Explicit test viewport required");
  const session = await page.context().newCDPSession(page);
  const captures = {};
  try {
    for (const profile of PROFILES) {
      await page.setViewportSize({ width: profile.width, height: profile.height });
      await session.send("Emulation.setDeviceMetricsOverride", {
        width: profile.width, height: profile.height,
        deviceScaleFactor: profile.deviceScaleFactor, mobile: false,
      });
      await page.evaluate(async () => {
        await document.fonts.ready;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      });
      assert.equal(new URL(page.url()).origin, origin);
      assert(await page.locator("html").evaluate(el => el.scrollWidth <= innerWidth),
        "Portrait table must not overflow horizontally");
      assert.equal(await page.evaluate(() => devicePixelRatio), profile.deviceScaleFactor);
      // Playwright uses the context's original DPR for screenshot scaling.
      // Capture the emulated Chromium surface directly; never resize image bytes.
      const screenshot = await session.send("Page.captureScreenshot", {
        format: "png", fromSurface: true, captureBeyondViewport: false,
      });
      const bytes = Buffer.from(screenshot.data, "base64");
      const width = profile.width * profile.deviceScaleFactor;
      const height = profile.height * profile.deviceScaleFactor;
      assert.equal(bytes.readUInt32BE(16), width);
      assert.equal(bytes.readUInt32BE(20), height);
      const overviewKey = profile.folder + "/" + name + ".png";
      captures[overviewKey] = {
        bytes,
        metadata: {
          sha256: crypto.createHash("sha256").update(bytes).digest("hex"),
          width, height, viewport_width: profile.width, viewport_height: profile.height,
          device_scale_factor: profile.deviceScaleFactor,
          scope: "actual-online-table-chromium-portrait-only",
          signed_device_validation: false, production_deployment_verified: false,
          resubmission_ready: false,
        },
      };
      // Keep bidding controls and the full hand as separate truthful viewport captures.
      // Both together exceed the phone's usable height; do not resize or hide UI.
      const focuses = profile.folder !== "phone-tables" ? [] :
        name === "09-spades-online-bidding" ? [
          { locator: page.getByRole("group", { name: "Your bid (0 = nil)", exact: true }), suffix: "controls" },
          { locator: page.getByTestId("spades-hand"), suffix: "hand" },
        ] : name === "11-dominoes-online-hand" ? [
          { locator: page.getByTestId("dominoes-hand"), suffix: "controls" },
        ] : [];
      for (const { locator: focus, suffix } of focuses) {
        if (suffix === "hand") {
          assert.equal(await focus.locator("button").count(), 13,
            "Bidding hand capture must contain all thirteen cards");
        }
        const scroll = await page.evaluate(() => ({ x: scrollX, y: scrollY }));
        try {
          await focus.evaluate(el => el.scrollIntoView({ block: "center", behavior: "instant" }));
          await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
          assert(await focus.evaluate(el => {
            const r = el.getBoundingClientRect();
            const header = document.querySelector("header")?.getBoundingClientRect();
            const nav = document.querySelector('[data-testid="mobile-nav-home"]')?.closest("nav")?.getBoundingClientRect();
            const top = Math.max(0, header?.bottom || 0);
            const bottom = Math.min(innerHeight, nav?.top ?? innerHeight);
            return r.width > 0 && r.height > 0 && r.left >= 0 && r.right <= innerWidth &&
              r.top >= top && r.bottom <= bottom &&
              [[r.left + 1, r.top + 1], [r.right - 1, r.bottom - 1]].every(([x, y]) => {
                const hit = document.elementFromPoint(x, y);
                return hit === el || el.contains(hit);
              });
          }), "Focused table controls must fit unobscured above navigation");
          const focused = await session.send("Page.captureScreenshot", {
            format: "png", fromSurface: true, captureBeyondViewport: false,
          });
          const focusBytes = Buffer.from(focused.data, "base64");
          assert.equal(focusBytes.readUInt32BE(16), width);
          assert.equal(focusBytes.readUInt32BE(20), height);
          captures[profile.folder + "/" + name + "-" + suffix + ".png"] = {
            bytes: focusBytes,
            metadata: { ...captures[overviewKey].metadata,
              sha256: crypto.createHash("sha256").update(focusBytes).digest("hex"),
              framing: suffix + "-centered-by-scrolling", overview_file: overviewKey },
          };
        } finally {
          await page.evaluate(({ x, y }) => scrollTo(x, y), scroll);
        }
      }
    }
    return captures;
  } finally {
    // Restore the existing gameplay page even when capture/overflow validation fails.
    try {
      await session.send("Emulation.clearDeviceMetricsOverride");
      await page.setViewportSize(viewport);
      await session.send("Emulation.setDeviceMetricsOverride", {
        width: original.width, height: original.height,
        deviceScaleFactor: original.deviceScaleFactor, mobile: false,
      });
      await page.evaluate(({ x, y }) => scrollTo(x, y), original);
    } finally {
      await session.detach();
    }
  }
}
module.exports = { captureTablePortraits };


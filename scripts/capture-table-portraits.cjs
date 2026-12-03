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
      captures[profile.folder + "/" + name + ".png"] = {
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

import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../frontend/src/lib/monetization.js", import.meta.url), "utf8");
const { getActiveCampaign, getAdPreference, setAdPreference } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));
const sponsor = { sponsorEnabled: true, sponsorName: " Example ", sponsorUrl: " https://example.com/offer?ref=rmc#details ", sponsorCopy: "Example offer" };
const affiliate = { affiliateEnabled: true, affiliateName: "Partner", affiliateUrl: "https://partner.example/offer" };

test("requires explicit enablement and preserves sponsor precedence", () => {
  assert.equal(getActiveCampaign({}), null);
  assert.equal(getActiveCampaign({ ...sponsor, sponsorEnabled: false }), null);
  assert.equal(getActiveCampaign({ ...sponsor, sponsorEnabled: "true" }), null);
  assert.deepEqual(getActiveCampaign(sponsor), { type: "sponsor", name: "Example", url: "https://example.com/offer?ref=rmc#details", copy: "Example offer" });
  assert.equal(getActiveCampaign(affiliate).type, "affiliate");
  assert.equal(getActiveCampaign({ ...affiliate, ...sponsor }).type, "sponsor");
  assert.equal(getActiveCampaign({ ...affiliate, ...sponsor, sponsorUrl: "" }), null);
  assert.equal(getActiveCampaign({ ...affiliate, ...sponsor, sponsorEnabled: false }).type, "affiliate");
});
for (const url of ["", " ", "/offer", "//example.com", "http://example.com", "javascript:alert(1)", "data:text/html,test", "mailto:partner@example.com", "https://", "https://user:pass@example.com", "https://user@example.com", "https://example.com\\evil", "https://exa\nmple.com", "https://example.com/\tpath", "https://example.com/\u007f", "https://[broken", null, 123]) {
  test("rejects invalid campaign URL " + JSON.stringify(url), () => {
    assert.equal(getActiveCampaign({ ...sponsor, sponsorUrl: url }), null);
    assert.equal(getActiveCampaign({ ...affiliate, affiliateUrl: url }), null);
  });
}
test("blank names cannot emit active campaign data", () => {
  for (const name of ["", "  ", null, 5]) assert.equal(getActiveCampaign({ ...sponsor, sponsorName: name }), null);
});
test("normalizes valid HTTPS and preserves non-secret query and fragment", () => {
  assert.equal(getActiveCampaign({ ...sponsor, sponsorUrl: "HTTPS://EXAMPLE.COM/a?campaign=1#offer" }).url, "https://example.com/a?campaign=1#offer");
  assert.equal(getActiveCampaign({ ...sponsor, sponsorCopy: null }).copy, "");
});

const defaultPilot = "https://rmc-classics-founding-pilot-ashy.vercel.app/";
let importSequence = 0;
async function withPilotOverride(value) {
  const original = process.env.REACT_APP_FOUNDING_PILOT_URL;
  try {
    if (value === undefined) delete process.env.REACT_APP_FOUNDING_PILOT_URL;
    else process.env.REACT_APP_FOUNDING_PILOT_URL = value;
    const module = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64") + "#pilot-" + importSequence++);
    return module.MONETIZATION.foundingPilotUrl;
  } finally {
    if (original === undefined) delete process.env.REACT_APP_FOUNDING_PILOT_URL;
    else process.env.REACT_APP_FOUNDING_PILOT_URL = original;
  }
}
for (const value of [undefined, "", " ", "/interest", "//example.com", "http://example.com", "javascript:alert(1)", "data:text/html,test", "mailto:test@example.com", "https://", "https://user:pass@example.com", "https://user@example.com", "https://example.com\\evil", "https://exa\nmple.com", "https://example.com/\tpath", "https://example.com/\u007f", "https://[broken"]) {
  test("pilot override safely falls back: " + JSON.stringify(value), async () => {
    assert.equal(await withPilotOverride(value), defaultPilot);
  });
}
test("pilot accepts and normalizes a valid HTTPS override, retaining path/query/fragment", async () => {
  assert.equal(await withPilotOverride(" HTTPS://PILOT.EXAMPLE/interest?campaign=rmc#join "), "https://pilot.example/interest?campaign=rmc#join");
  assert.equal(await withPilotOverride(defaultPilot), defaultPilot);
});

test("advertising preference handles unavailable storage and preserves explicit session choices", () => {
  const previousWindow = globalThis.window;
  try {
    delete globalThis.window;
    assert.equal(getAdPreference(), "contextual");
    globalThis.window = { get localStorage() { throw new Error("blocked"); } };
    assert.equal(getAdPreference(), "contextual");
    assert.equal(setAdPreference("personalized"), false);
    assert.equal(getAdPreference(), "personalized");
    assert.equal(setAdPreference("contextual"), false);
    assert.equal(getAdPreference(), "contextual");
    let saved = "personalized";
    globalThis.window = { localStorage: { getItem: () => saved, setItem: (_key, value) => { saved = value; } } };
    assert.equal(setAdPreference("contextual"), true);
    assert.equal(saved, "contextual");
    for (const value of [null, "", "unknown", "PERSONALIZED", "true"]) {
      saved = value;
      assert.equal(getAdPreference(), "contextual");
    }
    saved = "personalized";
    assert.equal(getAdPreference(), "personalized");
    window.localStorage.setItem = () => { throw new Error("quota"); };
    assert.equal(setAdPreference("contextual"), false);
    assert.equal(getAdPreference(), "contextual");
    assert.equal(saved, "personalized", "failed opt-out persistence must not be reported as saved");
    window.localStorage.setItem = (_key, value) => { saved = value; };
    assert.equal(setAdPreference("invalid"), true);
    assert.equal(saved, "contextual");
    window.localStorage.getItem = () => { throw new Error("blocked read"); };
    assert.equal(getAdPreference(), "contextual");
  } finally {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  }
});

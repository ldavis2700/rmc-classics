import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../frontend/src/lib/monetization.js", import.meta.url), "utf8");
const { getActiveCampaign } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));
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

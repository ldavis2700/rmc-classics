import React, { act } from "react";
import { createRoot } from "react-dom/client";
import SponsorUnit from "./SponsorUnit";
import { MONETIZATION } from "@/lib/monetization";
import { trackEvent } from "@/lib/analytics";

jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));
jest.mock("lucide-react", () => ({ ExternalLink: () => null, Handshake: () => null }), { virtual: true });
jest.mock("react-router-dom", () => ({
  Link: ({ to, children, ...props }) => <a href={to} {...props}>{children}</a>,
}), { virtual: true });

const original = { ...MONETIZATION };
let container, root;
const render = async () => act(async () => root.render(<SponsorUnit placement="test_home" />));
const click = async (link) => {
  link.addEventListener("click", (event) => event.preventDefault(), { once: true });
  await act(async () => link.click());
};
const sponsor = { sponsorEnabled: true, sponsorName: "Example sponsor", sponsorCopy: "Example copy", sponsorUrl: "https://example.com/offer?ref=rmc" };
const affiliate = { affiliateEnabled: true, affiliateName: "Example affiliate", affiliateUrl: "https://partner.example/offer" };

beforeEach(() => {
  jest.clearAllMocks();
  Object.assign(MONETIZATION, original, { sponsorEnabled: false, affiliateEnabled: false });
  localStorage.clear();
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  global.IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  Object.assign(MONETIZATION, original);
  localStorage.clear();
});

test.each([
  ["disabled", {}],
  ["incomplete", { sponsorEnabled: true, sponsorName: "Example" }],
  ["blank name", { ...sponsor, sponsorName: " " }],
  ["script", { ...sponsor, sponsorUrl: "javascript:alert(1)" }],
  ["credentials", { ...sponsor, sponsorUrl: "https://user:secret@example.com/" }],
  ["insecure", { ...affiliate, affiliateUrl: "http://example.com/" }],
  ["invalid sponsor with valid affiliate", { ...affiliate, ...sponsor, sponsorUrl: "bad" }],
])("%s campaign shows inquiry without impression or outbound link", async (_name, config) => {
  Object.assign(MONETIZATION, config);
  await render();
  expect(container.querySelector('[data-testid="sponsor-unit"]')).toBeNull();
  expect(container.textContent).toContain("Explore sponsorship");
  expect(container.textContent).toContain("Availability and scope require confirmation");
  const links = container.querySelectorAll("a");
  expect(links.length).toBe(1);
  expect(links[0].getAttribute("href")).toBe("/support-rmc#sponsorships");
  expect(trackEvent).not.toHaveBeenCalled();
  await click(links[0]);
  expect(trackEvent.mock.calls).toEqual([["sponsor_inventory_details_opened", {
    placement: "test_home", inventory_status: "inquiry_only",
  }]]);
  expect(localStorage.getItem("rmc_ad_preference_v1")).toBeNull();
});

test.each([
  ["sponsor", sponsor, "Sponsored", "sponsor_click"],
  ["affiliate", affiliate, "Partner offer · We may earn a commission", "affiliate_outbound_click"],
])("valid %s displays disclosure and records only explicit outbound clicks", async (type, config, disclosure, event) => {
  Object.assign(MONETIZATION, config);
  await render();
  expect(container.textContent).toContain(disclosure);
  const link = container.querySelector("a");
  expect(link.getAttribute("href")).toBe(config[type + "Url"]);
  expect(link.getAttribute("target")).toBe("_blank");
  expect(link.getAttribute("rel").split(" ").sort()).toEqual(["noopener", "noreferrer", "sponsored"]);
  expect(trackEvent.mock.calls).toEqual([["sponsor_impression", {
    placement: "test_home", campaign_type: type, ad_preference: "contextual",
  }]]);
  await render();
  expect(trackEvent).toHaveBeenCalledTimes(1);
  await click(link);
  expect(trackEvent).toHaveBeenLastCalledWith(event, {
    placement: "test_home", partner: config[type + "Name"], ad_preference: "contextual",
  });
  expect(trackEvent).toHaveBeenCalledTimes(2);
  expect(localStorage.getItem("rmc_ad_preference_v1")).toBeNull();
});

test("sponsor precedence and saved preference remain intact", async () => {
  localStorage.setItem("rmc_ad_preference_v1", "personalized");
  Object.assign(MONETIZATION, affiliate, sponsor);
  await render();
  expect(container.textContent).toContain("Example sponsor");
  expect(container.textContent).not.toContain("Example affiliate");
  expect(trackEvent).toHaveBeenCalledWith("sponsor_impression", {
    placement: "test_home", campaign_type: "sponsor", ad_preference: "personalized",
  });
  expect(localStorage.getItem("rmc_ad_preference_v1")).toBe("personalized");
});

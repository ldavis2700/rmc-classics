import React, { act } from "react";
import { createRoot } from "react-dom/client";
import Home from "./Home";
import SupportRMC from "./SupportRMC";
import { MONETIZATION } from "@/lib/monetization";
import { trackEvent } from "@/lib/analytics";
import { useAuth } from "@/context/AuthContext";
import { sfx } from "@/lib/sound";

jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }));
jest.mock("@/context/AuthContext", () => ({ useAuth: jest.fn() }), { virtual: true });
jest.mock("@/lib/sound", () => ({ sfx: { click: jest.fn() } }), { virtual: true });
jest.mock("@/lib/games", () => ({ GAMES: [] }), { virtual: true });
jest.mock("@/components/rmc/GameCard", () => () => null, { virtual: true });
jest.mock("@/components/rmc/DailyChallenge", () => () => null, { virtual: true });
jest.mock("@/components/rmc/HeroReel", () => () => null, { virtual: true });
jest.mock("@/components/rmc/SponsorUnit", () => () => null);
jest.mock("lucide-react", () => ({
  Sparkles: () => null, Gamepad2: () => null, Trophy: () => null, Zap: () => null,
  Crown: () => null, X: () => null, ExternalLink: () => null, Mail: () => null,
  ShieldCheck: () => null, ShoppingBag: () => null,
}), { virtual: true });
jest.mock("react-router-dom", () => ({
  Link: ({ to, children, ...props }) => <a href={to} {...props}>{children}</a>,
}), { virtual: true });
jest.mock("framer-motion", () => ({
  motion: { div: ({ initial, animate, transition, children, ...props }) => <div {...props}>{children}</div> },
}), { virtual: true });

const originalConfig = { ...MONETIZATION };
const originalOverride = process.env.REACT_APP_FOUNDING_PILOT_URL;
const cohortKey = "rmc_founding_member_cohort_v1";
const dismissedKey = "rmc_founding_member_dismissed_v1";
const preferenceKey = "rmc_ad_preference_v1";
const experiment = "founding_member_interest_v1";
let container, root, openSpy, initialLocation;

// Reevaluate only the real configuration module, preserving React's module identity.
function configureOverride(value) {
  if (value === undefined) delete process.env.REACT_APP_FOUNDING_PILOT_URL;
  else process.env.REACT_APP_FOUNDING_PILOT_URL = value;
  jest.isolateModules(() => {
    Object.assign(MONETIZATION, require("@/lib/monetization").MONETIZATION);
  });
}
const render = async (Page) => act(async () => root.render(<Page />));
const pilotLink = () => [...container.querySelectorAll("a")].find(
  (link) => /View (the )?founding pilot/.test(link.textContent)
);
const click = async (element) => {
  element.addEventListener("click", (event) => event.preventDefault(), { once: true });
  await act(async () => element.click());
};

beforeEach(() => {
  jest.clearAllMocks();
  useAuth.mockReturnValue({ user: null });
  localStorage.clear();
  localStorage.setItem(cohortKey, "treatment");
  localStorage.setItem(preferenceKey, "contextual");
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  global.IS_REACT_ACT_ENVIRONMENT = true;
  initialLocation = window.location.href;
  openSpy = jest.spyOn(window, "open").mockImplementation(() => null);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  openSpy.mockRestore();
  Object.assign(MONETIZATION, originalConfig);
  if (originalOverride === undefined) delete process.env.REACT_APP_FOUNDING_PILOT_URL;
  else process.env.REACT_APP_FOUNDING_PILOT_URL = originalOverride;
  localStorage.clear();
});

describe.each([
  ["Home", Home, "founding_member_interest_clicked", { experiment, placement: "home", signed_in: false }],
  ["Support RMC", SupportRMC, "founding_pilot_opened", { placement: "support_rmc" }],
])("%s pilot link", (_name, Page, eventName, payload) => {
  test("valid override renders safely and records only an explicit click", async () => {
    configureOverride("  https://EXAMPLE.com/pilot?from=rmc#interest  ");
    await render(Page);
    const link = pilotLink();
    expect(link).toBeDefined();
    expect(link.getAttribute("href")).toBe("https://example.com/pilot?from=rmc#interest");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel").split(" ").sort()).toEqual(["noopener", "noreferrer"]);
    expect(trackEvent.mock.calls).toEqual(Page === Home ? [
      ["membership_offer_viewed", { experiment, placement: "home", cohort: "treatment" }],
    ] : []);
    expect(sfx.click).not.toHaveBeenCalled();
    expect(openSpy).not.toHaveBeenCalled();
    expect(window.location.href).toBe(initialLocation);
    await render(Page);
    expect(trackEvent).toHaveBeenCalledTimes(Page === Home ? 1 : 0);
    await click(link);
    expect(trackEvent).toHaveBeenLastCalledWith(eventName, payload);
    expect(trackEvent).toHaveBeenCalledTimes(Page === Home ? 2 : 1);
    expect(sfx.click).toHaveBeenCalledTimes(Page === Home ? 1 : 0);
    expect(localStorage.getItem(cohortKey)).toBe("treatment");
    expect(localStorage.getItem(dismissedKey)).toBeNull();
    expect(localStorage.getItem(preferenceKey)).toBe("contextual");
    expect(openSpy).not.toHaveBeenCalled();
    expect(window.location.href).toBe(initialLocation);
  });

  test.each([
    ["missing", undefined],
    ["script", "javascript:alert(1)"],
    ["credentials", "https://user:secret@example.com/"],
    ["insecure", "http://example.com/"],
  ])("%s destination keeps the pilot CTA hidden", async (_case, override) => {
    configureOverride(override);
    await render(Page);
    expect(pilotLink()).toBeUndefined();
    expect(trackEvent).not.toHaveBeenCalled();
    expect(openSpy).not.toHaveBeenCalled();
    expect(localStorage.getItem(cohortKey)).toBe("treatment");
    expect(localStorage.getItem(dismissedKey)).toBeNull();
  });;
});

test.each([
  ["control", "control", null],
  ["dismissed treatment", "treatment", "true"],
])("Home preserves %s suppression", async (_name, cohort, dismissed) => {
  configureOverride("https://example.com/pilot");
  localStorage.setItem(cohortKey, cohort);
  if (dismissed) localStorage.setItem(dismissedKey, dismissed);
  await render(Home);
  expect(pilotLink()).toBeUndefined();
  expect(trackEvent).not.toHaveBeenCalled();
  expect(openSpy).not.toHaveBeenCalled();
  expect(localStorage.getItem(cohortKey)).toBe(cohort);
  expect(localStorage.getItem(dismissedKey)).toBe(dismissed);
});

test("Home dismissal survives remount without outbound click", async () => {
  configureOverride("https://example.com/pilot");
  await render(Home);
  await click(container.querySelector('[aria-label="Dismiss Founding Member preview"]'));
  expect(pilotLink()).toBeUndefined();
  expect(localStorage.getItem(dismissedKey)).toBe("true");
  expect(trackEvent.mock.calls).toEqual([
    ["membership_offer_viewed", { experiment, placement: "home", cohort: "treatment" }],
    ["membership_offer_dismissed", { experiment, placement: "home" }],
  ]);
  await act(async () => root.render(null));
  await render(Home);
  expect(pilotLink()).toBeUndefined();
  expect(trackEvent).toHaveBeenCalledTimes(2);
  expect(sfx.click).not.toHaveBeenCalled();
  expect(openSpy).not.toHaveBeenCalled();
});

test("Home explicit interest preserves signed-in attribution", async () => {
  configureOverride("https://example.com/pilot");
  useAuth.mockReturnValue({ user: { id: "test-user" } });
  await render(Home);
  await click(pilotLink());
  expect(trackEvent).toHaveBeenLastCalledWith("founding_member_interest_clicked", {
    experiment, placement: "home", signed_in: true,
  });
});

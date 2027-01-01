import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, useNavigate } from "react-router-dom";
import RouteMetadata, { metadataForPath } from "./RouteMetadata";
import Layout from "./Layout";
import { GAMES } from "@/lib/games";
import PUBLIC_ROUTES from "@/lib/public-route-metadata.json";
import { trackEvent } from "@/lib/analytics";

jest.mock("@/context/AuthContext", () => ({ useAuth: () => ({ user: null, logout: jest.fn() }) }), { virtual: true });
jest.mock("@/lib/sound", () => ({ isSoundEnabled: () => false, setSoundEnabled: jest.fn(), sfx: { click: jest.fn(), hover: jest.fn() } }), { virtual: true });
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn(), trackPageview: jest.fn() }), { virtual: true });
let root, container, navigate, previousHead, scrollTo;
function Fixture() {
  navigate = useNavigate();
  return <><RouteMetadata /><Layout><p>Game content</p></Layout></>;
}
const mount = path => act(async () => root.render(<React.StrictMode><MemoryRouter initialEntries={[path]}><Fixture /></MemoryRouter></React.StrictMode>));
const go = path => act(async () => navigate(path));
const meta = selector => document.querySelector(selector)?.getAttribute("content");
beforeEach(() => {
  jest.clearAllMocks();
  sessionStorage.clear();
  global.IS_REACT_ACT_ENVIRONMENT = true;
  previousHead = document.head.innerHTML;
  document.head.innerHTML = '<title>Initial</title><meta name="description"><link rel="canonical"><meta property="og:title"><meta property="og:description"><meta property="og:url"><meta name="twitter:title"><meta name="twitter:description">';
  scrollTo = window.scrollTo;
  window.scrollTo = jest.fn();
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  document.head.innerHTML = previousHead;
  window.scrollTo = scrollTo;
  sessionStorage.clear();
});
test("real router preserves canonical metadata for all game and public directory URLs", async () => {
  await mount("/");
  const cases = [...GAMES.map(g => [g.path, g.name + " Online | RMC CLASSICS"]),
    ...Object.entries(PUBLIC_ROUTES).filter(([p]) => p !== "/").map(([p, m]) => [p, m.title])];
  expect(cases).toHaveLength(21);
  for (const [path, title] of cases) {
    await go(path + "/");
    expect(document.title).toBe(title);
    expect(meta('meta[property="og:title"]')).toBe(title);
    expect(meta('meta[name="twitter:title"]')).toBe(title);
    expect(meta('meta[name="description"]')).toBe(meta('meta[property="og:description"]'));
    expect(meta('meta[name="robots"]')).toBe("index,follow");
    expect(document.querySelector('link[rel="canonical"]').getAttribute("href")).toBe("https://rmcclassics.com" + path);
    expect(meta('meta[property="og:url"]')).toBe("https://rmcclassics.com" + path);
    await go(path);
    expect(document.title).toBe(title);
    expect(document.querySelectorAll('meta[name="robots"]')).toHaveLength(1);
  }
});
test("private and malformed paths stay noindex after a public page", async () => {
  await mount("/play/memory");
  for (const path of ["/profile/", "/account/", "/battle/private-room/", "/login/", "/play/memory/extra", "/privacy/extra", "/unknown/"]) {
    await go(path);
    expect(meta('meta[name="robots"]')).toBe("noindex,nofollow");
    expect(meta('meta[property="og:url"]')).toBe("https://rmcclassics.com/");
    expect(meta('meta[property="og:url"]')).not.toContain("private-room");
  }
});
test("redirected referrals are counted once per game across slash variants and StrictMode", async () => {
  await mount("/play/memory/?ref=player-share&ignored=private");
  expect(trackEvent).toHaveBeenCalledTimes(1);
  expect(trackEvent).toHaveBeenLastCalledWith("game_referral_landing", { game_id: "memory", referral_source: "player_share" });
  await go("/play/memory?ref=player-share");
  await go("/library");
  await go("/play/memory/?ref=player-share");
  expect(trackEvent).toHaveBeenCalledTimes(1);
  await go("/play/spades/?ref=player-share");
  expect(trackEvent).toHaveBeenCalledTimes(2);
  expect(trackEvent).toHaveBeenLastCalledWith("game_referral_landing", { game_id: "spades", referral_source: "player_share" });
});
test("unattributed, private and malformed URLs do not create referral events", async () => {
  await mount("/play/memory/");
  for (const path of ["/play/memory/?ref=other", "/profile/?ref=player-share", "/play/memory/extra?ref=player-share"]) await go(path);
  expect(trackEvent).not.toHaveBeenCalled();
});

test("raw malformed paths fail closed before router normalization", () => {
  for (const path of ["/play/memory//", "/privacy//", "//play/memory", "/play/memory/../spades"]) {
    expect(metadataForPath(path).robots).toBe("noindex,nofollow");
    expect(metadataForPath(path).canonicalPath).toBe("/");
  }
});

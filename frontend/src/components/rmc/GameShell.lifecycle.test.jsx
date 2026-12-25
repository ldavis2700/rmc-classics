import React, { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import GameShell from "./GameShell";
import { share } from "@/lib/native";
import { trackEvent } from "@/lib/analytics";
import { toast } from "sonner";

// Real React, router, GameShell and public URL builder; no external sends.
jest.mock("@/lib/native", () => ({ share: jest.fn() }), { virtual: true });
jest.mock("@/lib/sound", () => ({ sfx: { click: jest.fn() } }), { virtual: true });
jest.mock("@/lib/analytics", () => ({ trackEvent: jest.fn() }), { virtual: true });
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }), { virtual: true });

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
let root, container, navigate, publicUrl;
function Fixture() {
  navigate = useNavigate();
  const { pathname } = useLocation();
  if (pathname === "/library") return <p data-testid="library">Library</p>;
  return <GameShell title={pathname === "/play/spades" ? "Spades" : "Memory Match"}><p>Game</p></GameShell>;
}
const button = () => container.querySelector('[data-testid="game-share"]');
const render = (initialPath = "/play/memory") => act(async () => root.render(
  <React.StrictMode><MemoryRouter initialEntries={[initialPath]}><Fixture /></MemoryRouter></React.StrictMode>
));
const click = () => act(async () => button().click());
const settle = (request, outcome) => act(async () => {
  if (outcome === "reject") request.reject(Error("private transport detail"));
  else request.resolve(outcome);
});
const expectSilent = () => {
  expect(toast.success).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
  expect(trackEvent).not.toHaveBeenCalled();
};
beforeEach(() => {
  jest.resetAllMocks();
  publicUrl = process.env.REACT_APP_PUBLIC_APP_URL;
  delete process.env.REACT_APP_PUBLIC_APP_URL;
  global.IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  container.remove();
  if (publicUrl === undefined) delete process.env.REACT_APP_PUBLIC_APP_URL;
  else process.env.REACT_APP_PUBLIC_APP_URL = publicUrl;
});

test.each(["/play/memory", "/play/memory/"])("StrictMode Share on %s locks immediately and forwards the canonical public payload once", async initialPath => {
  const request = deferred();
  share.mockReturnValue(request.promise);
  await render(initialPath);
  await act(async () => { button().click(); button().click(); });
  expect(share).toHaveBeenCalledTimes(1);
  expect(share).toHaveBeenCalledWith({
    title: "Memory Match Online | RMC CLASSICS",
    text: "Play Memory Match online at RMC CLASSICS.",
    url: "https://rmcclassics.com/play/memory?ref=player-share",
    dialogTitle: "Share Memory Match",
  });
  expect(button().disabled).toBe(true);
  expect(button().getAttribute("aria-busy")).toBe("true");
  expectSilent();
  await settle(request, true);
  expect(button().disabled).toBe(false);
  expect(button().getAttribute("aria-busy")).toBe("false");
  expect(toast.success).toHaveBeenCalledTimes(1);
  expect(trackEvent).toHaveBeenCalledTimes(1);
  expect(trackEvent).toHaveBeenCalledWith("game_share_completed", { game_id: "memory", share_method: "native_web_or_clipboard" });
});

test.each([true, false, null, "reject"])("router navigation suppresses stale completion %s and enables a new game share", async outcome => {
  const request = deferred();
  share.mockReturnValueOnce(request.promise).mockResolvedValueOnce(null);
  await render();
  await click();
  await act(async () => navigate("/play/spades"));
  expect(button().disabled).toBe(true);
  await click();
  expect(share).toHaveBeenCalledTimes(1);
  await settle(request, outcome);
  expectSilent();
  expect(button().disabled).toBe(false);
  await click();
  expect(share).toHaveBeenCalledTimes(2);
  expect(share.mock.calls[1][0].url).toBe("https://rmcclassics.com/play/spades?ref=player-share");
  expectSilent();
});

test("Back link unmounts GameShell and suppresses late success", async () => {
  const request = deferred();
  share.mockReturnValue(request.promise);
  await render();
  await click();
  await act(async () => container.querySelector('[data-testid="game-back"]').click());
  expect(container.querySelector('[data-testid="library"]')).not.toBeNull();
  expect(button()).toBeNull();
  await settle(request, true);
  expectSilent();
});

test.each([false, "reject"])("failed share %s displays a generic error and permits retry", async outcome => {
  const request = deferred();
  share.mockReturnValueOnce(request.promise).mockResolvedValueOnce(null);
  await render();
  await click();
  await settle(request, outcome);
  expect(toast.error).toHaveBeenCalledWith("Couldn't share or copy the game link");
  expect(toast.success).not.toHaveBeenCalled();
  expect(trackEvent).not.toHaveBeenCalled();
  expect(button().disabled).toBe(false);
  await click();
  expect(share).toHaveBeenCalledTimes(2);
  expect(toast.error).toHaveBeenCalledTimes(1);
});

test("cancel is silent and clears the busy state", async () => {
  const request = deferred();
  share.mockReturnValue(request.promise);
  await render();
  await click();
  await settle(request, null);
  expectSilent();
  expect(button().disabled).toBe(false);
  expect(button().getAttribute("aria-busy")).toBe("false");
});

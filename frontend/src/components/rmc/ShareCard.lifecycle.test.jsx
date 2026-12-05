import React, { act } from "react";
import { createRoot } from "react-dom/client";
import ShareCard from "./ShareCard";
import { share } from "@/lib/native";
import { toast } from "sonner";

// Keep the real React and Radix dialog, portal, focus handling and buttons.
// Only platform operations and unrelated sound/URL services are simulated.
jest.mock("@/components/ui/dialog", () => require("../ui/dialog"), { virtual: true });
jest.mock("@/lib/utils", () => require("../../lib/utils"), { virtual: true });
jest.mock("@/lib/native", () => ({ share: jest.fn(), haptic: jest.fn() }), { virtual: true });
jest.mock("@/lib/sound", () => ({ sfx: { click: jest.fn() } }), { virtual: true });
jest.mock("@/lib/routes", () => ({ publicGameShareUrl: p => `https://example.test${p}` }), { virtual: true });
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }), { virtual: true });

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
let root, container, props, clipboardDescriptor, writeText;
const button = id => document.querySelector(`[data-testid="${id}"]`);
const render = async (next = {}) => {
  props = { ...props, ...next };
  await act(async () => root.render(<React.StrictMode><ShareCard {...props} /></React.StrictMode>));
};
const click = async id => act(async () => button(id).click());
const settle = async (request, value) => act(async () => request.resolve(value));
const reject = async request => act(async () => request.reject(Error("private transport detail")));
const expectIdle = () => {
  expect(button("share-native-btn").disabled).toBe(false);
  expect(button("share-copy-btn").disabled).toBe(false);
};
beforeEach(() => {
  jest.resetAllMocks();
  global.IS_REACT_ACT_ENVIRONMENT = true;
  clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, "clipboard");
  writeText = jest.fn();
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  props = { open: true, onClose: jest.fn(), game: { name: "Spades", path: "/spades", color: "#00ffff", accent: "#ffffff" }, won: true, statLabel: "Score", statValue: 120 };
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  container.remove();
  if (clipboardDescriptor) Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
  else delete navigator.clipboard;
  jest.useRealTimers();
});

test("StrictMode dialog locks both real buttons for repeated same-event clicks", async () => {
  const request = deferred();
  share.mockReturnValue(request.promise);
  await render();
  await act(async () => {
    button("share-native-btn").click();
    button("share-native-btn").click();
    button("share-copy-btn").click();
  });
  expect(share).toHaveBeenCalledTimes(1);
  expect(writeText).not.toHaveBeenCalled();
  for (const id of ["share-native-btn", "share-copy-btn"]) {
    expect(button(id).disabled).toBe(true);
    expect(button(id).getAttribute("aria-busy")).toBe("true");
  }
  expect(button("share-close-btn").disabled).toBe(false);
  await settle(request, true);
  expectIdle();
  expect(toast.success).toHaveBeenCalledTimes(1);
});

test.each(["success", "failure", "reject"])("closing and reopening suppresses pending share %s", async outcome => {
  const request = deferred();
  share.mockReturnValueOnce(request.promise).mockResolvedValueOnce(null);
  await render();
  await click("share-native-btn");
  await click("share-close-btn");
  expect(props.onClose).toHaveBeenCalledTimes(1);
  await render({ open: false });
  expect(button("share-card-modal")).toBeNull();
  await render({ open: true });
  expect(button("share-native-btn").disabled).toBe(true);
  if (outcome === "reject") await reject(request);
  else await settle(request, outcome === "success");
  expectIdle();
  expect(toast.success).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
  await click("share-native-btn");
  expect(share).toHaveBeenCalledTimes(2);
  expect(toast.success).not.toHaveBeenCalled();
});

test("Radix Escape close invalidates pending copy before parent rerender", async () => {
  const request = deferred();
  writeText.mockReturnValue(request.promise);
  await render();
  await click("share-copy-btn");
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(props.onClose).toHaveBeenCalledTimes(1);
  await settle(request);
  expect(toast.success).not.toHaveBeenCalled();
  expect(button("share-copy-btn").textContent).not.toContain("Copied");
  await render({ open: false });
});

test("copy feedback resets on close and its old timer cannot clear a new confirmation", async () => {
  writeText.mockResolvedValue(undefined);
  await render();
  jest.useFakeTimers();
  await click("share-copy-btn");
  expect(button("share-copy-btn").textContent).toContain("Copied");
  await act(async () => jest.advanceTimersByTime(1000));
  await render({ open: false });
  await render({ open: true });
  expect(button("share-copy-btn").textContent).not.toContain("Copied");
  await click("share-copy-btn");
  await act(async () => jest.advanceTimersByTime(600));
  expect(button("share-copy-btn").textContent).toContain("Copied");
  await act(async () => jest.advanceTimersByTime(1000));
  expect(button("share-copy-btn").textContent).not.toContain("Copied");
});

test("same-game refresh preserves sharing but a new displayed result invalidates feedback", async () => {
  const first = deferred(), second = deferred();
  share.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  await render();
  await click("share-native-btn");
  await render({ game: { ...props.game } });
  await settle(first, true);
  expect(toast.success).toHaveBeenCalledTimes(1);
  await click("share-native-btn");
  await render({ statValue: 240 });
  await settle(second, true);
  expect(toast.success).toHaveBeenCalledTimes(1);
  expectIdle();
});

test("unmounting the portal while copying suppresses completion feedback", async () => {
  const request = deferred();
  writeText.mockReturnValue(request.promise);
  await render();
  await click("share-copy-btn");
  await act(async () => root.unmount());
  root = null;
  await settle(request);
  expect(button("share-card-modal")).toBeNull();
  expect(toast.success).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
});

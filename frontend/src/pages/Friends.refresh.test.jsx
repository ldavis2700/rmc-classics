import { act } from "react";
import { createRoot } from "react-dom/client";
import Friends from "./Friends";
import api from "@/lib/api";

jest.mock("@/lib/api", () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), delete: jest.fn() }, formatApiErrorDetail: () => "Request failed" }));
jest.mock("@/lib/sound", () => ({ sfx: { click: jest.fn() } }));
jest.mock("react-router-dom", () => ({ Link: ({ to, children }) => <a href={to}>{children}</a> }), { virtual: true });
jest.mock("lucide-react", () => ({ UserPlus: () => null, Swords: () => null, Trash2: () => null, Users: () => null, Flag: () => null, Ban: () => null }), { virtual: true });
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }), { virtual: true });

let root, container;
const fixture = { id: "friend-fixture", name: "Fixture Player", xp: 5, total_wins: 2, online: false };
const render = () => act(async () => root.render(<Friends />));
const retry = () => [...container.querySelectorAll("button")].find(button => button.textContent === "Retry");
beforeEach(() => {
  jest.resetAllMocks(); jest.useFakeTimers(); localStorage.clear();
  localStorage.setItem("rmc_token", "fixture-token");
  container = document.createElement("div"); document.body.appendChild(container);
  root = createRoot(container); global.IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(async () => {
  await act(async () => root.unmount()); container.remove(); jest.useRealTimers();
});

test("initial network failure shows retry instead of claiming no friends, then recovers", async () => {
  api.get.mockRejectedValueOnce(new Error("offline"));
  await render();
  expect(container.querySelector('[role="status"]').textContent).toContain("unavailable");
  expect(container.textContent).not.toContain("NO FRIENDS YET");
  expect(api.get).toHaveBeenCalledTimes(1);
  api.get.mockResolvedValueOnce({ data: { friends: [fixture] } });
  await act(async () => retry().click());
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).not.toBeNull();
  expect(container.querySelector('[role="status"]')).toBeNull();
});

test("malformed initial friend entries render a recoverable error", async () => {
  api.get.mockResolvedValueOnce({ data: { friends: [{ id: "bad", name: { text: "invalid" } }] } });
  await render();
  expect(retry()).toBeDefined();
  expect(container.textContent).not.toContain("NO FRIENDS YET");
  expect(container.querySelector('[data-testid="friend-row-bad"]')).toBeNull();
});

test.each(["network", "malformed"])("%s polling failure preserves confirmed friends and marks them stale", async (kind) => {
  api.get.mockResolvedValueOnce({ data: { friends: [fixture] } }); await render();
  if (kind === "network") api.get.mockRejectedValueOnce(new Error("offline"));
  else api.get.mockResolvedValueOnce({ data: { friends: {} } });
  await act(async () => jest.advanceTimersByTime(20000));
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).not.toBeNull();
  expect(container.querySelector('[role="status"]').textContent).toContain("last confirmed list");
  let resolve;
  api.get.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  await act(async () => retry().click());
  const retrying = [...container.querySelectorAll("button")].find(button => button.textContent === "Retrying…");
  expect(retrying.disabled).toBe(true);
  expect(api.get).toHaveBeenCalledTimes(3);
  await act(async () => resolve({ data: { friends: [] } }));
  expect(container.querySelector('[role="status"]')).toBeNull();
  expect(container.textContent).toContain("NO FRIENDS YET");
});

test("confirmed empty response displays the normal empty state", async () => {
  api.get.mockResolvedValueOnce({ data: { friends: [] } }); await render();
  expect(container.textContent).toContain("NO FRIENDS YET");
  expect(container.querySelector('[role="status"]')).toBeNull();
});

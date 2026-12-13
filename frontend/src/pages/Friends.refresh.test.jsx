import { act } from "react";
import { createRoot } from "react-dom/client";
import Friends from "./Friends";
import api from "@/lib/api";

jest.mock("@/lib/api", () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), delete: jest.fn() }, formatApiErrorDetail: () => "Request failed" }));
jest.mock("@/lib/sound", () => ({ sfx: { click: jest.fn() } }));
jest.mock("react-router-dom", () => ({ Link: ({ to, children }) => <a href={to}>{children}</a> }), { virtual: true });
jest.mock("lucide-react", () => ({ UserPlus: () => null, Swords: () => null, Trash2: () => null, Users: () => null, Flag: () => null, Ban: () => null }), { virtual: true });
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }), { virtual: true });

let mockUser = { id: "account-A" };
jest.mock("@/context/AuthContext", () => ({ useAuth: () => ({ user: mockUser }) }));

let root, container;
const fixture = { id: "friend-fixture", name: "Fixture Player", xp: 5, total_wins: 2, online: false };
const render = () => act(async () => root.render(<Friends />));
const retry = () => [...container.querySelectorAll("button")].find(button => button.textContent === "Retry");
beforeEach(() => {
  jest.resetAllMocks(); jest.useFakeTimers(); localStorage.clear(); mockUser = { id: "account-A" };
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

test.each(["resolve", "reject"])("account replacement clears cached friends and ignores old refresh %s", async (outcome) => {
  api.get.mockResolvedValueOnce({ data: { friends: [fixture] } }); await render();
  let resolve, reject;
  api.get.mockReturnValueOnce(new Promise((yes, no) => { resolve = yes; reject = no; }));
  await act(async () => jest.advanceTimersByTime(20000));
  mockUser = { id: "account-B" }; localStorage.setItem("rmc_token", "fixture-token-B");
  api.get.mockResolvedValueOnce({ data: { friends: [] } }); await render();
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).toBeNull();
  await act(async () => outcome === "resolve" ? resolve({ data: { friends: [fixture] } }) : reject(new Error("offline")));
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).toBeNull();
  expect(container.querySelector('[role="status"]')).toBeNull();
  expect(container.textContent).toContain("NO FRIENDS YET");
});

test("account replacement releases old add form without letting its late completion alter the new account", async () => {
  api.get.mockResolvedValue({ data: { friends: [] } }); await render();
  const enterEmail = async email => act(async () => {
    const input = container.querySelector('[data-testid="friend-email-input"]');
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, email);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await enterEmail("first@example.test");
  let finishOld;
  api.post.mockReturnValueOnce(new Promise(done => { finishOld = done; }));
  await act(async () => container.querySelector("form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(container.querySelector('[data-testid="friend-add-btn"]').disabled).toBe(true);
  mockUser = { id: "account-B" }; localStorage.setItem("rmc_token", "fixture-token-B"); await render();
  expect(container.querySelector('[data-testid="friend-email-input"]').value).toBe("");
  expect(container.querySelector('[data-testid="friend-add-btn"]').disabled).toBe(false);
  await enterEmail("second@example.test");
  await act(async () => finishOld({ data: { ok: true, friend: fixture } }));
  expect(container.querySelector('[data-testid="friend-email-input"]').value).toBe("second@example.test");
  expect(container.querySelector('[data-testid="friend-add-btn"]').disabled).toBe(false);
  expect(api.get).toHaveBeenCalledTimes(2);
  api.post.mockResolvedValueOnce({ data: { ok: true, friend: fixture } });
  await act(async () => container.querySelector("form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(container.querySelector('[data-testid="friend-email-input"]').value).toBe("");
});

test("refreshing the same account identity preserves its confirmed list", async () => {
  api.get.mockResolvedValueOnce({ data: { friends: [fixture] } }); await render();
  mockUser = { id: "account-A", xp: 10 }; await render();
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).not.toBeNull();
  expect(api.get).toHaveBeenCalledTimes(1);
});

test.each(["resolve", "reject"])("same-account token replacement releases a settled add (%s) without applying stale results", async outcome => {
  api.get.mockResolvedValue({ data: { friends: [fixture] } }); await render();
  const input = container.querySelector('[data-testid="friend-email-input"]');
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(input, "pending@example.test");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  let resolve, reject;
  api.post.mockReturnValueOnce(new Promise((yes, no) => { resolve = yes; reject = no; }));
  await act(async () => container.querySelector("form").dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
  expect(container.querySelector('[data-testid="friend-add-btn"]').disabled).toBe(true);
  localStorage.setItem("rmc_token", "replacement-token"); mockUser = { id: "account-A", xp: 12 }; await render();
  await act(async () => outcome === "resolve" ? resolve({ data: { ok: true, friend: fixture } }) : reject(new Error("offline")));
  expect(container.querySelector('[data-testid="friend-add-btn"]').disabled).toBe(false);
  expect(input.value).toBe("pending@example.test");
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).not.toBeNull();
  expect(api.get).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledTimes(1);
});

test.each(["resolve", "reject"])("token replacement during initial refresh offers retry after %s", async outcome => {
  let resolve, reject;
  api.get.mockReturnValueOnce(new Promise((yes, no) => { resolve = yes; reject = no; }));
  await render();
  expect(container.textContent).toContain("LOADING…");
  localStorage.setItem("rmc_token", "replacement-token"); mockUser = { id: "account-A", xp: 12 }; await render();
  await act(async () => outcome === "resolve" ? resolve({ data: { friends: [fixture] } }) : reject(new Error("offline")));
  expect(container.textContent).not.toContain("LOADING…");
  expect(container.textContent).not.toContain("NO FRIENDS YET");
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).toBeNull();
  expect(retry().disabled).toBe(false);
  expect(api.get).toHaveBeenCalledTimes(1);
  api.get.mockResolvedValueOnce({ data: { friends: [fixture] } });
  await act(async () => retry().click());
  expect(container.querySelector('[data-testid="friend-row-friend-fixture"]')).not.toBeNull();
  expect(container.querySelector('[role="status"]')).toBeNull();
  expect(api.get).toHaveBeenCalledTimes(2);
});

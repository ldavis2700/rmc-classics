import React, { act } from "react";
import { createRoot } from "react-dom/client";
import BattlePlay from "./BattlePlay";
import api from "@/lib/api";
import { toast } from "sonner";
import { useAuth } from "@/context/AuthContext";
import { useParams, useNavigate } from "react-router-dom";

jest.mock("@/lib/api", () => ({ __esModule: true, default: { post: jest.fn(), get: jest.fn() }, formatApiErrorDetail: (detail) => detail }), { virtual: true });
jest.mock("@/context/AuthContext", () => ({ useAuth: jest.fn() }), { virtual: true });
jest.mock("@/lib/sound", () => ({ sfx: { click: jest.fn(), drop: jest.fn(), win: jest.fn(), lose: jest.fn() } }), { virtual: true });
jest.mock("@/lib/native", () => ({ share: jest.fn() }), { virtual: true });
jest.mock("@/lib/routes", () => ({ publicBattleInviteUrl: (id) => `https://example.test/battle/${id}` }), { virtual: true });
jest.mock("sonner", () => ({ toast: { error: jest.fn(), success: jest.fn() } }), { virtual: true });
jest.mock("lucide-react", () => ({ ArrowLeft: () => null, Copy: () => null, Share2: () => null, Swords: () => null }), { virtual: true });
jest.mock("react-router-dom", () => ({ useParams: jest.fn(), useNavigate: jest.fn(), Link: ({ to, children, ...props }) => <a href={to} {...props}>{children}</a> }), { virtual: true });

const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
const room = (id, extra = {}) => ({ id, host_id: "host", host_name: "Host", guest_id: "guest", guest_name: "Guest", status: "playing", turn: "host", board: Array.from({ length: 6 }, () => Array(7).fill(0)), moves: 0, ...extra });
const failure = { response: { data: { detail: "Old room unavailable" } } };
let root, container, sockets, navigate, originalWebSocket;
const render = async (id = "A", user = { id: "host" }) => {
  useParams.mockReturnValue({ roomId: id });
  useAuth.mockReturnValue({ user });
  await act(async () => root.render(<BattlePlay />));
};
const settle = async (pending, data) => act(async () => pending.resolve({ data }));
const reject = async (pending) => act(async () => pending.reject(failure));
const click = async (id) => act(async () => container.querySelector(`[data-testid="${id}"]`).click());
const expectRoom = (id) => expect(container.querySelector('[data-testid="battle-room-id"]')?.textContent).toBe(id);
beforeEach(() => {
  jest.resetAllMocks();
  jest.useFakeTimers();
  global.IS_REACT_ACT_ENVIRONMENT = true;
  sockets = [];
  originalWebSocket = global.WebSocket;
  global.WebSocket = class {
    static OPEN = 1;
    readyState = 0;
    constructor(url) { this.url = url; sockets.push(this); }
    close = jest.fn();
    send = jest.fn();
  };
  navigate = jest.fn();
  useNavigate.mockReturnValue(navigate);
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount());
  container.remove();
  global.WebSocket = originalWebSocket;
  jest.useRealTimers();
});

test.each(["success", "failure"])("late join %s cannot replace the next room", async (outcome) => {
  const old = deferred();
  api.post.mockReturnValueOnce(old.promise).mockResolvedValueOnce({ data: room("B") });
  await render();
  await render("B");
  expectRoom("B");
  if (outcome === "success") await settle(old, room("A", { rematch_id: "OLD-REMATCH" }));
  else await reject(old);
  await act(async () => jest.advanceTimersByTime(1000));
  expectRoom("B");
  expect(navigate).not.toHaveBeenCalled();
  expect(sockets).toHaveLength(1);
});

test("new room clears old error and waits for its own join before connecting", async () => {
  const next = deferred();
  api.post.mockRejectedValueOnce(failure).mockReturnValueOnce(next.promise);
  await render();
  expect(container.textContent).toContain("Old room unavailable");
  await render("B");
  expect(container.textContent).toContain("LOADING BATTLE");
  expect(sockets).toHaveLength(0);
  await settle(next, room("B"));
  expectRoom("B");
  expect(sockets).toHaveLength(1);
});

test("old socket events and rematch timer cannot affect a pending next room", async () => {
  const next = deferred();
  api.post.mockResolvedValueOnce({ data: room("A", { rematch_id: "OLD-REMATCH" }) }).mockReturnValueOnce(next.promise);
  await render();
  const oldSocket = sockets[0];
  await render("B");
  expect(oldSocket.close).toHaveBeenCalled();
  expect(sockets).toHaveLength(1);
  await act(async () => {
    oldSocket.onmessage({ data: JSON.stringify({ type: "state", room: room("A", { rematch_id: "STALE" }) }) });
    oldSocket.onmessage({ data: JSON.stringify({ type: "error", detail: "stale socket error" }) });
    oldSocket.onclose();
    jest.advanceTimersByTime(4000);
  });
  expect(container.textContent).toContain("LOADING BATTLE");
  expect(navigate).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
  expect(api.get).not.toHaveBeenCalled();
  await settle(next, room("B"));
  expectRoom("B");
  expect(sockets).toHaveLength(2);
});

test.each(["success", "failure"])("late rematch %s cannot navigate or notify after leaving", async (outcome) => {
  const old = deferred();
  api.post.mockResolvedValueOnce({ data: room("A", { status: "ended", winner: "host" }) }).mockReturnValueOnce(old.promise).mockResolvedValueOnce({ data: room("B") });
  await render();
  await click("battle-rematch-btn");
  await render("B");
  if (outcome === "success") await settle(old, room("OLD-REMATCH"));
  else await reject(old);
  expectRoom("B");
  expect(navigate).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
});

test.each([["move", "success"], ["move", "failure"], ["poll", "success"], ["poll", "failure"]])("late %s %s cannot affect the next room", async (kind, outcome) => {
  const old = deferred();
  api.post.mockResolvedValueOnce({ data: room("A") });
  await render();
  if (kind === "move") {
    api.post.mockReturnValueOnce(old.promise);
    await click("battle-drop-0");
  } else {
    api.get.mockReturnValueOnce(old.promise);
    await act(async () => { sockets[0].onclose(); jest.advanceTimersByTime(3000); });
    expect(api.get).toHaveBeenCalledWith("/battle/A");
  }
  api.post.mockResolvedValueOnce({ data: room("B") });
  await render("B");
  if (outcome === "success") await settle(old, room("A", { rematch_id: "STALE" }));
  else await reject(old);
  await act(async () => jest.advanceTimersByTime(1000));
  expectRoom("B");
  expect(navigate).not.toHaveBeenCalled();
  expect(toast.error).not.toHaveBeenCalled();
});

test("StrictMode replay ignores the first join and preserves the active socket", async () => {
  const old = deferred(), current = deferred();
  api.post.mockReturnValueOnce(old.promise).mockReturnValueOnce(current.promise);
  useParams.mockReturnValue({ roomId: "A" });
  useAuth.mockReturnValue({ user: { id: "host" } });
  await act(async () => root.render(<React.StrictMode><BattlePlay /></React.StrictMode>));
  await settle(current, room("A"));
  await reject(old);
  expectRoom("A");
  expect(sockets).toHaveLength(1);
  await act(async () => sockets[0].onmessage({ data: JSON.stringify({ type: "state", room: room("A", { moves: 7 }) }) }));
  expect(container.textContent).toContain("Moves: 7");
});

test("account change isolates pending joins while same-account refresh preserves the session", async () => {
  const old = deferred(), next = deferred();
  api.post.mockReturnValueOnce(old.promise).mockReturnValueOnce(next.promise);
  await render();
  await render("A", { id: "guest" });
  await settle(old, room("A"));
  expect(container.textContent).toContain("LOADING BATTLE");
  expect(sockets).toHaveLength(0);
  await settle(next, room("A"));
  expectRoom("A");
  await render("A", { id: "guest", coins: 2 });
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(sockets).toHaveLength(1);
});

test("current-room rematch still navigates and current join failure still displays", async () => {
  api.post.mockResolvedValueOnce({ data: room("A", { status: "ended" }) }).mockResolvedValueOnce({ data: room("NEW") });
  await render();
  await click("battle-rematch-btn");
  expect(navigate).toHaveBeenCalledWith("/battle/NEW");
  api.post.mockRejectedValueOnce(failure);
  await render("B");
  expect(container.textContent).toContain("Old room unavailable");
});

test.each(["success", "failure"])("reconnected socket supersedes an in-flight poll %s and stops polling", async (outcome) => {
  const pending = deferred();
  api.post.mockResolvedValueOnce({ data: room("A") });
  api.get.mockReturnValueOnce(pending.promise);
  await render();
  await act(async () => { sockets[0].onclose(); jest.advanceTimersByTime(3000); });
  expect(api.get).toHaveBeenCalledTimes(1);
  const recovered = sockets[1];
  await act(async () => {
    recovered.readyState = WebSocket.OPEN;
    recovered.onopen();
    recovered.onmessage({ data: JSON.stringify({ type: "state", room: room("A", { moves: 9 }) }) });
  });
  if (outcome === "success") await settle(pending, room("A", { moves: 2 }));
  else await reject(pending);
  expect(container.textContent).toContain("Moves: 9");
  expect(container.textContent).not.toContain("Old room unavailable");
  await act(async () => jest.advanceTimersByTime(6000));
  expect(api.get).toHaveBeenCalledTimes(1);
  // Another outage must start a new fallback interval after the first was cleared.
  api.get.mockResolvedValue({ data: room("A", { moves: 10 }) });
  await act(async () => { recovered.readyState = 3; recovered.onclose(); jest.advanceTimersByTime(3000); });
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(container.textContent).toContain("Moves: 10");
});

test("closed socket events cannot replace a reconnected socket state", async () => {
  api.post.mockResolvedValueOnce({ data: room("A") });
  await render();
  const old = sockets[0];
  await act(async () => { old.onclose(); jest.advanceTimersByTime(2500); });
  await act(async () => {
    sockets[1].readyState = WebSocket.OPEN;
    sockets[1].onopen();
    sockets[1].onmessage({ data: JSON.stringify({ type: "state", room: room("A", { moves: 8 }) }) });
    old.onmessage({ data: JSON.stringify({ type: "state", room: room("A", { moves: 1 }) }) });
    old.onclose();
    jest.advanceTimersByTime(3000);
  });
  expect(container.textContent).toContain("Moves: 8");
  expect(container.textContent).toContain("LIVE");
  expect(api.get).not.toHaveBeenCalled();
  expect(sockets).toHaveLength(2);
});

test("overlapping fallback polls cannot apply an older response last", async () => {
  const first = deferred(), second = deferred();
  api.post.mockResolvedValueOnce({ data: room("A") });
  api.get.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  await render();
  await act(async () => { sockets[0].onclose(); jest.advanceTimersByTime(6000); });
  expect(api.get).toHaveBeenCalledTimes(2);
  await settle(second, room("A", { moves: 6 }));
  await settle(first, room("A", { moves: 3 }));
  expect(container.textContent).toContain("Moves: 6");
});

test("a valid recovered socket state clears a fallback error", async () => {
  api.post.mockResolvedValueOnce({ data: room("A") });
  api.get.mockRejectedValueOnce(failure);
  await render();
  await act(async () => { sockets[0].onclose(); jest.advanceTimersByTime(3000); });
  expect(container.textContent).toContain("Old room unavailable");
  await act(async () => {
    sockets[1].readyState = WebSocket.OPEN;
    sockets[1].onopen();
    sockets[1].onmessage({ data: JSON.stringify({ type: "state", room: room("A", { moves: 4 }) }) });
  });
  expectRoom("A");
  expect(container.textContent).toContain("Moves: 4");
  expect(container.textContent).not.toContain("Old room unavailable");
});


test.each(['http', 'socket'])('move on %s carries the displayed board revision', async (transport) => {
  api.post.mockResolvedValueOnce({ data: room('A', { moves: 4 }) });
  await render();
  if (transport === 'socket') {
    await act(async () => {
      sockets[0].readyState = WebSocket.OPEN;
      sockets[0].onopen();
    });
  } else {
    api.post.mockResolvedValueOnce({ data: room('A', { moves: 5, turn: 'guest' }) });
  }
  await click('battle-drop-2');
  if (transport === 'socket') {
    expect(JSON.parse(sockets[0].send.mock.calls[0][0])).toEqual({ type: 'move', col: 2, expected_revision: 4 });
    expect(api.post).toHaveBeenCalledTimes(1);
  } else {
    expect(api.post).toHaveBeenLastCalledWith('/battle/A/move', { col: 2, expected_revision: 4 });
  }
});

test('late HTTP move response cannot rewind a newer socket board', async () => {
  const pending = deferred();
  api.post.mockResolvedValueOnce({ data: room('A') }).mockReturnValueOnce(pending.promise);
  await render();
  await click('battle-drop-0');
  await act(async () => {
    sockets[0].readyState = WebSocket.OPEN;
    sockets[0].onopen();
    sockets[0].onmessage({ data: JSON.stringify({ type: 'state', room: room('A', { moves: 2 }) }) });
  });
  await settle(pending, room('A', { moves: 1, turn: 'guest' }));
  expect(container.textContent).toContain('Moves: 2');
  await click('battle-drop-1');
  expect(JSON.parse(sockets[0].send.mock.calls[0][0])).toEqual({ type: 'move', col: 1, expected_revision: 2 });
});

test.each(['success', 'failure'])('successful HTTP move supersedes pending poll %s without stopping future polling', async (outcome) => {
  const pending = deferred();
  api.post.mockResolvedValueOnce({ data: room('A') });
  api.get.mockReturnValueOnce(pending.promise);
  await render();
  await act(async () => { sockets[0].onclose(); jest.advanceTimersByTime(3000); });
  expect(api.get).toHaveBeenCalledTimes(1);
  api.post.mockResolvedValueOnce({ data: room('A', { moves: 1, turn: 'guest' }) });
  await click('battle-drop-2');
  if (outcome === 'success') await settle(pending, room('A'));
  else await reject(pending);
  expect(container.textContent).toContain('Moves: 1');
  expect(container.textContent).not.toContain('Old room unavailable');
  api.get.mockResolvedValue({ data: room('A', { moves: 2 }) });
  await act(async () => jest.advanceTimersByTime(3000));
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(container.textContent).toContain('Moves: 2');
});

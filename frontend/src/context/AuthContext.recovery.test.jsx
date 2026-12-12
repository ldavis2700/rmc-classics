import { act } from "react";
import { createRoot } from "react-dom/client";
import { AuthProvider, useAuth } from "./AuthContext";
import AccountRecoveryGate from "@/components/rmc/AccountRecoveryGate";
import api from "@/lib/api";
import { configureIAP, suspendIAP } from "@/lib/iap";
import { submitLeaderboardScore } from "@/lib/gameCenter";

jest.mock("@/lib/api", () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn(), delete: jest.fn() }, formatApiErrorDetail: () => "Request failed" }));
jest.mock("@/lib/iap", () => ({ configureIAP: jest.fn(), suspendIAP: jest.fn() }));
jest.mock("@/lib/gameCenter", () => ({ signInGameCenter: jest.fn(), submitLeaderboardScore: jest.fn() }));
let mockPath = "/play/chess";
jest.mock("react-router-dom", () => ({
  useLocation: () => ({ pathname: mockPath }), useNavigate: () => jest.fn(),
  Link: ({ to, children }) => <a href={to}>{children}</a>,
}), { virtual: true });
jest.mock("lucide-react", () => ({ Trash2: () => null, ShieldAlert: () => null }), { virtual: true });
jest.mock("sonner", () => ({ toast: { success: jest.fn(), error: jest.fn() } }), { virtual: true });

let root, container, auth;
const pending = { id: "A", email: "fixture@example.com", account_deletion_pending: true };
function Probe() {
  auth = useAuth();
  return <AccountRecoveryGate><div data-testid="game">Game content</div></AccountRecoveryGate>;
}
const render = async () => act(async () => root.render(<AuthProvider><Probe /></AuthProvider>));
beforeEach(() => {
  jest.resetAllMocks(); localStorage.clear(); mockPath = "/play/chess";
  configureIAP.mockResolvedValue(undefined);
  api.get.mockResolvedValue({ data: { user: pending } });
  api.post.mockResolvedValue({ data: { user: pending, token: "fixture-token" } });
  container = document.createElement("div"); document.body.appendChild(container);
  root = createRoot(container); global.IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(async () => { await act(async () => root.unmount()); container.remove(); });

test("pending login mounts recovery form, suspends purchases, rejects score, and permits sign-out", async () => {
  await render(); suspendIAP.mockClear();
  await act(async () => { expect((await auth.login("a", "b", true)).ok).toBe(true); });
  expect(container.textContent).toContain("Finish account deletion");
  expect(container.querySelector('[data-testid="delete-account-password-input"]')).not.toBeNull();
  expect(container.querySelector('[data-testid="game"]')).toBeNull();
  expect(configureIAP).not.toHaveBeenCalled();
  expect(suspendIAP).toHaveBeenCalled();
  api.post.mockClear();
  expect((await auth.submitScore({ score: 1 })).ok).toBe(false);
  expect(api.post).not.toHaveBeenCalled();
  await act(async () => [...container.querySelectorAll("button")].find(b => b.textContent === "Sign out").click());
  expect(localStorage.getItem("rmc_token")).toBeNull();
  expect(container.querySelector('[data-testid="game"]')).not.toBeNull();
});
test.each(["/privacy", "/terms", "/support"])("pending refresh keeps %s route accessible", async path => {
  mockPath = path; localStorage.setItem("rmc_token", "fixture-token");
  await render();
  expect(auth.user.account_deletion_pending).toBe(true);
  expect(container.querySelector('[data-testid="game"]')).not.toBeNull();
  expect(configureIAP).not.toHaveBeenCalled();
});
test.each([401, 500, null])("failed deletion (%s) refreshes state and permits an explicit retry", async status => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", account_deletion_pending: false } } });
  await render();
  expect(container.querySelector('[data-testid="game"]')).not.toBeNull();
  api.delete.mockRejectedValueOnce(status ? { response: { status } } : new Error("offline"));
  let result;
  await act(async () => { result = await auth.deleteAccount("fixture-password"); });
  expect(result.ok).toBe(false);
  expect(auth.user.account_deletion_pending).toBe(true);
  expect(localStorage.getItem("rmc_token")).toBe("fixture-token");
  expect(container.textContent).toContain("Finish account deletion");
  api.delete.mockResolvedValueOnce({ data: { deleted: true } });
  await act(async () => { result = await auth.deleteAccount("fixture-password"); });
  expect(result.ok).toBe(true);
  expect(auth.user).toBeNull();
  expect(localStorage.getItem("rmc_token")).toBeNull();
});
test("lost deletion response followed by missing account clears session", async () => {
  localStorage.setItem("rmc_token", "fixture-token"); await render();
  api.delete.mockRejectedValueOnce(new Error("offline"));
  api.get.mockRejectedValueOnce({ response: { status: 401 } });
  await act(async () => { await auth.deleteAccount("fixture-password"); });
  expect(auth.user).toBeNull();
  expect(localStorage.getItem("rmc_token")).toBeNull();
});
test("late failed deletion from A does not refresh or replace newly signed-in B", async () => {
  localStorage.setItem("rmc_token", "fixture-token"); await render();
  let reject;
  api.delete.mockReturnValueOnce(new Promise((_, no) => { reject = no; }));
  let deletion;
  await act(async () => { deletion = auth.deleteAccount("fixture-password"); });
  api.post.mockResolvedValueOnce({ data: { token: "B-token", user: { id: "B" } } });
  await act(async () => { await auth.login("b", "b", true); });
  api.get.mockClear();
  await act(async () => { reject(new Error("offline")); await deletion; });
  expect(api.get).not.toHaveBeenCalled();
  expect(auth.user.id).toBe("B");
  expect(localStorage.getItem("rmc_token")).toBe("B-token");
  expect(container.querySelector('[data-testid="game"]')).not.toBeNull();
  expect(configureIAP).toHaveBeenCalledWith("B");
});

test.each([503, null])("failed reconciliation (%s) preserves session without repeating deletion", async status => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A" } } });
  await render();
  api.delete.mockRejectedValueOnce(new Error("lost response"));
  api.get.mockRejectedValueOnce(status ? { response: { status } } : new Error("offline"));
  await act(async () => { expect((await auth.deleteAccount("fixture-password")).ok).toBe(false); });
  expect(localStorage.getItem("rmc_token")).toBe("fixture-token");
  expect(auth.user.id).toBe("A");
  expect(auth.refreshError).toContain("Unable to refresh");
  expect(api.delete).toHaveBeenCalledTimes(1);
});

test("score conflict refreshes the rendered balance without retrying the score", async () => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", freezes_available: 2 } } });
  await render();
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", freezes_available: 7 } } });
  api.post.mockRejectedValueOnce({ response: { status: 409, data: { detail: "Game progress changed; please retry" } } });
  let result;
  await act(async () => { result = await auth.submitScore({ game_id: "chess", score: 1 }); });
  expect(result.ok).toBe(false);
  expect(auth.user.freezes_available).toBe(7);
  expect(localStorage.getItem("rmc_token")).toBe("fixture-token");
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(submitLeaderboardScore).not.toHaveBeenCalled();
  expect(suspendIAP).not.toHaveBeenCalled();
  // Only a new explicit call sends another score; the rejected score earned nothing.
  api.post.mockResolvedValueOnce({ data: { user: { id: "A", freezes_available: 7, xp: 20 }, xp_gained: 20 } });
  await act(async () => { result = await auth.submitScore({ game_id: "chess", score: 1 }); });
  expect(result.ok).toBe(true);
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(submitLeaderboardScore).toHaveBeenCalledTimes(1);
});

test.each([409, 500, null])("failed score reconciliation (%s) preserves account and exposes refresh error", async status => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", freezes_available: 2 } } });
  await render();
  api.get.mockRejectedValueOnce({ response: { status: 503 } });
  api.post.mockRejectedValueOnce(status ? { response: { status } } : new Error("offline"));
  await act(async () => { expect((await auth.submitScore({ game_id: "chess", score: 1 })).ok).toBe(false); });
  expect(auth.user.freezes_available).toBe(2);
  expect(auth.refreshError).toContain("Unable to refresh");
  expect(localStorage.getItem("rmc_token")).toBe("fixture-token");
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(submitLeaderboardScore).not.toHaveBeenCalled();
});

test.each([409, 500, null])("late score failure (%s) does not refresh a newly signed-in account", async status => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A" } } });
  await render();
  let reject, scoreRequest;
  api.post.mockReturnValueOnce(new Promise((_, no) => { reject = no; }));
  await act(async () => { scoreRequest = auth.submitScore({ game_id: "chess", score: 1 }); });
  api.post.mockResolvedValueOnce({ data: { token: "B-token", user: { id: "B" } } });
  await act(async () => { await auth.login("b", "b", true); });
  api.get.mockClear();
  await act(async () => { reject(status ? { response: { status } } : new Error("offline")); await scoreRequest; });
  expect(api.get).not.toHaveBeenCalled();
  expect(auth.user.id).toBe("B");
  expect(localStorage.getItem("rmc_token")).toBe("B-token");
  expect(submitLeaderboardScore).not.toHaveBeenCalled();
});

test.each([409, 500, null])("overlapping score failures (%s) share one profile refresh after both settle", async status => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", freezes_available: 2 } } });
  await render();
  let rejectFirst, rejectSecond, first, second;
  api.post.mockReturnValueOnce(new Promise((_, no) => { rejectFirst = no; }));
  api.post.mockReturnValueOnce(new Promise((_, no) => { rejectSecond = no; }));
  await act(async () => {
    first = auth.submitScore({ game_id: "chess", score: 1 });
    second = auth.submitScore({ game_id: "chess", score: 1 });
  });
  api.get.mockClear();
  await act(async () => { rejectFirst(status ? { response: { status } } : new Error("offline")); await first; });
  expect(api.get).not.toHaveBeenCalled();
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", freezes_available: 12 } } });
  await act(async () => { rejectSecond(status ? { response: { status } } : new Error("offline")); await second; });
  expect(api.get).toHaveBeenCalledTimes(1);
  expect(auth.user.freezes_available).toBe(12);
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(submitLeaderboardScore).not.toHaveBeenCalled();
});


test.each([500, 503, null])("ambiguous score failure (%s) refreshes totals but does not confirm or resend the round", async status => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", xp: 0, total_plays: 0 } } });
  await render();
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", xp: 5, total_plays: 1 } } });
  api.post.mockRejectedValueOnce(status ? { response: { status, data: { detail: "Internal error", xp_gained: 999 } } } : new Error("timeout"));
  let result;
  await act(async () => { result = await auth.submitScore({ game_id: "chess", score: 1 }); });
  expect(result).toEqual({ ok: false, uncertain: true, error: "Unable to confirm whether your score was saved. Check your profile before trying again." });
  expect(auth.user.xp).toBe(5);
  expect(auth.user.total_plays).toBe(1);
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(submitLeaderboardScore).not.toHaveBeenCalled();
  expect(suspendIAP).not.toHaveBeenCalled();
  expect(localStorage.getItem("rmc_token")).toBe("fixture-token");
});

test.each([400, 422, 429])("explicit score rejection (%s) does not claim uncertainty or refresh", async status => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", xp: 0 } } });
  await render();
  api.post.mockRejectedValueOnce({ response: { status } });
  let result;
  await act(async () => { result = await auth.submitScore({ game_id: "chess", score: 1 }); });
  expect(result.ok).toBe(false);
  expect(result.uncertain).toBeUndefined();
  expect(api.get).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(auth.user.xp).toBe(0);
  expect(submitLeaderboardScore).not.toHaveBeenCalled();
});


test.each([
  ["HTML shell", "<html>RMC CLASSICS</html>"],
  ["missing player", {}],
  ["invalid player identity", { user: { id: " " } }],
  ["object XP", { user: { id: "A" }, xp_gained: { amount: 20 } }],
  ["string challenge flag", { user: { id: "A" }, challenge_completed: "false" }],
  ["string badges", { user: { id: "A" }, newly_unlocked_badges: "first_win" }],
])("malformed score acknowledgement (%s) reconciles the profile without confirming or resending", async (_label, data) => {
  localStorage.setItem("rmc_token", "fixture-token");
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", xp: 0, total_plays: 0 } } });
  await render();
  api.get.mockResolvedValueOnce({ data: { user: { id: "A", xp: 5, total_plays: 1 } } });
  api.post.mockResolvedValueOnce({ data });
  let result;
  await act(async () => { result = await auth.submitScore({ game_id: "chess", score: 1 }); });
  expect(result).toEqual({ ok: false, uncertain: true, error: "Unable to confirm whether your score was saved. Check your profile before trying again." });
  expect(auth.user.xp).toBe(5);
  expect(auth.user.total_plays).toBe(1);
  expect(api.get).toHaveBeenCalledTimes(2);
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(submitLeaderboardScore).not.toHaveBeenCalled();
  expect(suspendIAP).not.toHaveBeenCalled();
  expect(localStorage.getItem("rmc_token")).toBe("fixture-token");
});

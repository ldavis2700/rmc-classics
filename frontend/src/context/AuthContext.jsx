import { createContext, useContext, useEffect, useState, useCallback, useRef } from "react";
import api, { formatApiErrorDetail } from "@/lib/api";
import { signInGameCenter, submitLeaderboardScore } from "@/lib/gameCenter";
import { configureIAP, suspendIAP } from "@/lib/iap";
import { useDeletedBattleCleanup } from "../hooks/useDeletedBattleCleanup";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const { scheduleCleanup, cleanupNotice } = useDeletedBattleCleanup();
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const authAttempt = useRef(0);
  const verifiedSession = useRef(null);
  const scoreBatch = useRef(null);
  const refreshAttempt = useRef(0);
  const [refreshError, setRefreshError] = useState(null);

  const refresh = useCallback(async (isCurrent = () => true) => {
    const attempt = ++refreshAttempt.current;
    const stillCurrent = typeof isCurrent === "function" ? isCurrent : () => true;
    const token = localStorage.getItem("rmc_token");
    if (!token) {
      setRefreshError(null);
      verifiedSession.current = null;
      suspendIAP();
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      const { data } = await api.get("/auth/me");
      // Ignore responses belonging to an account that has since signed out or changed.
      if (attempt !== refreshAttempt.current || localStorage.getItem("rmc_token") !== token || !stillCurrent()) return;
      if (!data || typeof data !== "object" || Array.isArray(data) ||
          !data.user || typeof data.user !== "object" || Array.isArray(data.user) ||
          typeof data.user.id !== "string" || !data.user.id.trim()) {
        // Malformed server responses do not prove the existing token expired.
        throw new Error("Invalid account response");
      }
      // A token already verified for one account cannot refresh into another.
      // Treat inconsistent server identity as uncertainty, preserving credentials.
      const session = verifiedSession.current;
      if (session?.token === token && session.accountId !== data.user.id) {
        throw new Error("Inconsistent account response");
      }
      setRefreshError(null);
      verifiedSession.current = {token, accountId: data.user.id, pendingDeletion: !!data.user.account_deletion_pending};
      setUser(data.user);
      if (data.user?.account_deletion_pending) suspendIAP();
      else await configureIAP(data.user?.id);
    } catch (e) {
      if (attempt !== refreshAttempt.current || localStorage.getItem("rmc_token") !== token || !stillCurrent()) return;
      if (e.response?.status === 401 || e.response?.status === 403) {
        // Invalid credentials or required terms acceptance need a fresh sign-in.
        setRefreshError(null);
        localStorage.removeItem("rmc_token");
        verifiedSession.current = null;
        suspendIAP();
        setUser(null);
      } else {
        // Connectivity/server failures do not establish that credentials expired.
        setRefreshError("Unable to refresh your account. Check your connection and try again.");
      }
    } finally {
      if (attempt === refreshAttempt.current && stillCurrent() &&
          (localStorage.getItem("rmc_token") === token || !localStorage.getItem("rmc_token"))) setLoading(false);
    }
  }, []);

  // Recovery must use a verified identity/token pair, never a rendered profile
  // combined with a token read after another tab changed accounts.
  const getVerifiedBattleSession = useCallback((accountId) => {
    const session = verifiedSession.current;
    if (!session || session.pendingDeletion || session.accountId !== accountId ||
        !session.token || localStorage.getItem("rmc_token") !== session.token) return null;
    return session;
  }, []);

  useEffect(() => {
    refresh();
    signInGameCenter();
  }, [refresh]);

  // Keep open tabs from retaining an account after its shared session changes.
  useEffect(() => {
    const sessionChanged = event => {
      if (event.storageArea !== localStorage || (event.key !== "rmc_token" && event.key !== null)) return;
      if (event.key === "rmc_token" && event.oldValue === event.newValue) return;
      // Invalidate outstanding login/refresh/score work before reading the
      // current token. A queued event may describe an older storage change.
      authAttempt.current += 1;
      refreshAttempt.current += 1;
      scoreBatch.current = null;
      verifiedSession.current = null;
      suspendIAP();
      setUser(null);
      setRefreshError(null);
      setLoading(true);
      refresh();
    };
    window.addEventListener("storage", sessionChanged);
    return () => window.removeEventListener("storage", sessionChanged);
  }, [refresh]);

  const login = async (email, password, acceptedTerms = false) => {
    const attempt = ++authAttempt.current;
    try {
      const { data } = await api.post("/auth/login", {
        email,
        password,
        accepted_terms: acceptedTerms,
      });
      if (attempt !== authAttempt.current) return { ok: false, error: "Sign-in attempt superseded." };
      // A static-host fallback can return HTML with HTTP 200. Validate the
      // complete auth response before replacing an existing session.
      if (!data || typeof data !== "object" || Array.isArray(data) ||
          typeof data.token !== "string" || !data.token.trim() ||
          !data.user || typeof data.user !== "object" || Array.isArray(data.user) ||
          typeof data.user.id !== "string" || !data.user.id.trim()) {
        return { ok: false, error: "Unable to verify sign-in. Please try again later." };
      }
      verifiedSession.current = {token: data.token, accountId: data.user.id, pendingDeletion: !!data.user.account_deletion_pending};
      localStorage.setItem("rmc_token", data.token);
      setRefreshError(null);
      setUser(data.user);
      // Finish the fail-closed provider setup before reporting auth success so
      // an immediate paid action cannot race an unconfigured IAP client.
      if (data.user?.account_deletion_pending) suspendIAP();
      else await configureIAP(data.user?.id);
      if (attempt !== authAttempt.current) return { ok: false, error: "Sign-in attempt superseded." };
      return { ok: true };
    } catch (e) {
      return { ok: false, error: formatApiErrorDetail(e.response?.data?.detail) || e.message };
    }
  };

  const register = async (email, password, name, acceptedTerms = false) => {
    const attempt = ++authAttempt.current;
    try {
      const { data } = await api.post("/auth/register", {
        email,
        password,
        name,
        accepted_terms: acceptedTerms,
      });
      if (attempt !== authAttempt.current) return { ok: false, error: "Sign-in attempt superseded." };
      // A static-host fallback can return HTML with HTTP 200. Validate the
      // complete auth response before replacing an existing session.
      if (!data || typeof data !== "object" || Array.isArray(data) ||
          typeof data.token !== "string" || !data.token.trim() ||
          !data.user || typeof data.user !== "object" || Array.isArray(data.user) ||
          typeof data.user.id !== "string" || !data.user.id.trim()) {
        return { ok: false, error: "Unable to verify sign-in. Please try again later." };
      }
      verifiedSession.current = {token: data.token, accountId: data.user.id, pendingDeletion: !!data.user.account_deletion_pending};
      localStorage.setItem("rmc_token", data.token);
      setRefreshError(null);
      setUser(data.user);
      // Finish the fail-closed provider setup before reporting auth success so
      // an immediate paid action cannot race an unconfigured IAP client.
      if (data.user?.account_deletion_pending) suspendIAP();
      else await configureIAP(data.user?.id);
      if (attempt !== authAttempt.current) return { ok: false, error: "Sign-in attempt superseded." };
      return { ok: true };
    } catch (e) {
      return { ok: false, error: formatApiErrorDetail(e.response?.data?.detail) || e.message };
    }
  };

  const logout = () => {
    authAttempt.current += 1;
    setRefreshError(null);
    localStorage.removeItem("rmc_token");
    verifiedSession.current = null;
    suspendIAP();
    setUser(null);
  };

  const deleteAccount = async (password) => {
    const accountId = user?.id;
    const token = localStorage.getItem("rmc_token");
    // A cross-tab token change can precede its storage event and React update.
    // Do not pair that token with the previous account's cleanup identity.
    if (!token || verifiedSession.current?.token !== token ||
        verifiedSession.current?.accountId !== accountId || typeof accountId !== "string" ||
        !accountId || accountId.trim() !== accountId || accountId.length > 128) {
      return { ok: false, error: "Please sign in first." };
    }
    try {
      const { data } = await api.delete("/auth/account", { data: { password } });
      if (localStorage.getItem("rmc_token") !== token) {
        return { ok: false, error: "Account changed while deletion was processing. Check the original account before retrying." };
      }
      // A 2xx transport response can be an HTML hosting fallback or malformed
      // acknowledgement. Reconcile uncertainty instead of claiming deletion.
      if (!data || typeof data !== "object" || Array.isArray(data) || data.deleted !== true) {
        throw new Error("Unconfirmed account deletion");
      }
      // Deletion signs out just like logout, including in-flight auth attempts.
      authAttempt.current += 1;
      setRefreshError(null);
      localStorage.removeItem("rmc_token");
      verifiedSession.current = null;
      suspendIAP();
      setUser(null);
      // Capture the original identity before the request; cleanup runs only after
      // validated deletion and session invalidation, independently of routing.
      scheduleCleanup(accountId, data);
      return { ok: true };
    } catch (e) {
      // Reconcile pending/completed deletion without discarding a changed account.
      if (localStorage.getItem("rmc_token") === token) await refresh();
      // A lost response or timeout cannot tell us whether deletion committed.
      if (!e.response) return { ok: false, error: "Unable to confirm account deletion. Reload to check your account before trying again." };
      return { ok: false, error: formatApiErrorDetail(e.response?.data?.detail) || e.message };
    }
  };

  const submitScore = async (payload) => {
    if (user?.account_deletion_pending) return { ok: false, error: "Finish account deletion before playing." };
    const accountId = user?.id;
    const token = localStorage.getItem("rmc_token");
    // Storage can change before its event clears the rendered account.
    // Never submit the previous player's result using another account's token.
    const session = verifiedSession.current;
    if (!token || !session || session.token !== token || session.accountId !== accountId ||
        session.pendingDeletion) return { ok: false, error: "Your session changed. Refresh your account before saving a score." };
    if (!scoreBatch.current || scoreBatch.current.token !== token || scoreBatch.current.pending === 0) {
      scoreBatch.current = { token, pending: 0, overlap: false, reconcile: false };
    }
    const batch = scoreBatch.current;
    batch.pending += 1;
    if (batch.pending > 1) batch.overlap = true;
    let result;
    try {
      const { data } = await api.post("/games/submit", payload);
      if (localStorage.getItem("rmc_token") !== token) {
        return { ok: false, error: "Account changed before the score result arrived." };
      }
      if (!data || typeof data !== "object" || Array.isArray(data) ||
          !data.user || typeof data.user !== "object" || Array.isArray(data.user) ||
          typeof data.user.id !== "string" || !data.user.id.trim() || data.user.id !== accountId) {
        // The write may have completed: reconcile once, never resend it automatically.
        throw new Error("Unconfirmed score submission");
      }
      const invalidAwards =
        (data.xp_gained !== undefined && (!Number.isSafeInteger(data.xp_gained) || data.xp_gained < 0)) ||
        ["challenge_completed", "freeze_used"].some(key => data[key] !== undefined && typeof data[key] !== "boolean") ||
        (data.newly_unlocked_badges !== undefined && (
          !Array.isArray(data.newly_unlocked_badges) ||
          data.newly_unlocked_badges.some(badge => !badge || typeof badge !== "object" || Array.isArray(badge) ||
            ["id", "name", "desc", "icon", "color"].some(key => typeof badge[key] !== "string") || !badge.id.trim())
        ));
      if (invalidAwards) throw new Error("Unconfirmed score awards");
      setRefreshError(null);
      // Concurrent responses are snapshots with no server revision ordering.
      // Reconcile the profile once the batch settles instead of guessing by arrival.
      if (!batch.overlap) setUser(data.user);
      if (payload?.game_id && typeof payload?.score === "number") {
        submitLeaderboardScore(payload.game_id, payload.score);
      }
      result = {
        ok: true,
        user: data.user,
        xp_gained: data.xp_gained || 0,
        challenge_completed: !!data.challenge_completed,
        freeze_used: !!data.freeze_used,
        newly_unlocked_badges: data.newly_unlocked_badges || [],
      };
    } catch (e) {
      // A transport/server failure may arrive after the score write committed.
      // Refresh totals after the batch settles, but never infer this round's
      // outcome from totals or automatically resend a possibly accepted score.
      const status = e.response?.status;
      const uncertain = !e.response || (status >= 500 && status < 600);
      if (status === 409 || uncertain) batch.reconcile = true;
      if (uncertain) return { ok: false, uncertain: true, error: "Unable to confirm whether your score was saved. Check your profile before trying again." };
      return { ok: false, error: formatApiErrorDetail(e.response?.data?.detail) };
    } finally {
      batch.pending -= 1;
      if ((batch.overlap || batch.reconcile) && batch.pending === 0 && localStorage.getItem("rmc_token") === token) {
        await refresh(() => scoreBatch.current === batch && batch.pending === 0);
      }
    }
    // Reconciliation can outlive the session even after the score response passed
    // its identity check. Do not deliver that account's rewards to a new screen.
    if (localStorage.getItem("rmc_token") !== token) {
      return { ok: false, error: "Account changed while the score was being reconciled." };
    }
    return result;
  };

  return (
    <AuthContext.Provider value={{ user, loading, refreshError, getVerifiedBattleSession, login, register, logout, deleteAccount, refresh, submitScore }}>
      {cleanupNotice}
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  return useContext(AuthContext);
}


import { Link, useLocation } from "react-router-dom";
import { useAuth } from "@/context/AuthContext";
import AccountSettings from "@/pages/AccountSettings";

export default function AccountRecoveryGate({ children }) {
  const { user, logout } = useAuth();
  const { pathname } = useLocation();
  if (!user?.account_deletion_pending || ["/privacy", "/terms", "/support"].includes(pathname)) {
    return children;
  }
  return (
    <main>
      <section className="mx-auto max-w-2xl px-4 pt-8" aria-labelledby="deletion-recovery-title">
        <h1 id="deletion-recovery-title" className="text-2xl font-bold text-white">Finish account deletion</h1>
        <p className="mt-3 text-white">Your deletion request has not finished. Re-enter your password below to retry. Games and purchases are unavailable in this recovery view.</p>
        <nav className="mt-4 flex gap-4 text-white" aria-label="Deletion recovery">
          <button type="button" onClick={logout}>Sign out</button>
          <Link to="/privacy">Privacy</Link>
          <Link to="/terms">Terms</Link>
          <Link to="/support">Support</Link>
        </nav>
      </section>
      <AccountSettings key={user.id} />
    </main>
  );
}

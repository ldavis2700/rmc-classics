import React, { useEffect, useRef, useState } from 'react';
import { useAuth } from '../context/AuthContext';
import api from '../lib/api';
import { battleRecoveryClient } from '../lib/battleRecovery.mjs';
import BattleRecoveryEntry from './BattleRecoveryEntry';

/** Staged page: intentionally not registered in App routes. */
export default function BattleRecovery() {
  const { user, loading, refresh, getVerifiedBattleSession } = useAuth();
  const accountId = user?.id;
  const session = getVerifiedBattleSession(accountId);
  const sequence = useRef(0);
  const [connection, setConnection] = useState(null);
  useEffect(() => {
    if (!session) { setConnection(null); return; }
    // Recreate after every verified generation, including same-token relogin.
    // Creating in the effect also makes StrictMode's setup/cleanup replay safe.
    let client;
    try {
      client = battleRecoveryClient(api, () => {
        const current = getVerifiedBattleSession(accountId);
        return current === session ? current : null;
      });
    } catch { setConnection(null); return; }
    setConnection({ client, session, key: ++sequence.current });
    return () => client.dispose();
  }, [session, accountId, getVerifiedBattleSession]);
  if (loading) return <p role="status">Loading account</p>;
  if (!user) return <p>Signed out</p>;
  if (!session || !connection || connection.session !== session) return <section>
    <p role="status">Verify your account before recovering a battle.</p>
    <button onClick={() => refresh()}>Refresh account</button>
  </section>;
  return <BattleRecoveryEntry key={connection.key} client={connection.client}
    accountId={accountId} sessionKey={connection.key} storage={localStorage}
    locks={globalThis.navigator?.locks} newId={() => crypto.randomUUID()} />;
}

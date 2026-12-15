import React, { useEffect, useRef, useState } from 'react';
import BattleRecoverySession from './BattleRecoverySession';
import { persistedBattleRequest } from '../lib/battleCreateRequest.mjs';

/** Isolated entry/session flow, not mounted in public App routes.
 * Inject account-scoped storage/locks, UUID generator and session-bound client.
 * The parent must change sessionKey on each authentication generation.
 */
export default function BattleRecoveryEntry(props) {
  return <Entry key={JSON.stringify([props.accountId, props.sessionKey])} {...props} />;
}
function Entry({client, accountId, sessionKey, storage, locks, newId}) {
  const [room, setRoom] = useState(null);
  const [code, setCode] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const control = useRef(null);
  useEffect(() => {
    const state = {active:true,busy:false}; control.current = state;
    return () => {state.active = false;};
  }, [client]);
  async function enter(create) {
    const state = control.current;
    if (!state?.active || state.busy) return;
    const normalized = code.trim().toUpperCase();
    if (!create && !/^[0-9A-F]{6}$/.test(normalized)) {setError('Enter a six-character battle code.');return;}
    state.busy = true; setBusy(true); setError('');
    try {
      let result;
      if (create) {
        const request = await persistedBattleRequest(storage, locks, accountId, newId);
        if (!state.active) return;
        result = await client.create(request);
      } else result = await client.join(normalized);
      if (state.active) setRoom({code:result.room_id,waiting:create});
    } catch (_) {
      if (state.active) setError('Battle could not be confirmed. Retry to recover the same request.');
    } finally {
      if (state.active) {state.busy = false;setBusy(false);}
    }
  }
  if (room) return <BattleRecoverySession client={client} sessionKey={sessionKey}
    roomId={room.code} waiting={room.waiting}
    onRoomChange={next => setRoom({code:next,waiting:false})} />;
  return <section aria-label="Enter a recovered battle">
    <h1>Play Connect Four with a friend</h1>
    {error && <p role="alert">{error}</p>}
    <button disabled={busy} onClick={()=>enter(true)}>Create or recover battle</button>
    <label>Battle code<input aria-label="Battle code" value={code} maxLength={6}
      disabled={busy} onChange={event=>setCode(event.target.value.toUpperCase())} /></label>
    <button disabled={busy} onClick={()=>enter(false)}>Join battle</button>
    {busy && <p role="status">Connecting…</p>}
  </section>;
}

import React, { useEffect, useRef, useState } from 'react';
import BattleRecoverySession from './BattleRecoverySession';
import { persistedBattleRequest, retireBattleRequest } from '../lib/battleCreateRequest.mjs';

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
  const [capacity, setCapacity] = useState([]);
  const control = useRef(null);
  useEffect(() => {
    const state = {active:true,busy:false}; control.current = state;
    return () => {state.active = false;};
  }, [client]);
  async function enter(create) {
    const state = control.current;
    if (!state?.active || state.busy) return;
    const normalized = code.trim().toUpperCase();
    const operation = create ? 'create' : `join:${normalized}`;
    if (capacity.includes(operation)) return;
    if (!create && !/^[0-9A-F]{6}$/.test(normalized)) {setError('Enter a six-character battle code.');return;}
    state.busy = true; setBusy(true); setError('');
    try {
      let result;
      if (create) {
        const request = await persistedBattleRequest(storage, locks, accountId, newId, () => {
          if (!state.active) throw new Error('Battle session changed');
          client.assertCurrent();
        });
        if (!state.active) return;
        result = await client.create(request);
      } else result = await client.join(normalized);
      if (state.active) setRoom({code:result.room_id,waiting:create,ownedRequest:create});
    } catch (reason) {
      if (state.active) {
        if (reason?.response?.status === 409 && reason.response.data?.detail?.code === 'battle_capacity_exhausted') {
          // Keep the saved request. Retrying with another identity is not recovery.
          setCapacity(previous => [...new Set([...previous, operation])]);
        } else setError('Battle could not be confirmed. Retry to recover the same request.');
      }
    } finally {
      if (state.active) {state.busy = false;setBusy(false);}
    }
  }
  async function finish() {
    const state = control.current;
    if (!state?.active || state.busy) throw new Error('Battle action pending');
    state.busy = true;
    try {
      await retireBattleRequest(storage, locks, accountId, client);
      if (state.active) setRoom(null);
    } finally { state.busy = false; }
  }
  if (room) return <BattleRecoverySession client={client} sessionKey={sessionKey}
    roomId={room.code} waiting={room.waiting}
    onFinish={room.ownedRequest ? finish : undefined}
    onRoomChange={next => setRoom({code:next,waiting:false,ownedRequest:room.ownedRequest})} />;
  return <section aria-label="Enter a recovered battle">
    <h1>Play Connect Four with a friend</h1>
    {error && <p role="alert">{error}</p>}
    {capacity.length > 0 && <p role="alert">This battle cannot start because a game-history limit has been reached. Retrying or cancelling will not free space. Saved recovery records have been kept.</p>}
    <button disabled={busy || capacity.includes('create')} onClick={()=>enter(true)}>Create or recover battle</button>
    <label>Battle code<input aria-label="Battle code" value={code} maxLength={6}
      disabled={busy} onChange={event=>setCode(event.target.value.toUpperCase())} /></label>
    <button disabled={busy || capacity.includes(`join:${code.trim().toUpperCase()}`)} onClick={()=>enter(false)}>Join battle</button>
    {busy && <p role="status">Connecting…</p>}
  </section>;
}

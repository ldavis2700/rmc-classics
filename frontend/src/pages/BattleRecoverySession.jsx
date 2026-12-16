import React, { useEffect, useRef, useState } from 'react';

/** Isolated recovery view, not registered in App routes. Caller owns the
 * session-bound battleRecoveryClient and changes sessionKey on every login.
 * Waiting mode is only for the creating host; guests must explicitly join first.
 */
export default function BattleRecoverySession(props) {
  return <Session key={JSON.stringify([props.roomId, props.sessionKey])} {...props} />;
}
function Session({ client, roomId, waiting = false, onRoomChange, onFinish }) {
  const [view, setView] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [rematch, setRematch] = useState(false);
  const [rematchCapacity, setRematchCapacity] = useState(false);
  const [saved, setSaved] = useState(false);
  const [needsBoard, setNeedsBoard] = useState(false);
  const control = useRef(null);
  const callback = useRef(onRoomChange);
  callback.current = onRoomChange;
  const refreshRef = useRef(null);
  useEffect(() => {
    const state = { active: true, sequence: 0, busy: false, admitted: !waiting };
    control.current = state;
    setView(null); setError(''); setBusy(false); setRematch(false); setRematchCapacity(false); setSaved(false); setNeedsBoard(false);
    const refresh = async () => {
      if (!state.active || state.busy) return;
      const sequence = ++state.sequence;
      try {
        let data = state.admitted ? await client.read(roomId) : await client.waiting(roomId);
        if (!state.active || sequence !== state.sequence) return;
        if (data.status === 'claimed') {
          // Claimed alone is not an admission receipt. Independently read the
          // authorized board; a crash during admission remains retryable.
          data = await client.read(roomId);
        }
        if (!state.active || sequence !== state.sequence) return;
        state.admitted = data.status === 'available';
        setView(data);
        setNeedsBoard(false);
        setError('');
      } catch (_) {
        if (state.active && sequence === state.sequence) setError('Could not refresh this battle. Try again.');
      }
    };
    refreshRef.current = refresh;
    refresh();
    const timer = setInterval(() => {
      if (document.visibilityState === 'visible') refresh();
    }, 3000);
    return () => { state.active = false; state.sequence++; clearInterval(timer); };
  }, [client, roomId, waiting]);

  async function action(run, accepted, refreshAfter = false, isRematch = false) {
    let succeeded = false;
    const state = control.current;
    if (!state?.active || state.busy) return;
    if (isRematch && rematchCapacity) return;
    state.busy = true;
    state.sequence++; // Fence reads already in flight before the mutation.
    setBusy(true); setError('');
    try {
      const result = await run();
      if (state.active) { accepted?.(result); succeeded = true; }
    } catch (reason) {
      if (state.active) {
        if (isRematch && reason?.response?.status === 409 && reason.response.data?.detail?.code === 'battle_capacity_exhausted') {
          setRematchCapacity(true);
          setRematch(false);
        } else setError('Action could not be confirmed. Refresh or retry the same action.');
      }
    } finally {
      if (state.active) {
        state.busy = false;
        state.sequence++;
        setBusy(false);
        if (succeeded && refreshAfter) refreshRef.current?.();
      }
    }
  }
  const board = view?.status === 'available' ? view.state : null;
  const myTurn = board?.status === 'playing' && board.turn === view.role;
  return <section aria-label="Recovered Connect Four battle">
    <h1>Battle {roomId}</h1>
    {error && <p role="alert">{error}</p>}
    {rematchCapacity && <p role="alert">This rematch cannot start because a game-history limit has been reached. Retrying or cancelling will not free space. You can still save this game's result.</p>}
    <button disabled={busy} onClick={() => refreshRef.current?.()}>Refresh battle</button>
    {!view && <p role="status">Loading battle…</p>}
    {view?.status === 'waiting' && <p role="status">Waiting for your opponent…</p>}
    {view?.status === 'cancelled' && <p role="status">Battle cancelled</p>}
    {view?.status === 'waiting' && <button disabled={busy} onClick={() => action(
      () => client.cancel(roomId), () => setView({status:'cancelled'}))}>Cancel invitation</button>}
    {onFinish && (view?.status === 'cancelled' || board?.status === 'ended') &&
      <button disabled={busy} onClick={() => action(() => onFinish())}>Return to new battle</button>}
    {board && <>
      <p role="status">{board.status === 'ended' ? 'Game over' : myTurn ? 'Your turn' : "Opponent’s turn"}</p>
      <div aria-label="Board">{board.board.map((row, r) => <div key={r}>
        {row.map((cell, c) => <span key={c} aria-label={`Row ${r+1}, column ${c+1}: ${cell === 0 ? 'empty' : cell === 1 ? 'pink' : 'cyan'}`}>{cell === 0 ? '○' : cell === 1 ? '🔴' : '🔵'}</span>)}
      </div>)}</div>
      <div>{Array.from({length:7}, (_, col) => <button key={col}
        disabled={busy || needsBoard || !!error || !myTurn || board.board[0][col] !== 0}
        onClick={() => action(() => {
          setNeedsBoard(true);
          return client.move(roomId, board.revision, col);
        }, null, true)}>Drop in column {col+1}</button>)}</div>
      <p>Moves: {board.revision}</p>
      {board.status === 'ended' && <>
        <button disabled={busy || rematchCapacity} onClick={() => action(() => client.rematch(roomId), result => {
          if (result.status === 'waiting') setRematch(true);
          else callback.current?.(result.room_id);
        }, false, true)}>{rematch ? 'Check rematch' : 'Request rematch'}</button>
        {rematch && <p role="status">Waiting for your opponent to agree to a rematch.</p>}
        <button disabled={busy || saved} onClick={() => action(() => client.complete(roomId), () => setSaved(true))}>
          {saved ? 'Result saved' : 'Save result'}
        </button>
      </>}
    </>}
  </section>;
}

import React, { useRef, useState } from 'react';
import { clearDeletedBattleRequest } from '../lib/battleCreateRequest.mjs';

/** Session-local retry queue. Only validated deletion acknowledgments enter it;
 * retries perform local storage cleanup, never another account-deletion request.
 * Keep this notice outside authenticated routes so signing out cannot hide it.
 */
export function useDeletedBattleCleanup() {
  const queue = useRef(new Map());
  const running = useRef(null);
  const [pending, setPending] = useState(0);
  const [busy, setBusy] = useState(false);

  function retry() {
    if (running.current) return running.current;
    setBusy(true);
    // Defer execution so the in-flight promise is installed before it completes.
    const work = Promise.resolve().then(async () => {
      const attempted = new Set();
      while (true) {
        const next = [...queue.current.keys()].find(id => !attempted.has(id));
        if (next === undefined) break;
        attempted.add(next);
        try {
          const locks = globalThis.navigator?.locks;
          // Unsupported Web Locks already blocks battle creation. Older/native
          // clients with no saved request have nothing to clean up.
          const key = 'rmc.battle-create.v1.' + encodeURIComponent(next);
          if (locks || localStorage.getItem(key) !== null) {
            await clearDeletedBattleRequest(localStorage, locks, next, queue.current.get(next));
          }
          queue.current.delete(next);
        } catch {
          // Keep the confirmed account ID privately in memory for explicit retry.
        }
      }
    }).finally(() => {
      running.current = null;
      setPending(queue.current.size);
      setBusy(false);
    });
    running.current = work;
    return work;
  }

  function scheduleCleanup(accountId, acknowledgment) {
    if (typeof accountId !== 'string' || !accountId || accountId.trim() !== accountId || accountId.length > 128 ||
        !acknowledgment || typeof acknowledgment !== 'object' || Array.isArray(acknowledgment) || acknowledgment.deleted !== true) {
      throw new Error('Confirmed account deletion required');
    }
    queue.current.set(accountId, {deleted:true});
    setPending(queue.current.size);
    void retry();
  }

  const cleanupNotice = pending > 0 ? <aside role="status" className="m-4 rounded-xl border border-amber-400/50 bg-[#16152b] p-4 text-white">
    <p>{busy ? 'Your account was deleted. Clearing saved battle data from this browser…' :
      'Your account was deleted, but saved battle data could not be cleared from this browser. Keep this page open and retry cleanup.'}</p>
    <button type="button" disabled={busy} onClick={retry} className="mt-2 rounded-lg border border-white/40 px-4 py-2 disabled:opacity-50">
      {busy ? 'Clearing saved data…' : 'Retry local cleanup'}
    </button>
  </aside> : null;
  return {scheduleCleanup, cleanupNotice};
}

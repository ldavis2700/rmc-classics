/** One unresolved create request per account in caller-provided private storage.
 * Caller supplies an exclusive lock provider (e.g. Web Locks); unsupported or
 * failed locking/storage blocks creation, never silently falls back to memory.
 * No automatic expiry/clearing: losing an acknowledgment must not allocate again.
 * A future new-game flow must resolve the old game before explicitly retiring it.
 */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
export async function persistedBattleRequest(storage, locks, accountId, newId, assertCurrent) {
  if (typeof accountId !== 'string' || !accountId || accountId.trim() !== accountId || accountId.length > 128) throw new Error('Active account required');
  if (!storage?.getItem || !storage?.setItem || !locks?.request || typeof newId !== 'function' || typeof assertCurrent !== 'function') throw new Error('Durable battle storage required');
  const key = 'rmc.battle-create.v1.' + encodeURIComponent(accountId);
  assertCurrent();
  return locks.request(key, {mode:'exclusive'}, async () => {
    // A queued allocation must not recreate data after logout/deletion cleanup.
    assertCurrent();
    const existing = storage.getItem(key);
    if (existing !== null) {
      if (typeof existing !== 'string' || !UUID.test(existing)) throw new Error('Invalid stored battle request');
      return existing;
    }
    const request = newId();
    if (typeof request !== 'string' || !UUID.test(request)) throw new Error('Invalid battle request identity');
    storage.setItem(key, request);
    if (storage.getItem(key) !== request) throw new Error('Battle request could not be saved');
    return request;
  });
}

/** Explicit user action only. Server proof is read while holding the same lock
 * as allocation. Never clear on error, missing proof, or a changed local key.
 * This does not delete server allocations, receipts, or room-code fences.
 */
export async function retireBattleRequest(storage, locks, accountId, client) {
  if (typeof accountId !== 'string' || !accountId || accountId.trim() !== accountId || accountId.length > 128 || !locks?.request || !storage?.removeItem) throw new Error('Durable battle storage required');
  const key = 'rmc.battle-create.v1.' + encodeURIComponent(accountId);
  return locks.request(key, {mode:'exclusive'}, async () => {
    const request = storage.getItem(key);
    if (typeof request !== 'string' || !UUID.test(request)) throw new Error('Invalid stored battle request');
    const result = await client.requestStatus(request);
    if (result.status !== 'retirable') throw new Error('Battle has not finished');
    if (storage.getItem(key) !== request) throw new Error('Battle request changed');
    storage.removeItem(key);
    if (storage.getItem(key) !== null) throw new Error('Battle request could not be cleared');
  });
}

/** Call only after the authenticated account-deletion response is validated and
 * its session has been invalidated. Logout/401/timeout are not deletion proof.
 * Serialize behind earlier local allocation/retirement, clear only this account,
 * and surface storage failure so the caller can retry local cleanup without
 * resending account deletion. No server journal or unrelated storage is removed.
 */
export async function clearDeletedBattleRequest(storage, locks, accountId, acknowledgment) {
  if (!acknowledgment || typeof acknowledgment !== 'object' || Array.isArray(acknowledgment) || acknowledgment.deleted !== true) throw new Error('Confirmed deletion required');
  if (typeof accountId !== 'string' || !accountId || accountId.trim() !== accountId || accountId.length > 128) throw new Error('Deleted account required');
  if (!storage?.getItem || !storage?.removeItem || !locks?.request) throw new Error('Durable battle storage required');
  const key = 'rmc.battle-create.v1.' + encodeURIComponent(accountId);
  return locks.request(key, {mode:'exclusive'}, async () => {
    // Missing or malformed pending UUIDs are also safe to forget after deletion.
    if (storage.getItem(key) !== null) storage.removeItem(key);
    if (storage.getItem(key) !== null) throw new Error('Deleted battle request could not be cleared');
  });
}

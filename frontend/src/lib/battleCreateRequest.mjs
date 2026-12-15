/** One unresolved create request per account in caller-provided private storage.
 * Caller supplies an exclusive lock provider (e.g. Web Locks); unsupported or
 * failed locking/storage blocks creation, never silently falls back to memory.
 * No automatic expiry/clearing: losing an acknowledgment must not allocate again.
 * A future new-game flow must resolve the old game before explicitly retiring it.
 */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
export async function persistedBattleRequest(storage, locks, accountId, newId) {
  if (typeof accountId !== 'string' || !accountId || accountId.trim() !== accountId || accountId.length > 128) throw new Error('Active account required');
  if (!storage?.getItem || !storage?.setItem || !locks?.request || typeof newId !== 'function') throw new Error('Durable battle storage required');
  const key = 'rmc.battle-create.v1.' + encodeURIComponent(accountId);
  return locks.request(key, {mode:'exclusive'}, async () => {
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

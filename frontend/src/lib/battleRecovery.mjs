/** Staged transport contract; not imported by production battle pages yet.
 * Inject the authenticated API client and an account-session generation getter.
 * Capture a new generation on every login/logout, including same-user relogin.
 * Persist the create request UUID before calling create, and reuse it after an
 * unknown response. This adapter never allocates a replacement or retries I/O.
 */
const CODE = /^[0-9A-F]{6}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
function code(value) {
  const result = typeof value === 'string' ? value.trim().toUpperCase() : '';
  if (!CODE.test(result)) throw new Error('Invalid battle code');
  return result;
}
function status(data, allowed) {
  if (!data || typeof data !== 'object' || !allowed.includes(data.status)) {
    throw new Error('Invalid battle response');
  }
  return { status: data.status };
}
function room(data, allowed) {
  const result = status(data, allowed);
  if (typeof data.room_id !== 'string' || !CODE.test(data.room_id)) throw new Error('Invalid battle response');
  return { ...result, room_id: data.room_id };
}
function sameRoom(value, decode) {
  return data => {
    const result = decode(data);
    if (result.room_id !== code(value)) throw new Error('Battle response room changed');
    return result;
  };
}
function snapshot(data) {
  const result = room(data, ['available']);
  const s = data.state;
  if (!['host', 'guest'].includes(data.role) || !s ||
      !Number.isInteger(s.revision) || s.revision < 0 || s.revision > 42 ||
      !['playing', 'ended'].includes(s.status) ||
      ![null, 'host', 'guest'].includes(s.winner) ||
      (s.status === 'playing' ? !['host', 'guest'].includes(s.turn) || s.winner !== null : s.turn !== null) ||
      !Array.isArray(s.board) || s.board.length !== 6 || s.board.some(row =>
        !Array.isArray(row) || row.length !== 7 || row.some(cell => ![0, 1, 2].includes(cell)))) {
    throw new Error('Invalid battle response');
  }
  return { ...result, role: data.role, state: { revision: s.revision, status: s.status,
    winner: s.winner, turn: s.turn, board: s.board.map(row => [...row]) } };
}
export function battleRecoveryClient(api, getSession) {
  const session = getSession();
  if (!session) throw new Error('Active session required');
  let disposed = false;
  let pending = null;
  const check = () => {
    if (disposed || getSession() !== session) throw new Error('Battle session changed');
  };
  // A pending mutation owns this client until its acknowledgment completes.
  // Exact double taps share its promise; conflicting actions are never queued.
  function call(method, path, body, decode, mutation = false) {
    try { check(); } catch (error) { return Promise.reject(error); }
    const key = JSON.stringify([method, path, body]);
    if (mutation && pending) return pending.key === key ? pending.promise : Promise.reject(new Error('Battle action pending'));
    const promise = Promise.resolve().then(() => {
      check();
      return method === 'get' ? api.get(path) : api.post(path, body);
    }).then(response => { check(); return decode(response.data); });
    if (mutation) {
      const entry = { key, promise: null };
      entry.promise = promise.finally(() => { if (pending === entry) pending = null; });
      pending = entry;
      return entry.promise;
    }
    return promise;
  }
  const path = value => '/battle/recovery/' + code(value);
  return {
    dispose() { disposed = true; },
    assertCurrent: check,
    async create(requestId) {
      if (typeof requestId !== 'string' || !UUID.test(requestId)) throw new Error('Persisted create request UUID required');
      return call('post', '/battle/recovery/create', { request_id: requestId }, d => room(d, ['waiting', 'claimed']), true);
    },
    async requestStatus(requestId) {
      if (typeof requestId !== 'string' || !UUID.test(requestId)) throw new Error('Invalid create request');
      return call('get', '/battle/recovery/requests/' + requestId, undefined, d => status(d, ['retirable', 'pending']));
    },
    async join(value) { return call('post', path(value) + '/join', {}, sameRoom(value, d => room(d, ['admitted'])), true); },
    async read(value) { return call('get', path(value), undefined, sameRoom(value, snapshot)); },
    async waiting(value) { return call('get', path(value) + '/waiting', undefined, sameRoom(value, d => room(d, ['waiting', 'claimed', 'cancelled']))); },
    async cancel(value) { return call('post', path(value) + '/cancel', {}, d => status(d, ['cancelled']), true); },
    async move(value, revision, col) {
      if (!Number.isInteger(revision) || revision < 0 || revision > 41 || !Number.isInteger(col) || col < 0 || col > 6) throw new Error('Invalid battle move');
      return call('post', path(value) + '/moves', { revision, col }, d => status(d, ['persisted', 'replayed']), true);
    },
    async rematch(value) {
      return call('post', path(value) + '/rematch', {}, d => d?.status === 'waiting' ? status(d, ['waiting']) : room(d, ['admitted']), true);
    },
    async complete(value) { return call('post', path(value) + '/complete', {}, d => status(d, ['resolved']), true); },
  };
}

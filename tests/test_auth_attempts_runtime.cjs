const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/src/context/AuthContext.jsx'), 'utf8');
const start = source.indexOf('  const login = async');
const end = source.indexOf('\n  return (', start);
assert(start >= 0 && end > start);
function deferred() { let resolve, reject; const promise = new Promise((r, j) => { resolve = r; reject = j; }); return { promise, resolve, reject }; }
function harness(provider) {
  const requests = [], configured = [], deletions = [], refreshes = [];
  const state = { token: null, user: null };
  const verifiedSession = {current:null};
  const actions = vm.runInNewContext(`${source.slice(start, end)}\n({login,register,logout,deleteAccount})`, {
    verifiedSession,
    get user() { return state.user; },
    scheduleCleanup: () => {},
    refresh: async () => refreshes.push(state.token),
    authAttempt: { current: 0 },
    api: { delete: () => { const gate = deferred(); deletions.push(gate); return gate.promise; }, post: () => { const gate = deferred(); requests.push(gate); return gate.promise; } },
    localStorage: { getItem: () => state.token, setItem: (_, token) => { state.token = token; }, removeItem: () => { state.token = null; } },
    setRefreshError: error => { state.refreshError = error; },
    setUser: user => { state.user = user; },
    configureIAP: async id => { configured.push(id); if (provider) await provider.promise; },
    suspendIAP: () => configured.push('suspend'),
    formatApiErrorDetail: () => 'Failed',
  });
  return { actions, state, requests, configured, deletions, refreshes, verifiedSession };
}
const response = id => ({ data: { token: `${id}-token`, user: { id } } });
for (const first of ['login','register']) {
  for (const second of ['login','register']) {
    test(`${first} response cannot overwrite newer ${second}`, async () => {
      const h = harness();
      const older = h.actions[first]('old@example.invalid', 'fixture', 'name');
      const newer = h.actions[second]('new@example.invalid', 'fixture', 'name');
      h.requests[1].resolve(response('new')); assert.equal((await newer).ok, true);
      h.requests[0].resolve(response('old')); assert.equal((await older).ok, false);
      assert.equal(h.state.token, 'new-token'); assert.equal(h.state.user.id, 'new');
      assert.deepEqual(h.configured, ['new']);
    });
  }
  test(`${first} response after logout cannot restore a session`, async () => {
    const h = harness(); const pending = h.actions[first]('fixture');
    h.actions.logout(); h.requests[0].resolve(response('old'));
    assert.equal((await pending).ok, false);
    assert.equal(h.state.token, null); assert.equal(h.state.user, null);
    assert.deepEqual(h.configured, ['suspend']);
  });
  test(`${first} cannot report success after logout during provider setup`, async () => {
    const gate = deferred(); const h = harness(gate);
    const pending = h.actions[first]('fixture'); h.requests[0].resolve(response('old'));
    await new Promise(r => setImmediate(r));
    assert.equal(h.state.token, 'old-token');
    h.actions.logout(); gate.resolve();
    assert.equal((await pending).ok, false);
    assert.equal(h.state.token, null); assert.equal(h.state.user, null);
  });
}

for (const action of ['login', 'register']) {
  test(`${action} response cannot restore a session after successful deletion`, async () => {
    const h = harness();
    h.state.token = 'original-token'; h.state.user = { id: 'original' }; h.verifiedSession.current = {token:'original-token',accountId:'original'};
    const pending = h.actions[action]('fixture');
    const deletion = h.actions.deleteAccount('fixture');
    h.deletions[0].resolve({data:{deleted:true}}); assert.equal((await deletion).ok, true);
    h.requests[0].resolve(response('original'));
    assert.equal((await pending).ok, false);
    assert.equal(h.state.token, null); assert.equal(h.state.user, null);
    assert.deepEqual(h.configured, ['suspend']);
  });
  test(`${action} provider setup cannot report success after deletion`, async () => {
    const gate = deferred(); const h = harness(gate);
    const pending = h.actions[action]('fixture'); h.requests[0].resolve(response('original'));
    await new Promise(r => setImmediate(r));
    const deletion = h.actions.deleteAccount('fixture');
    h.deletions[0].resolve({data:{deleted:true}}); assert.equal((await deletion).ok, true);
    gate.resolve(); assert.equal((await pending).ok, false);
    assert.equal(h.state.token, null); assert.equal(h.state.user, null);
    assert.deepEqual(h.configured, ['original', 'suspend']);
  });
}

for (const [label, error] of [
  ['lost response', new Error('Network Error')],
  ['timeout', Object.assign(new Error('timeout'), { code: 'ECONNABORTED' })],
]) {
  test(`deletion ${label} reconciles once without clearing or repeating deletion`, async () => {
    const h = harness(); h.state.token = 'original-token'; h.state.user = { id: 'original' }; h.verifiedSession.current = {token:'original-token',accountId:'original'};
    const pending = h.actions.deleteAccount('fixture');
    h.deletions[0].reject(error);
    const result = await pending;
    assert.equal(result.ok, false);
    assert.equal(result.error, 'Unable to confirm account deletion. Reload to check your account before trying again.');
    assert.equal(h.state.token, 'original-token'); assert.equal(h.state.user.id, 'original');
    assert.equal(h.deletions.length, 1); assert.deepEqual(h.configured, []);
    assert.deepEqual(h.refreshes, ['original-token']);
  });
}
test('deletion with a server response preserves its formatted error', async () => {
  const h = harness(); h.state.token = 'original-token'; h.state.user = { id: 'original' }; h.verifiedSession.current = {token:'original-token',accountId:'original'};
  const pending = h.actions.deleteAccount('fixture');
  h.deletions[0].reject({ response: { status: 503, data: { detail: 'Unavailable' } } });
  const result = await pending;
  assert.equal(result.ok, false); assert.equal(result.error, 'Failed');
  assert.equal(h.state.token, 'original-token'); assert.equal(h.deletions.length, 1);
});
test('uncertain old deletion cannot clear a newly signed-in account', async () => {
  const h = harness(); h.state.token = 'original-token'; h.state.user = { id: 'original' }; h.verifiedSession.current = {token:'original-token',accountId:'original'};
  const pending = h.actions.deleteAccount('fixture');
  const login = h.actions.login('new@example.invalid', 'fixture');
  h.requests[0].resolve(response('new')); assert.equal((await login).ok, true);
  h.deletions[0].reject(new Error('Network Error'));
  assert.equal((await pending).ok, false);
  assert.equal(h.state.token, 'new-token'); assert.equal(h.state.user.id, 'new');
  assert.deepEqual(h.configured, ['new']); assert.equal(h.deletions.length, 1);
  assert.deepEqual(h.refreshes, []);
});

for (const action of ['login', 'register']) {
  test(action + ' pending response suspends purchases but retains deletion recovery', async () => {
    const h = harness(), pending = h.actions[action]('fixture');
    h.requests[0].resolve({data:{token:'recovery-token',user:{id:'current',account_deletion_pending:true}}});
    assert.equal((await pending).ok, true);
    assert.equal(h.state.token, 'recovery-token');
    assert.equal(h.state.user.account_deletion_pending, true);
    assert.deepEqual(h.configured, ['suspend']);
  });
}

for (const action of ['login', 'register']) {
  for (const [label, data] of [
    ['HTML shell', '<!doctype html><html>RMC CLASSICS</html>'],
    ['null', null], ['empty object', {}], ['array', []],
    ['missing token', {user:{id:'new'}}],
    ['blank token', {token:'   ',user:{id:'new'}}],
    ['numeric token', {token:123,user:{id:'new'}}],
    ['missing user', {token:'new-token'}],
    ['array user', {token:'new-token',user:[]}],
    ['blank user id', {token:'new-token',user:{id:' '}}],
    ['numeric user id', {token:'new-token',user:{id:1}}],
  ]) {
    test(action + ' rejects ' + label + ' without changing the existing session', async () => {
      const h = harness();
      h.state.token = 'existing-token'; h.state.user = {id:'existing'};
      const pending = h.actions[action]('fixture');
      h.requests[0].resolve({data});
      assert.equal((await pending).ok, false);
      assert.equal(h.state.token, 'existing-token');
      assert.equal(h.state.user.id, 'existing');
      assert.deepEqual(h.configured, []);
      assert.equal(h.requests.length, 1);
    });
  }
}

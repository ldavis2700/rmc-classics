const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/src/context/AuthContext.jsx'), 'utf8');
// Run the actual callback, with network/storage/UI boundaries replaced. No
// JSX transformation, React rendering or native provider behavior is claimed.
const start = source.indexOf('  const refresh = useCallback(');
const end = source.indexOf('\n  useEffect(', start);
assert(start >= 0 && end > start);
const callback = source.slice(start, end);
function harness(token = 'old-token') {
  let resolve, reject;
  const pending = new Promise((yes, no) => { resolve = yes; reject = no; });
  const calls = [];
  const state = { token, user: null, loading: true };
  const context = {
    verifiedSession: {current:null},
    useCallback: (fn) => fn, refreshAttempt: { current: 0 },
    localStorage: { getItem: () => state.token, removeItem: () => { state.token = null; calls.push('remove'); } },
    api: { get: (url) => { assert.equal(url, '/auth/me'); return pending; } },
    setRefreshError: error => { state.refreshError = error; },
    setUser: (user) => { state.user = user; calls.push('user'); },
    setLoading: (loading) => { state.loading = loading; },
    configureIAP: async (id) => calls.push(`configure:${id}`),
    suspendIAP: () => calls.push('suspend'),
  };
  const refresh = vm.runInNewContext(`${callback}\nrefresh`, context);
  return { state, calls, refresh, resolve, reject, api: context.api };
}
for (const outcome of ['success', 'failure']) {
  for (const nextToken of [null, 'new-token']) {
    test(`stale refresh ${outcome} cannot overwrite ${nextToken ? 'new login' : 'logout'}`, async () => {
      const h = harness();
      const pending = h.refresh();
      h.state.token = nextToken;
      h.state.user = nextToken ? { id: 'new-user' } : null;
      h.state.loading = false;
      if (outcome === 'success') h.resolve({ data: { user: { id: 'old-user' } } });
      else h.reject(new Error('Old request failed'));
      await pending;
      assert.equal(h.state.token, nextToken);
      assert.equal(h.state.user?.id || null, nextToken ? 'new-user' : null);
      assert.deepEqual(h.calls, []);
    });
  }
}
test('current refresh still loads user and configures purchases', async () => {
  const h = harness(); const pending = h.refresh();
  h.resolve({ data: { user: { id: 'current' } } }); await pending;
  assert.equal(h.state.user.id, 'current');
  assert.equal(h.state.loading, false);
  assert.deepEqual(h.calls, ['user', 'configure:current']);
});
test('current refresh failure still clears invalid session', async () => {
  const h = harness(); const pending = h.refresh();
  h.reject({ response: { status: 401 } }); await pending;
  assert.equal(h.state.token, null); assert.equal(h.state.user, null);
  assert.equal(h.state.loading, false);
  assert.deepEqual(h.calls, ['remove', 'suspend', 'user']);
});

for (const failure of [{code:'ECONNABORTED'}, {response:{status:503}}, {response:{status:429}}]) {
  for (const existing of [null, {id:'current'}]) {
    test(`temporary ${failure.code || failure.response.status} preserves credentials and recovers (${!!existing})`, async () => {
      const h = harness(); h.state.user = existing;
      const pending = h.refresh(); h.reject(failure); await pending;
      assert.equal(h.state.token, 'old-token'); assert.equal(h.state.user, existing);
      assert.equal(h.state.loading, false); assert.match(h.state.refreshError, /try again/);
      assert.deepEqual(h.calls, []);
      h.api.get = async () => ({data:{user:{id:'recovered'}}});
      await h.refresh();
      assert.equal(h.state.user.id, 'recovered'); assert.equal(h.state.refreshError, null);
    });
  }
}
test('terms rejection clears session instead of allowing stale access', async () => {
  const h = harness(); h.state.user = {id:'old'};
  const pending = h.refresh(); h.reject({response:{status:403}}); await pending;
  assert.equal(h.state.token, null); assert.equal(h.state.user, null);
  assert.equal(h.state.refreshError, null);
  assert.deepEqual(h.calls, ['remove', 'suspend', 'user']);
});

for (const outcome of ['success', '401', '503']) {
  test(`superseded same-account refresh ${outcome} cannot undo newer success`, async () => {
    const h = harness(), pending = [];
    h.api.get = () => new Promise((resolve, reject) => pending.push({resolve,reject}));
    const old = h.refresh(), latest = h.refresh();
    pending[1].resolve({data:{user:{id:'current',xp:40}}}); await latest;
    if (outcome === 'success') pending[0].resolve({data:{user:{id:'current',xp:20}}});
    else pending[0].reject({response:{status:Number(outcome)}});
    await old;
    assert.equal(h.state.user?.xp,40);assert.equal(h.state.token,'old-token');
    assert.equal(h.state.refreshError,null);
    assert.deepEqual(h.calls,['user','configure:current']);
  });
}
test('older completion cannot finish loading while latest refresh is pending', async () => {
  const h=harness(), pending=[];
  h.api.get=()=>new Promise(resolve=>pending.push(resolve));
  const old=h.refresh(), latest=h.refresh();
  pending[0]({data:{user:{id:'old'}}});await old;
  assert.equal(h.state.loading,true);assert.equal(h.state.user,null);
  pending[1]({data:{user:{id:'current'}}});await latest;
  assert.equal(h.state.loading,false);assert.equal(h.state.user.id,'current');
});
test('older success cannot clear the latest refresh failure', async () => {
  const h=harness(), pending=[];
  h.api.get=()=>new Promise((resolve,reject)=>pending.push({resolve,reject}));
  const old=h.refresh(), latest=h.refresh();
  pending[1].reject({response:{status:503}});await latest;
  pending[0].resolve({data:{user:{id:'stale'}}});await old;
  assert.match(h.state.refreshError,/try again/);assert.equal(h.state.user,null);
});

test('missing token clears identity and suspends purchases without transport', async () => {
  const h = harness(null); h.state.user = {id:'old'};
  h.api.get = () => { throw new Error('must not request without token'); };
  await h.refresh();
  assert.equal(h.state.user, null); assert.equal(h.state.loading, false);
  assert.deepEqual(h.calls, ['suspend', 'user']);
});
test('pending deletion refresh suspends purchases and retains recovery session', async () => {
  const h = harness(), pending = h.refresh();
  h.resolve({data:{user:{id:'current',account_deletion_pending:true}}}); await pending;
  assert.equal(h.state.token, 'old-token');
  assert.equal(h.state.user.account_deletion_pending, true);
  assert.deepEqual(h.calls, ['user', 'suspend']);
});

for (const data of ['<!doctype html><html>RMC</html>', null, {}, [], {user:[]}, {user:{id:' '}}, {user:{id:1}}]) {
  for (const existing of [null, {id:'current'}]) {
    test('malformed refresh preserves credentials and existing profile: ' + JSON.stringify([data, existing]), async () => {
      const h = harness(); h.state.user = existing;
      const pending = h.refresh(); h.resolve({data}); await pending;
      assert.equal(h.state.token, 'old-token');
      assert.equal(h.state.user, existing);
      assert.equal(h.state.loading, false);
      assert.match(h.state.refreshError, /Unable to refresh/);
      assert.deepEqual(h.calls, []);
    });
  }
}


for (const pendingDeletion of [false, true]) {
  test(`refresh rejects another account for an already verified token (pending=${pendingDeletion})`, async () => {
    const h = harness();
    h.api.get = async () => ({data:{user:{id:'current',xp:40}}});
    await h.refresh();
    const original = h.state.user;
    h.calls.length = 0;
    let requests = 0;
    h.api.get = async () => {
      requests += 1;
      return {data:{user:{id:'other-account',xp:900,account_deletion_pending:pendingDeletion}}};
    };
    await h.refresh();
    assert.equal(h.state.user, original);
    assert.equal(h.state.token, 'old-token');
    assert.equal(h.state.loading, false);
    assert.match(h.state.refreshError, /Unable to refresh/);
    assert.deepEqual(h.calls, []);
    assert.equal(requests, 1); // No automatic retry or destructive sign-out.
    h.api.get = async () => ({data:{user:{id:'current',xp:50}}});
    await h.refresh();
    assert.equal(h.state.user.id, 'current');
    assert.equal(h.state.user.xp, 50);
    assert.equal(h.state.refreshError, null);
    assert.deepEqual(h.calls, ['user', 'configure:current']);
  });
}

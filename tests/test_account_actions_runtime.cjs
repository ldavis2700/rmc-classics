const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/src/context/AuthContext.jsx'), 'utf8');
const start = source.indexOf('  const deleteAccount = async');
const end = source.indexOf('\n  return (', start);
assert(start >= 0 && end > start);
// Actual account-action bodies, fake only transport/storage/UI/native edges.
function harness(token = 'original-token') {
  let resolve, reject;
  const pending = new Promise((yes, no) => { resolve = yes; reject = no; });
  const calls = [];
  const state = { token, user: { id: 'original-user' } };
  const verifiedSession = {current:{token,accountId:state.user.id}};
  const actions = vm.runInNewContext(`${source.slice(start, end)}\n({ deleteAccount, submitScore })`, {
    verifiedSession,
    scheduleCleanup: () => {},
    get user() { return state.user; },
    refresh: async () => calls.push('refresh'),
    authAttempt: { current: 0 }, scoreBatch: { current: null },
    localStorage: { getItem: () => state.token, removeItem: () => { state.token = null; calls.push('remove'); } },
    api: { delete: () => { calls.push('request'); return pending; }, post: () => { calls.push('request'); return pending; } },
    setRefreshError: error => { state.refreshError = error; },
    setUser: (user) => { state.user = user; calls.push('user'); },
    suspendIAP: () => calls.push('suspend'),
    submitLeaderboardScore: () => calls.push('leaderboard'),
    formatApiErrorDetail: () => 'Request failed',
  });
  return { state, calls, actions, resolve, reject, verifiedSession };
}
const score = { game_id: 'spades', score: 100 };
for (const action of ['deleteAccount', 'submitScore']) {
  for (const token of [null, 'new-token']) {
    test(`${action} delayed completion preserves ${token ? 'new login' : 'logout'}`, async () => {
      const h = harness();
      const pending = h.actions[action](action === 'submitScore' ? score : 'fixture');
      h.state.token = token; h.state.user = token ? { id: 'new-user' } : null;
      h.resolve({ data: { user: { id: 'original-user' }, xp_gained: 20 } });
      const result = await pending;
      assert.equal(result.ok, false);
      assert.match(result.error, /Account changed/);
      assert.equal(h.state.token, token);
      assert.equal(h.state.user?.id || null, token ? 'new-user' : null);
      assert.deepEqual(h.calls, ['request']);
    });
  }
  test(`${action} without a session does not send a request`, async () => {
    const h = harness(null);
    assert.equal((await h.actions[action](score)).ok, false);
    assert.deepEqual(h.calls, []);
  });
  test(`${action} failed request leaves session intact`, async () => {
    const h = harness(); const pending = h.actions[action](score);
    h.reject(new Error('Network failure'));
    assert.equal((await pending).ok, false);
    assert.equal(h.state.token, 'original-token');
    assert.deepEqual(h.calls, ['request', 'refresh']);
  });
}
test('current successful deletion still signs out and suspends purchases', async () => {
  const h = harness(); const pending = h.actions.deleteAccount('fixture');
  h.resolve({data:{deleted:true}}); assert.equal((await pending).ok, true);
  assert.equal(h.state.token, null); assert.equal(h.state.user, null);
  assert.deepEqual(h.calls, ['request', 'remove', 'suspend', 'user']);
});
test('current successful score still updates profile, awards and leaderboard', async () => {
  const h = harness(); const pending = h.actions.submitScore(score);
  h.resolve({ data: { user: { id: 'original-user', xp: 120 }, xp_gained: 20 } });
  const result = await pending;
  assert.equal(result.ok, true); assert.equal(result.xp_gained, 20);
  assert.equal(h.state.user.xp, 120);
  assert.deepEqual(h.calls, ['request', 'user', 'leaderboard']);
});

test('overlapping scores cannot roll profile back when responses arrive out of order', async () => {
  const requests = [], state = { user: { id: 'player', xp: 0 } };
  const actions = vm.runInNewContext(`${source.slice(start, end)}\n({submitScore})`, {
    get user() { return state.user; },
    verifiedSession: {current:{token:'same-token',accountId:'player'}},
    localStorage: { getItem: () => 'same-token' },
    api: { post: () => new Promise(resolve => requests.push(resolve)) },
    setRefreshError() {}, setUser: user => { state.user = user; },
    submitLeaderboardScore() {}, formatApiErrorDetail() {},
    scoreBatch: { current: null },
    refresh: async () => { state.user = { id: 'player', xp: 40 }; },
  });
  const first = actions.submitScore(score), second = actions.submitScore(score);
  requests[1]({ data: { user: { id: 'player', xp: 40 }, xp_gained: 20 } });
  assert.equal((await second).xp_gained, 20);
  requests[0]({ data: { user: { id: 'player', xp: 20 }, xp_gained: 20 } });
  assert.equal((await first).xp_gained, 20);
  assert.equal(state.user.xp, 40);
});

function overlappingHarness() {
  const posts = [], gets = [], state = { token: 'original', user: { id: 'player', xp: 0 } };
  const refreshStart = source.indexOf('  const refresh = useCallback');
  const refreshEnd = source.indexOf('\n  useEffect(', refreshStart);
  const actions = vm.runInNewContext(`${source.slice(refreshStart, refreshEnd)}\n${source.slice(start, end)}\n({submitScore})`, {
    get user() { return state.user; },
    verifiedSession: {current:{token:'original',accountId:'player'}},
    useCallback: fn => fn, scoreBatch: { current: null }, refreshAttempt: { current: 0 },
    localStorage: { getItem: () => state.token },
    api: {
      post: () => new Promise((resolve, reject) => posts.push({resolve, reject})),
      get: () => new Promise((resolve, reject) => gets.push({resolve, reject})),
    },
    setUser: user => { state.user = user; }, setRefreshError: e => { state.error = e; },
    setLoading() {}, configureIAP: async () => {}, suspendIAP() {},
    submitLeaderboardScore() {}, formatApiErrorDetail: () => 'failed',
  });
  return { posts, gets, state, actions };
}
const tick = () => new Promise(resolve => setImmediate(resolve));
test('overlap reconciles once even when one score request fails', async () => {
  const h = overlappingHarness(), a = h.actions.submitScore(score), b = h.actions.submitScore(score);
  h.posts[0].reject(new Error('offline')); assert.equal((await a).ok, false);
  h.posts[1].resolve({data:{user:{id:'player',xp:20},xp_gained:20}}); await tick();
  assert.equal(h.gets.length, 1); assert.equal(h.state.user.xp, 0);
  h.gets[0].resolve({data:{user:{id:'player',xp:20}}}); assert.equal((await b).ok, true);
  assert.equal(h.state.user.xp,20); assert.equal(h.posts.length,2);
});
test('old reconciliation cannot replace a subsequent score batch', async () => {
  const h = overlappingHarness(), a = h.actions.submitScore(score), b = h.actions.submitScore(score);
  h.posts[0].resolve({data:{user:{id:'player',xp:20}}}); await a;
  h.posts[1].resolve({data:{user:{id:'player',xp:40}}}); await tick();
  const c = h.actions.submitScore(score);
  h.posts[2].resolve({data:{user:{id:'player',xp:60}}}); await c;
  h.gets[0].resolve({data:{user:{id:'player',xp:40}}}); await b;
  assert.equal(h.state.user.xp,60);
});
test('failed reconciliation preserves existing profile and surfaces retry state', async () => {
  const h = overlappingHarness(), a = h.actions.submitScore(score), b = h.actions.submitScore(score);
  h.posts[0].resolve({data:{user:{id:'player',xp:20},xp_gained:20}}); await a;
  h.posts[1].resolve({data:{user:{id:'player',xp:40},xp_gained:20}}); await tick();
  h.gets[0].reject(new Error('offline'));
  assert.equal((await b).xp_gained,20); assert.equal(h.state.user.xp,0);
  assert.match(h.state.error,/Unable to refresh/); assert.equal(h.posts.length,2);
});
test('account change during reconciliation preserves the new account', async () => {
  const h = overlappingHarness(), a = h.actions.submitScore(score), b = h.actions.submitScore(score);
  h.posts[0].resolve({data:{user:{id:'player',xp:20}}}); await a;
  h.posts[1].resolve({data:{user:{id:'player',xp:40}}}); await tick();
  h.state.token='new';h.state.user={xp:99};
  h.gets[0].resolve({data:{user:{id:'player',xp:40}}});await b;
  assert.equal(h.state.user.xp,99);
});

for (const failure of [new Error('timeout'), {response:{status:500}}]) {
  const label = failure.response ? '500' : 'timeout';
  test(`uncertain ${label} reconciliation cannot replace a newer score batch`, async () => {
    const h = overlappingHarness(), first = h.actions.submitScore(score);
    h.posts[0].reject(failure); await tick();
    assert.equal(h.gets.length, 1);
    const next = h.actions.submitScore(score);
    h.posts[1].resolve({data:{user:{id:'player',xp:60},xp_gained:20}}); await next;
    h.gets[0].resolve({data:{user:{id:'player',xp:40}}});
    const result = await first;
    assert.equal(result.ok, false); assert.equal(result.uncertain, true);
    assert.equal(h.state.user.xp, 60); assert.equal(h.posts.length, 2);
  });
  test(`uncertain ${label} reconciliation cannot replace a new account`, async () => {
    const h = overlappingHarness(), first = h.actions.submitScore(score);
    h.posts[0].reject(failure); await tick();
    assert.equal(h.gets.length, 1);
    h.state.token = 'new-account'; h.state.user = {xp:99};
    h.gets[0].resolve({data:{user:{id:'player',xp:40}}}); await first;
    assert.equal(h.state.user.xp, 99); assert.equal(h.posts.length, 1);
  });
}

for (const [label, data] of [
  ['HTML shell', '<!doctype html><html>RMC CLASSICS</html>'],
  ['missing body', undefined], ['null', null], ['array', []], ['empty object', {}],
  ['false deletion', {deleted:false}], ['string deletion', {deleted:'true'}],
  ['numeric deletion', {deleted:1}], ['ok without deletion', {ok:true}],
]) {
  test('unconfirmed deletion: ' + label + ' preserves session and reconciles without resending', async () => {
    const h = harness(); const pending = h.actions.deleteAccount('fixture');
    h.resolve({data});
    const result = await pending;
    assert.equal(result.ok, false);
    assert.match(result.error, /Unable to confirm account deletion/);
    assert.equal(h.state.token, 'original-token');
    assert.equal(h.state.user.id, 'original-user');
    assert.deepEqual(h.calls, ['request', 'refresh']);
  });
}

for (const [label, data] of [
  ['HTML shell', '<!doctype html><html>RMC CLASSICS</html>'],
  ['missing body', undefined], ['null', null], ['array', []], ['empty object', {}],
  ['null user', {user:null}], ['array user', {user:[]}], ['string user', {user:'player'}],
  ['missing identity', {user:{xp:20}}], ['blank identity', {user:{id:'  '}}],
  ['numeric identity', {user:{id:42}}],
]) {
  test('unconfirmed score: ' + label + ' preserves profile and reconciles without resending', async () => {
    const h = harness(); const pending = h.actions.submitScore(score);
    h.resolve({data});
    const result = await pending;
    assert.equal(result.ok, false);
    assert.equal(result.uncertain, true);
    assert.match(result.error, /Unable to confirm whether your score was saved/);
    assert.equal(h.state.token, 'original-token');
    assert.equal(h.state.user.id, 'original-user');
    assert.deepEqual(h.calls, ['request', 'refresh']);
  });
}

test('malformed score overlapping a valid score reconciles once after both settle', async () => {
  const h = overlappingHarness(), a = h.actions.submitScore(score), b = h.actions.submitScore(score);
  h.posts[0].resolve({data:'<html>RMC CLASSICS</html>'});
  const invalid = await a;
  assert.equal(invalid.ok, false); assert.equal(invalid.uncertain, true);
  assert.equal(h.gets.length, 0); assert.equal(h.state.user.xp, 0);
  h.posts[1].resolve({data:{user:{id:'player',xp:40},xp_gained:20}}); await tick();
  assert.equal(h.gets.length, 1); assert.equal(h.state.user.xp, 0);
  h.gets[0].resolve({data:{user:{id:'player',xp:40}}});
  assert.equal((await b).ok, true); assert.equal(h.state.user.xp, 40);
  assert.equal(h.posts.length, 2);
});

for (const nextState of ['new score batch', 'new account']) {
  test('malformed score reconciliation preserves ' + nextState, async () => {
    const h = overlappingHarness(), first = h.actions.submitScore(score);
    h.posts[0].resolve({data:{user:{}}}); await tick();
    assert.equal(h.gets.length, 1);
    if (nextState === 'new score batch') {
      const next = h.actions.submitScore(score);
      h.posts[1].resolve({data:{user:{id:'player',xp:60},xp_gained:20}}); await next;
    } else {
      h.state.token = 'new-account'; h.state.user = {id:'new-player',xp:99};
    }
    h.gets[0].resolve({data:{user:{id:'player',xp:40}}});
    const result = await first;
    assert.equal(result.ok, false); assert.equal(result.uncertain, true);
    assert.equal(h.state.user.xp, nextState === 'new score batch' ? 60 : 99);
    assert.equal(h.posts.length, nextState === 'new score batch' ? 2 : 1);
  });
}

for (const [label, fields] of [
  ['string XP', {xp_gained:'20'}], ['object XP', {xp_gained:{amount:20}}],
  ['negative XP', {xp_gained:-1}], ['fractional XP', {xp_gained:1.5}],
  ['nonfinite XP', {xp_gained:Infinity}], ['null XP', {xp_gained:null}],
  ['string challenge flag', {challenge_completed:'false'}],
  ['numeric freeze flag', {freeze_used:1}], ['null freeze flag', {freeze_used:null}],
  ['string badges', {newly_unlocked_badges:'first_win'}],
  ['object badges', {newly_unlocked_badges:{length:1}}],
  ['null badges', {newly_unlocked_badges:null}],
  ['null badge entry', {newly_unlocked_badges:[null]}],
  ['missing badge fields', {newly_unlocked_badges:[{id:'first_win'}]}],
  ['object badge label', {newly_unlocked_badges:[{id:'first_win',name:{text:'Win'},desc:'Win',icon:'X',color:'#FFFFFF'}]}],
]) {
  test('malformed score award: ' + label + ' does not reach profile or leaderboard', async () => {
    const h = harness(), pending = h.actions.submitScore(score);
    h.resolve({data:{user:{id:'original-user',xp:120},...fields}});
    const result = await pending;
    assert.equal(result.ok, false); assert.equal(result.uncertain, true);
    assert.equal(h.state.user.id, 'original-user'); assert.equal(h.state.user.xp, undefined);
    assert.deepEqual(h.calls, ['request','refresh']);
  });
}
test('valid score award metadata is preserved including zero and false values', async () => {
  const h = harness(), pending = h.actions.submitScore(score);
  const badge = {id:'first_win',name:'First Blood',desc:'Win your first game',icon:'X',color:'#FF479A'};
  h.resolve({data:{user:{id:'original-user'},xp_gained:0,challenge_completed:false,freeze_used:false,newly_unlocked_badges:[badge]}});
  const result = await pending;
  assert.equal(result.ok,true); assert.equal(result.xp_gained,0);
  assert.equal(result.challenge_completed,false); assert.equal(result.freeze_used,false);
  assert.deepEqual(result.newly_unlocked_badges,[badge]);
  assert.deepEqual(h.calls,['request','user','leaderboard']);
});

test('score response for another identity cannot replace profile or award a leaderboard result', async () => {
  const h = harness(); const pending = h.actions.submitScore(score);
  h.resolve({data:{user:{id:'other-user',xp:999},xp_gained:50}});
  const result = await pending;
  assert.equal(result.ok,false);
  assert.equal(result.uncertain,true);
  assert.equal(h.state.user.id,'original-user');
  assert.equal(h.state.user.xp,undefined);
  assert.deepEqual(h.calls,['request','refresh']);
});

for (const scenario of ['other-tab token','unverified session','different verified account','pending deletion']) {
  test('score dispatch rejects '+scenario+' before transport', async () => {
    const h=harness();
    if(scenario==='other-tab token') h.state.token='new-token';
    if(scenario==='unverified session') h.verifiedSession.current=null;
    if(scenario==='different verified account') h.verifiedSession.current.accountId='other-user';
    if(scenario==='pending deletion') h.verifiedSession.current.pendingDeletion=true;
    const pending=h.actions.submitScore(score);
    h.resolve({data:{user:{id:'original-user'},xp_gained:20}});
    assert.equal((await pending).ok,false);
    assert.deepEqual(h.calls,[]);
    assert.equal(h.state.user.id,'original-user');
  });
}
test('score dispatch resumes after the new account and token are verified',async()=>{
  const h=harness();
  h.state.token='new-token';h.state.user={id:'new-user'};
  h.verifiedSession.current={token:'new-token',accountId:'new-user'};
  const pending=h.actions.submitScore(score);
  h.resolve({data:{user:{id:'new-user'},xp_gained:20}});
  assert.equal((await pending).ok,true);
  assert.deepEqual(h.calls,['request','user','leaderboard']);
});

for (const nextToken of [null,'new-account']) {
  test('successful score awaiting reconciliation cannot deliver old awards after '+(nextToken?'account switch':'logout'),async()=>{
    const h=overlappingHarness(), a=h.actions.submitScore(score), b=h.actions.submitScore(score);
    h.posts[0].resolve({data:{user:{id:'player',xp:20},xp_gained:20}});await a;
    h.posts[1].resolve({data:{user:{id:'player',xp:40},xp_gained:20}});await tick();
    assert.equal(h.gets.length,1);
    h.state.token=nextToken;h.state.user=nextToken?{id:'new-player',xp:99}:null;
    h.gets[0].resolve({data:{user:{id:'player',xp:40}}});
    const result=await b;
    assert.equal(result.ok,false);
    assert.match(result.error,/Account changed/);
    assert.equal(result.xp_gained,undefined);
    assert.equal(result.user,undefined);
    assert.equal(h.state.user?.id||null,nextToken?'new-player':null);
    assert.equal(h.posts.length,2);
    assert.equal(h.gets.length,1);
  });
}

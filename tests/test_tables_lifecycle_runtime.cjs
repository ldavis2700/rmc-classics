const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/src/pages/Tables.jsx'), 'utf8');
const marker = 'export default function Tables() {';
const start = source.indexOf(marker), end = source.indexOf('  return <section', start);
assert(start >= 0 && end > start);

// Execute the component's actual hooks and handlers. Deferred transport deliberately
// ignores abort so the tests also cover a response already queued during cleanup.
function harness() {
  const slots = [], requests = [], navigations = [], effects = [];
  let cursor = 0, effectCursor = 0, mounted = true, lateWrites = 0;
  const request = (method, url, body, config) => new Promise((resolve, reject) => {
    requests.push({ method, url, body, config, resolve, reject });
  });
  const run = vm.runInNewContext('(function(){' + source.slice(start + marker.length, end) +
    '\nreturn { enter, busy, error, current, setCode, setGame };})', {
    AbortController, encodeURIComponent,
    useSearchParams: () => [new URLSearchParams('game=spades')],
    useNavigate: () => url => navigations.push(url),
    formatApiErrorDetail: detail => detail || 'Request failed',
    api: { get: (url, config) => request('get', url, null, config),
      post: (url, body, config) => request('post', url, body, config) },
    useRef: value => { const i = cursor++; return slots[i] || (slots[i] = { current: value }); },
    useState: value => { const i = cursor++; if (!(i in slots)) slots[i] = value;
      return [slots[i], next => { if (!mounted) lateWrites++; slots[i] = next; }]; },
    useEffect: fn => { const i = effectCursor++; if (!effects[i]) effects[i] = { fn, cleanup: fn() }; },
  });
  const render = () => { cursor = effectCursor = 0; return run(); };
  render();
  return { render, requests, navigations, get lateWrites() { return lateWrites; },
    unmount() { effects.forEach(e => e.cleanup?.()); mounted = false; },
    replay() { effects.forEach(e => e.cleanup?.()); effects.forEach(e => { e.cleanup = e.fn(); }); },
  };
}
const settle = () => new Promise(resolve => setImmediate(resolve));

for (const outcome of ['resolve', 'reject']) {
  test('late current-table ' + outcome + ' does not update an unmounted page', async () => {
    const h = harness(), request = h.requests[0];
    h.unmount();
    assert.equal(request.config.signal.aborted, true);
    request[outcome](outcome === 'resolve' ? { data: { room: { id: 'OLDTABLE' } } } : Error('offline'));
    await settle(); assert.equal(h.lateWrites, 0);
  });
  for (const join of [false, true]) test('late ' + (join ? 'join' : 'create') + ' ' + outcome + ' cannot reopen a departed table', async () => {
    const h = harness(); h.render().setCode('ABCD1234');
    const pending = h.render().enter('private', join), request = h.requests[1];
    h.unmount();
    request[outcome](outcome === 'resolve' ? { data: { id: 'ABCD1234' } } : Error('offline'));
    await pending;
    assert.deepEqual(h.navigations, []);
    assert.equal(h.lateWrites, 0);
    assert.equal(request.config.signal.aborted, true);
    assert.equal(h.requests.length, 2, 'a cancelled mutation must not be retried');
  });
}
test('current-table lookup still shows the resumable table', async () => {
  const h = harness(); h.requests[0].resolve({ data: { room: { id: 'CURRENT1' } } });
  await settle(); assert.equal(h.render().current.id, 'CURRENT1');
});
test('double click creates exactly one table and navigates once', async () => {
  const h = harness(), actions = h.render();
  const first = actions.enter('public'), second = actions.enter('private');
  assert.equal(h.requests.length, 2); assert.equal(h.render().busy, true);
  assert.equal(h.requests[1].body.game, 'spades'); assert.equal(h.requests[1].body.visibility, 'public');
  h.requests[1].resolve({ data: { id: 'NEWTABLE' } }); await Promise.all([first, second]);
  assert.deepEqual(h.navigations, ['/table/NEWTABLE']); assert.equal(h.render().busy, false);
});
test('failed join displays an error and unlocks an explicit retry', async () => {
  const h = harness(); h.render().setCode('ABCD1234');
  const pending = h.render().enter('private', true);
  assert.equal(h.requests[1].url, '/tables/ABCD1234/join');
  h.requests[1].reject({ response: { data: { detail: 'Table expired' } } }); await pending;
  assert.equal(h.render().error, 'Table expired'); assert.equal(h.render().busy, false);
  const retry = h.render().enter('private', true); assert.equal(h.requests.length, 3);
  h.requests[2].resolve({ data: { id: 'ABCD1234' } }); await retry;
  assert.deepEqual(h.navigations, ['/table/ABCD1234']);
});
test('effect replay discards old lookup and does not let old completion unlock the new request', async () => {
  const h = harness(), old = h.render().enter('private');
  h.replay();
  const next = h.render().enter('public');
  assert.equal(h.requests.length, 4);
  h.requests[0].resolve({ data: { room: { id: 'OLDTABLE' } } });
  h.requests[1].resolve({ data: { id: 'OLDTABLE' } }); await old; await settle();
  assert.equal(h.render().current, null); assert.equal(h.render().busy, true);
  assert.deepEqual(h.navigations, []);
  await h.render().enter('public'); assert.equal(h.requests.length, 4);
  h.requests[3].resolve({ data: { id: 'NEWTABLE' } }); await next;
  assert.deepEqual(h.navigations, ['/table/NEWTABLE']); assert.equal(h.render().busy, false);
});

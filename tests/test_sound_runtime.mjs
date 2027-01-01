import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const source = await readFile(new URL('../frontend/src/lib/sound.js', import.meta.url), 'utf8');
function fixture(failAt, stored) {
  const calls = [];
  let failure = failAt;
  const step = (name, value) => { calls.push(name); if (failure === name) throw Error('Audio unavailable'); return value; };
  const context = {
    state: 'running', currentTime: 0, destination: {},
    resume() { return step('resume', Promise.resolve()); },
    createOscillator() { return step('oscillator', {
      frequency: {}, connect() { step('connect'); }, start() { step('start'); }, stop() { step('stop'); },
    }); },
    createGain() { return step('gain', {
      gain: { setValueAtTime() { step('volume'); }, exponentialRampToValueAtTime() { step('ramp'); } },
      connect() { step('connect'); },
    }); },
  };
  const window = { AudioContext: function () { return step('constructor', context); } };
  const localStorage = { getItem: () => stored, setItem: () => {} };
  const api = new Function('window', 'localStorage', source.replaceAll('export ', '') +
    '; return { sfx, setSoundEnabled, isSoundEnabled };')(window, localStorage);
  return { ...api, calls, context, window, recover: () => { failure = null; } };
}

for (const stage of ['constructor', 'resume', 'oscillator', 'gain', 'volume', 'ramp', 'connect', 'start', 'stop']) {
  test('optional sound failure at ' + stage + ' never interrupts the caller', () => {
    const f = fixture(stage);
    if (stage === 'resume') f.context.state = 'suspended';
    for (const sound of Object.values(f.sfx)) {
      let actionCompleted = false;
      assert.doesNotThrow(() => { sound(); actionCompleted = true; });
      assert.equal(actionCompleted, true);
    }
  });
}
test('normal effects play and disabling sound prevents audio allocation', () => {
  const f = fixture();
  f.sfx.click();
  assert.equal(f.calls.filter(x => x === 'start').length, 1);
  f.sfx.win();
  assert.equal(f.calls.filter(x => x === 'start').length, 5);
  f.setSoundEnabled(false);
  const before = f.calls.length;
  for (const sound of Object.values(f.sfx)) sound();
  assert.equal(f.calls.length, before);
  assert.equal(f.isSoundEnabled(), false);
});
test('persisted off and unsupported audio remain silent', () => {
  const off = fixture(null, 'off');
  off.sfx.click();off.sfx.win();assert.deepEqual(off.calls, []);
  const unsupported = fixture();
  delete unsupported.window.AudioContext;
  unsupported.sfx.click();unsupported.sfx.win();assert.deepEqual(unsupported.calls, []);
});
test('sound can recover on a later gesture after context creation fails', () => {
  const f = fixture('constructor');
  assert.doesNotThrow(() => f.sfx.click());
  f.recover(); f.sfx.click();
  assert.equal(f.calls.filter(x => x === 'start').length, 1);
});
test('rejected resume promise does not leak or interrupt effects', async () => {
  const f = fixture();
  f.context.state = 'suspended';
  f.context.resume = () => Promise.reject(Error('Resume denied'));
  assert.doesNotThrow(() => { f.sfx.click(); f.sfx.win(); });
  await new Promise(resolve => setImmediate(resolve));
});

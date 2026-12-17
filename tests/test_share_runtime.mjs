import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

// Execute the actual application module. Only browser capabilities are faked;
// no Capacitor/plugin behavior or signed-device acceptance is asserted here.
const source = await readFile(new URL('../frontend/src/lib/native.js', import.meta.url), 'utf8');
const { share } = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
const payload = { title: 'Spades result', text: 'Play with me', url: 'https://rmcclassics.com/play/spades?ref=player-share' };
async function withNavigator(value, run) {
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  try {
    if (value === undefined) delete globalThis.navigator;
    else Object.defineProperty(globalThis, 'navigator', { configurable: true, value });
    await run();
  } finally {
    if (descriptor) Object.defineProperty(globalThis, 'navigator', descriptor);
    else delete globalThis.navigator;
  }
}

test('successful Web Share sends the exact payload and does not copy', async () => {
  const calls = [];
  await withNavigator({ share: async (data) => calls.push(data), clipboard: {
    writeText: async () => assert.fail('Successful sharing must not also copy'),
  } }, async () => assert.equal(await share(payload), true));
  assert.deepEqual(calls, [payload]);
});

test('cancelling Web Share never falls back to copying', async () => {
  for (const error of [new DOMException('User dismissed share sheet', 'AbortError'), new Error('Share CANCELED')]) {
    await withNavigator({ share: async () => { throw error; }, clipboard: {
      writeText: async () => assert.fail('Cancellation must not write to the clipboard'),
    } }, async () => assert.equal(await share(payload), null));
  }
});

test('denied Web Share falls back to the exact text and public URL', async () => {
  const copied = [];
  await withNavigator({ share: async () => { throw new DOMException('Denied', 'NotAllowedError'); },
    clipboard: { writeText: async (text) => copied.push(text) },
  }, async () => assert.equal(await share(payload), true));
  assert.deepEqual(copied, [`${payload.text} ${payload.url}`]);
});

test('clipboard alone works when Web Share is unavailable', async () => {
  const copied = [];
  await withNavigator({ clipboard: { writeText: async (text) => copied.push(text) } }, async () => {
    assert.equal(await share({ url: payload.url }), true);
  });
  assert.deepEqual(copied, [payload.url]);
});

test('failure of both sharing and clipboard returns false', async () => {
  let attempts = 0;
  await withNavigator({ share: async () => { throw new Error('Unavailable'); }, clipboard: {
    writeText: async () => { attempts += 1; throw new Error('Clipboard denied'); },
  } }, async () => assert.equal(await share(payload), false));
  assert.equal(attempts, 1);
});

test('missing browser capabilities fail safely without exceptions', async () => {
  for (const navigator of [undefined, {}, { clipboard: {} }]) {
    await withNavigator(navigator, async () => assert.equal(await share(payload), false));
  }
});


// Dependency seam only: execute the real native wrapper with a simulated
// Capacitor import. These tests do not validate an installed plugin/share sheet.
function nativeFixture({ plugin, importError, navigator = {} } = {}) {
  const imports = [];
  const code = source.replaceAll("export ", "")
    .replace('import("@capacitor/share")', 'loadShare()');
  const loadShare = async () => {
    imports.push("@capacitor/share");
    if (importError) throw importError;
    return { Share: plugin };
  };
  const api = new Function("window", "navigator", "loadShare",
    code + "; return { share };")(
    { Capacitor: { isNativePlatform: () => true } }, navigator, loadShare);
  return { ...api, imports };
}

test('native sharing forwards exact payload once and avoids web/clipboard', async () => {
  const calls = [];
  const f = nativeFixture({ plugin: { share: async data => calls.push(data) },
    navigator: { share: () => assert.fail('No duplicate web share'),
      clipboard: { writeText: () => assert.fail('No duplicate clipboard write') } } });
  assert.equal(await f.share({ ...payload, dialogTitle: 'Invite a friend' }), true);
  assert.deepEqual(calls, [{ ...payload, dialogTitle: 'Invite a friend' }]);
  assert.deepEqual(f.imports, ['@capacitor/share']);
});

test('native cancellation does not invoke another share or copy', async () => {
  for (const message of ['Share canceled', 'Share cancelled', 'User CANCELLED sharing']) {
    const f = nativeFixture({ plugin: { share: async () => { throw Error(message); } },
      navigator: { share: () => assert.fail('Cancellation must not reopen share'),
        clipboard: { writeText: () => assert.fail('Cancellation must not copy') } } });
    assert.equal(await f.share(payload), null);
  }
});

test('native share remains pending until the plugin completes', async () => {
  let complete;
  const f = nativeFixture({ plugin: { share: () => new Promise(resolve => { complete = resolve; }) } });
  let settled = false;
  const result = f.share(payload).then(value => { settled = true; return value; });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(settled, false);
  complete();
  assert.equal(await result, true);
});

test('native plugin load failure falls back to web with exact public payload', async () => {
  const calls = [];
  const f = nativeFixture({ importError: Error('Plugin unavailable'),
    navigator: { share: async data => calls.push(data),
      clipboard: { writeText: () => assert.fail('Successful web share must not copy') } } });
  assert.equal(await f.share(payload), true);
  assert.deepEqual(calls, [payload]);
});

test('native plugin rejection and web rejection copy exactly once', async () => {
  const calls = [];
  const f = nativeFixture({ plugin: { share: async () => { calls.push('native'); throw Error('Unavailable'); } },
    navigator: { share: async () => { calls.push('web'); throw Error('Denied'); },
      clipboard: { writeText: async text => calls.push(text) } } });
  assert.equal(await f.share(payload), true);
  assert.deepEqual(calls, ['native', 'web', payload.text + ' ' + payload.url]);
});

test('web cancellation after native failure stops the fallback chain', async () => {
  const f = nativeFixture({ importError: Error('Missing plugin'),
    navigator: { share: async () => { throw new DOMException('Dismissed', 'AbortError'); },
      clipboard: { writeText: () => assert.fail('Cancelled fallback must not copy') } } });
  assert.equal(await f.share(payload), null);
});

test('native and all fallback failures report false without leaking rejection', async () => {
  const f = nativeFixture({ plugin: { share: async () => { throw Error('Plugin failed'); } },
    navigator: { share: async () => { throw Error('Web failed'); },
      clipboard: { writeText: async () => { throw Error('Clipboard failed'); } } } });
  assert.equal(await f.share(payload), false);
});

test('native missing payload uses explicit safe defaults', async () => {
  const calls = [];
  const f = nativeFixture({ plugin: { share: async data => calls.push(data) } });
  assert.equal(await f.share(), true);
  assert.deepEqual(calls, [{ title: 'RMC CLASSICS', text: '', url: '', dialogTitle: 'Share RMC CLASSICS' }]);
});

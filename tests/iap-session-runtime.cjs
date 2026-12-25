// Execute the real ESM module with fake store/network boundaries. Never charge.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/src/lib/iap.js'), 'utf8');
const tick = () => new Promise((resolve) => setImmediate(resolve));
function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

test('unconfirmed store failure directs reconciliation without claiming payment or retrying', async () => {
  let purchases = 0;
  const { iap, calls } = await harness({ purchaseStoreProduct: async () => {
    purchases++;
    throw Error('synthetic lost provider response');
  } });
  await iap.configureIAP('account-A');
  const result = await iap.purchaseFreezePack();
  assert.equal(result.ok, false);
  assert.equal(result.cancelled, undefined);
  assert.equal(result.pending, undefined);
  assert.equal(result.freezes_available, undefined);
  assert.match(result.error, /could not be confirmed/);
  assert.match(result.error, /Restore Purchases/);
  assert.equal(purchases, 1);
  assert(!calls.some(([name]) => name === 'sync'));
  // Only a separate explicit restore reconciles the authoritative balance.
  assert.equal((await iap.restorePurchases()).ok, true);
  assert.equal(purchases, 1);
  assert.equal(calls.filter(([name]) => name === 'sync').length, 1);
});
async function harness(overrides = {}, {
  platform = 'ios',
  native = true,
  env = {
    REACT_APP_REVENUECAT_IOS_KEY: 'appl_test_only_not_a_real_key',
    REACT_APP_REVENUECAT_ANDROID_KEY: 'goog_test_only_not_a_real_key',
  },
} = {}) {
  const calls = [];
  const warnings = [];
  const store = Object.fromEntries(['configure', 'logIn', 'purchaseStoreProduct', 'restorePurchases'].map(
    (name) => [name, async (args) => { calls.push([name, args]); }],
  ));
  store.getProducts = async () => ({ products: [{ identifier: 'rmc.freeze.pack5' }] });
  Object.assign(store, overrides);
  const api = { post: async (url, body) => {
    calls.push(['sync', url, body]);
    return { data: { freezes_available: 5, credited: 5 } };
  } };
  const context = vm.createContext({
    process: { env },
    window: { Capacitor: { isNativePlatform: () => native, getPlatform: () => platform } },
    console: { warn(...args) { warnings.push(args); } },
  });
  const provider = new vm.SyntheticModule(['Purchases', 'PRODUCT_CATEGORY'], function () {
    this.setExport('Purchases', store);
    this.setExport('PRODUCT_CATEGORY', { NON_SUBSCRIPTION: 'NON_SUBSCRIPTION' });
  }, { context });
  const apiModule = new vm.SyntheticModule(['default'], function () {
    this.setExport('default', api);
  }, { context });
  const module = new vm.SourceTextModule(source, {
    context,
    importModuleDynamically: async (specifier) => {
      assert.equal(specifier, '@revenuecat/purchases-capacitor');
      if (provider.status === 'unlinked') await provider.link(() => {});
      if (provider.status === 'linked') await provider.evaluate();
      return provider;
    },
  });
  await module.link((specifier) => { assert.equal(specifier, '@/lib/api'); return apiModule; });
  await module.evaluate();
  return { iap: module.namespace, calls, api, store, warnings };
}

test('Android selects its key and reconciles the exact consumable through purchase and restore', async () => {
  const product = { identifier: 'rmc.freeze.pack5', priceString: '€2,99' };
  const lookups = [];
  const { iap, calls } = await harness({ getProducts: async (args) => {
    lookups.push(args);
    return { products: [{ identifier: 'unrelated.sku' }, product] };
  } }, { platform: 'android' });
  assert.equal(await iap.configureIAP('account-A'), true);
  assert.equal(calls[0][1].apiKey, 'goog_test_only_not_a_real_key');
  assert.equal(calls[0][1].appUserID, 'account-A');
  assert.equal(await iap.getFreezePackPrice('account-A'), '€2,99');
  assert.equal(calls.length, 1, 'price lookup must not purchase or sync');
  const purchase = await iap.purchaseFreezePack();
  assert.equal(purchase.ok, true);
  assert.equal(purchase.credited, 5);
  assert.equal(purchase.freezes_available, 5);
  assert.equal(calls.find(([name]) => name === 'purchaseStoreProduct')[1].product, product);
  assert.equal((await iap.restorePurchases()).ok, true);
  assert.equal(lookups.length, 2);
  for (const args of lookups) {
    assert.deepEqual(Array.from(args.productIdentifiers), ['rmc.freeze.pack5']);
    assert.equal(args.type, 'NON_SUBSCRIPTION');
  }
  assert.deepEqual(calls.map(([name]) => name), [
    'configure', 'purchaseStoreProduct', 'sync', 'restorePurchases', 'sync',
  ]);
  for (const [name, url, body] of calls) {
    if (name !== 'sync') continue;
    assert.equal(url, '/iap/sync');
    assert.equal(body.product_id, 'rmc.freeze.pack5');
  }
});

test('Android rejects missing, wrong-platform and malformed keys without falling back to iOS', async (t) => {
  for (const key of [undefined, '', 'goog_', 'appl_wrong_platform', 'goog_bad key', 'goog_bad\u001fkey', 'goog_' + 'x'.repeat(508)]) {
    await t.test(`invalid Android key case ${String(key).length}`, async () => {
      const { iap, calls } = await harness({ getProducts: async () => {
        assert.fail('invalid configuration must not look up store products');
      } }, { platform: 'android', env: {
        REACT_APP_REVENUECAT_IOS_KEY: 'appl_test_only_not_a_real_key',
        REACT_APP_REVENUECAT_ANDROID_KEY: key,
      } });
      assert.equal(await iap.configureIAP('account-A'), false);
      assert.equal(await iap.getFreezePackPrice('account-A'), null);
      assert.equal((await iap.purchaseFreezePack()).ok, false);
      assert.equal((await iap.restorePurchases()).ok, false);
      assert.equal(calls.length, 0);
    });
  }
});

test('web and unsupported native platforms cannot activate store operations despite valid keys', async () => {
  for (const options of [
    { platform: 'web', native: false },
    { platform: 'android', native: false },
    { platform: 'unsupported', native: true },
  ]) {
    const { iap, calls } = await harness({ getProducts: async () => {
      assert.fail('unsupported platform must not look up store products');
    } }, options);
    assert.equal(await iap.configureIAP('account-A'), false);
    assert.equal(await iap.getFreezePackPrice('account-A'), null);
    assert.equal((await iap.purchaseFreezePack()).ok, false);
    assert.equal((await iap.restorePurchases()).ok, false);
    assert.equal(calls.length, 0);
  }
});

test('purchase, restore and sync errors keep provider details out of results and logs', async () => {
  const marker = 'synthetic-private-provider-detail';
  for (const mode of ['purchase', 'restore', 'sync']) {
    const h = await harness();
    const fail = async () => { throw Object.assign(new Error(marker), { details: marker }); };
    await h.iap.configureIAP('account-A');
    if (mode === 'purchase') h.store.purchaseStoreProduct = fail;
    else if (mode === 'restore') h.store.restorePurchases = fail;
    else h.api.post = fail;
    const result = await h.iap[mode === 'restore' ? 'restorePurchases' : 'purchaseFreezePack']();
    assert.equal(result.ok, mode === 'sync');
    assert.equal(result.pending === true, mode === 'sync');
    assert.equal(typeof result.error, 'string');
    assert(result.error.length > 0);
    assert(!JSON.stringify(result).includes(marker));
    assert(h.warnings.length > 0);
    for (const args of h.warnings) {
      assert.equal(args.length, 1);
      assert.equal(typeof args[0], 'string');
      assert(!args[0].includes(marker));
    }
  }
});

test('invalid identities never configure the store or enable purchases', async () => {
  const { iap, calls } = await harness();
  for (const id of ['', null, ' account', 'account ', 'a b', 'a\u200bb', 'e\u0301', 'x'.repeat(257)]) {
    assert.equal(await iap.configureIAP(id), false);
    assert.equal((await iap.purchaseFreezePack()).ok, false);
    assert.equal((await iap.restorePurchases()).ok, false);
  }
  assert.equal(calls.length, 0);
});

test('account switches use provider login, never anonymous identity or a second configure', async () => {
  const { iap, calls } = await harness();
  assert.equal(await iap.configureIAP('account-A'), true);
  assert.equal(await iap.configureIAP('account-B'), true);
  assert.deepEqual(calls.map(([name, args]) => [name, args.appUserID]), [
    ['configure', 'account-A'], ['logIn', 'account-B'],
  ]);
});

test('overlapping configurations serialize and keep the newest account', async () => {
  const gate = deferred();
  const entered = deferred();
  const { iap, calls } = await harness({ configure: async (args) => {
    calls.push(['configure', args]); entered.resolve(); await gate.promise;
  } });
  const first = iap.configureIAP('account-A');
  await entered.promise;
  const second = iap.configureIAP('account-B');
  gate.resolve();
  assert.equal(await first, false);
  assert.equal(await second, true);
  assert.deepEqual(calls.map(([name, args]) => [name, args.appUserID]), [
    ['configure', 'account-A'], ['logIn', 'account-B'],
  ]);
});

test('switch during product lookup prevents starting a purchase', async () => {
  const gate = deferred();
  const { iap, calls } = await harness({ getProducts: () => gate.promise });
  await iap.configureIAP('account-A');
  const purchase = iap.purchaseFreezePack();
  await tick();
  await iap.configureIAP('account-B');
  gate.resolve({ products: [{ identifier: 'rmc.freeze.pack5' }] });
  assert.equal((await purchase).ok, false);
  assert(!calls.some(([name]) => ['purchaseStoreProduct', 'sync'].includes(name)));
});

test('switch during payment leaves credit pending without syncing through the next account', async () => {
  const gate = deferred();
  const entered = deferred();
  const { iap, calls } = await harness({ purchaseStoreProduct: async () => {
    entered.resolve(); await gate.promise;
  } });
  await iap.configureIAP('account-A');
  const purchase = iap.purchaseFreezePack();
  await entered.promise;
  await iap.configureIAP('account-B');
  gate.resolve();
  const result = await purchase;
  assert.equal(result.ok, true);
  assert.equal(result.pending, true);
  assert.equal(result.credited, 0);
  assert(!calls.some(([name]) => name === 'sync'));
});

test('uncertain payment after switch or logout directs reconciliation with the purchasing account', async () => {
  for (const platform of ['ios', 'android']) {
    for (const change of ['switch', 'logout']) {
      const gate = deferred();
      const entered = deferred();
      let purchases = 0;
      const { iap, calls } = await harness({ purchaseStoreProduct: async () => {
        purchases++;
        entered.resolve();
        await gate.promise;
        throw Error('synthetic lost store response');
      } }, { platform });
      await iap.configureIAP('account-A');
      const purchase = iap.purchaseFreezePack();
      await entered.promise;
      if (change === 'switch') await iap.configureIAP('account-B');
      else iap.suspendIAP();
      gate.resolve();
      const result = await purchase;
      assert.equal(result.ok, false);
      assert.equal(result.pending, undefined);
      assert.equal(result.cancelled, undefined);
      assert.equal(result.freezes_available, undefined);
      assert.match(result.error, /could not be confirmed/);
      assert.match(result.error, /purchasing account/);
      assert.match(result.error, /Restore Purchases/);
      assert.doesNotMatch(result.error, /Start the purchase again/);
      assert.equal(purchases, 1);
      assert(!calls.some(([name]) => name === 'sync'));
    }
  }
});

test('logout during credit sync never displays the old account balance', async () => {
  const gate = deferred();
  const entered = deferred();
  const { iap, api } = await harness();
  api.post = () => { entered.resolve(); return gate.promise; };
  await iap.configureIAP('account-A');
  const purchase = iap.purchaseFreezePack();
  await entered.promise;
  iap.suspendIAP();
  gate.resolve({ data: { freezes_available: 999, credited: 5 } });
  const result = await purchase;
  assert.equal(result.pending, true);
  assert.equal(result.freezes_available, undefined);
});

test('switch during restore prevents syncing to the next account', async () => {
  const gate = deferred();
  const entered = deferred();
  const { iap, calls } = await harness({ restorePurchases: async () => {
    entered.resolve(); await gate.promise;
  } });
  await iap.configureIAP('account-A');
  const restore = iap.restorePurchases();
  await entered.promise;
  await iap.configureIAP('account-B');
  gate.resolve();
  assert.equal((await restore).ok, false);
  assert(!calls.some(([name]) => name === 'sync'));
});

test('matching product and valid balance complete one store purchase and one credit sync', async () => {
  const { iap, calls } = await harness();
  await iap.configureIAP('account-A');
  const result = await iap.purchaseFreezePack();
  assert.equal(result.ok, true);
  assert.equal(result.freezes_available, 5);
  assert.equal(result.credited, 5);
  assert.deepEqual(calls.map(([name]) => name), ['configure', 'purchaseStoreProduct', 'sync']);
});

test('localized price is read for exact SKU without purchase or credit sync', async () => {
  const { iap, calls } = await harness({ getProducts: async (options) => {
    assert.equal(options.type, 'NON_SUBSCRIPTION');
    return { products: [
      { identifier: 'other', priceString: '$9.99' },
      { identifier: 'rmc.freeze.pack5', priceString: '1,19 €' },
    ] };
  } });
  await iap.configureIAP('account-A');
  assert.equal(await iap.getFreezePackPrice('account-A'), '1,19 €');
  assert.deepEqual(calls.map(([name]) => name), ['configure']);
});

test('missing, malformed and unavailable prices never invent a fallback price', async () => {
  for (const priceString of [undefined, null, '', '   ', 0, 'x'.repeat(129)]) {
    const { iap } = await harness({ getProducts: async () => ({
      products: [{ identifier: 'rmc.freeze.pack5', priceString }],
    }) });
    await iap.configureIAP('account-A');
    assert.equal(await iap.getFreezePackPrice('account-A'), null);
  }
  const { iap } = await harness({ getProducts: async () => { throw Error('offline'); } });
  await iap.configureIAP('account-A');
  assert.equal(await iap.getFreezePackPrice('account-A'), null);
  assert.equal(await iap.getFreezePackPrice('account-B'), null);
});

test('price lookup waits for configuration and discards a signed-out result', async () => {
  const configuration = deferred();
  const lookup = deferred();
  const entered = deferred();
  const { iap } = await harness({
    configure: () => configuration.promise,
    getProducts: () => { entered.resolve(); return lookup.promise; },
  });
  const setup = iap.configureIAP('account-A');
  const price = iap.getFreezePackPrice('account-A');
  configuration.resolve();
  await setup;
  await entered.promise;
  iap.suspendIAP();
  lookup.resolve({ products: [{ identifier: 'rmc.freeze.pack5', priceString: '¥150' }] });
  assert.equal(await price, null);
});


for (const firstName of ['purchaseFreezePack', 'restorePurchases']) {
  for (const secondName of ['purchaseFreezePack', 'restorePurchases']) {
    test(`${firstName} blocks independent ${secondName} callers until the store settles`, async () => {
      const gate = deferred();
      const entered = deferred();
      let storeCalls = 0;
      const operation = async () => {
        storeCalls++;
        if (storeCalls === 1) { entered.resolve(); await gate.promise; }
      };
      const { iap } = await harness({ purchaseStoreProduct: operation, restorePurchases: operation });
      await iap.configureIAP('account-A');
      // Separate callers model a reopened screen sharing the same native module.
      const first = iap[firstName]();
      await entered.promise;
      try {
        const second = await iap[secondName]();
        assert.equal(second.ok, false);
        assert.match(second.error, /still pending/);
        assert.equal(storeCalls, 1);
      } finally {
        gate.resolve();
        await first;
      }
      assert.equal((await iap[secondName]()).ok, true);
      assert.equal(storeCalls, 2);
    });
  }
}

test('store lock survives account replacement and releases after the original result', async () => {
  const gate = deferred();
  const entered = deferred();
  let purchases = 0;
  const { iap, calls } = await harness({ purchaseStoreProduct: async () => {
    purchases++; entered.resolve(); await gate.promise;
  } });
  await iap.configureIAP('account-A');
  const first = iap.purchaseFreezePack();await entered.promise;
  iap.suspendIAP();await iap.configureIAP('account-B');
  assert.equal((await iap.purchaseFreezePack()).ok, false);
  assert.equal((await iap.restorePurchases()).ok, false);
  assert.equal(purchases, 1);
  gate.resolve();assert.equal((await first).pending, true);
  assert(!calls.some(([name]) => name === 'sync'));
  assert.equal((await iap.restorePurchases()).ok, true);
});

test('store rejection and sync uncertainty release the lock without automatic retries', async () => {
  for (const mode of ['cancelled', 'rejected', 'sync-failed']) {
    let purchases = 0;
    const { iap, api, store } = await harness({ purchaseStoreProduct: async () => {
      purchases++;
      if (mode !== 'sync-failed') throw { userCancelled: mode === 'cancelled' };
    } });
    if(mode === 'sync-failed')api.post=async()=>{throw Error('synthetic offline');};
    await iap.configureIAP('account-A');
    const first=await iap.purchaseFreezePack();
    assert.equal(purchases,1);
    if(mode==='cancelled')assert.equal(first.cancelled,true);
    else if(mode==='sync-failed')assert.equal(first.pending,true);
    else assert.equal(first.ok,false);
    store.purchaseStoreProduct=async()=>{purchases++;};
    api.post=async()=>({data:{freezes_available:5,credited:0}});
    // Recovery is an explicit restore, never an automatic second purchase.
    assert.equal((await iap.restorePurchases()).ok,true);
    assert.equal(purchases,1);
  }
});


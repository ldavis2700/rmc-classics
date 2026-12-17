const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const deps = Module.createRequire(path.resolve(__dirname, '../frontend/package.json'));
const React = deps('react');
const {act} = React;
const {createRoot} = deps('react-dom/client');
const {JSDOM} = deps('jsdom');
const source = path.resolve(__dirname, '../frontend/src/pages/Profile.jsx');
const compiled = deps('@babel/core').transformSync(fs.readFileSync(source, 'utf8'), {
  filename: source, babelrc: false, configFile: false,
  // Match the app's automatic JSX runtime; preserve real component assertions.
  plugins: [[deps.resolve('@babel/plugin-transform-react-jsx'), {runtime: 'automatic'}], deps.resolve('@babel/plugin-transform-modules-commonjs')],
}).code;
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
}
function scenario(name, run) { test(name, async () => {
  const dom = new JSDOM('<div id="root"></div>', {url:'https://example.test'});
  global.window=dom.window; global.document=dom.window.document; global.IS_REACT_ACT_ENVIRONMENT=true;
  let user={id:'account-A'}, restoreResult={ok:false};
  let purchases=0, restores=0, refreshes=0, refreshResult;
  let purchaseResult={ok:true,pending:true,credited:0};
  const messages=[];
  const mocks = {
    react: React,
    '@/context/AuthContext': {useAuth:()=>({user,refresh:async()=>{refreshes++;return refreshResult;}})},
    '@/lib/iap': {nativePlatform:()=> 'ios', getFreezePackPrice:async()=>'$0.99',
      purchaseFreezePack:async()=>{purchases++;return purchaseResult;},
      restorePurchases:async()=>{restores++;return restoreResult;},
      IAP_PRODUCTS:{FREEZE_PACK_5:{id:'rmc.freeze.pack5'}}},
    '@/lib/sound':{sfx:{click(){}}}, '@/lib/analytics':{trackEvent(){}},
    sonner:{toast:{success:message=>messages.push({type:'success',message}),error:message=>messages.push({type:'error',message})}},
  };
  const mod = new Module(source,module);
  mod.require = name => name.startsWith('react/') ? deps(name) : mocks[name] || new Proxy({}, {get:()=>()=>null});
  mod._compile(compiled,source);
  const container=document.getElementById('root'), root=createRoot(container);
  const render=()=>act(async()=>root.render(React.createElement(mod.exports.FreezePackShop)));
  const hide=()=>act(async()=>root.render(null));
  const click=id=>act(async()=>container.querySelector(`[data-testid="${id}"]`).click());
  const notice=()=>container.querySelector('[data-testid="freeze-sync-pending"]');
  try {await render();await run({render,hide,click,notice,container,messages,
    setUser:value=>{user=value;},setRestore:value=>{restoreResult=value;},
    setPurchase:value=>{purchaseResult=value;},
    setRefresh:value=>{refreshResult=value;},refreshCalls:()=>refreshes,
    calls:()=>({purchases,restores})});}
  finally {await act(async()=>root.unmount());dom.window.close();}
});}
scenario('pending credit stays visible and failed restore keeps recovery instructions',async t=>{
  await t.click('freeze-buy-btn');
  assert.match(t.notice()?.textContent||'',/Restore Purchases/);
  assert.equal(t.notice().getAttribute('role'),'status');
  await t.render();await t.click('freeze-restore-btn');
  assert.ok(t.notice());assert.deepEqual(t.calls(),{purchases:1,restores:1});
});
scenario('verified restore clears pending notice without buying again',async t=>{
  await t.click('freeze-buy-btn');assert.ok(t.notice());
  t.setRestore({ok:true,credited:0});await t.click('freeze-restore-btn');
  assert.equal(t.notice(),null);assert.deepEqual(t.calls(),{purchases:1,restores:1});
});
scenario('pending notice does not leak into a different account',async t=>{
  await t.click('freeze-buy-btn');assert.ok(t.notice());
  t.setUser({id:'account-B'});await t.render();assert.equal(t.notice(),null);
});
scenario('late restore cannot clear pending credit after switching away and back',async t=>{
  await t.click('freeze-buy-btn');
  const restore=deferred();t.setRestore(restore.promise);
  await t.click('freeze-restore-btn');
  t.setUser({id:'account-B'});await t.render();assert.equal(t.notice(),null);
  t.setUser({id:'account-A'});await t.render();assert.ok(t.notice());
  const messageCount=t.messages.length;
  await act(async()=>restore.resolve({ok:true,credited:5}));
  assert.ok(t.notice());assert.equal(t.refreshCalls(),0);
  assert.equal(t.messages.length,messageCount);
  assert.equal(t.container.querySelector('[data-testid="freeze-restore-btn"]').disabled,false);
});
scenario('late balance refresh cannot clear pending credit after switching away and back',async t=>{
  await t.click('freeze-buy-btn');
  const refresh=deferred();t.setRefresh(refresh.promise);t.setRestore({ok:true,credited:5});
  await t.click('freeze-restore-btn');assert.equal(t.refreshCalls(),1);assert.ok(t.notice());
  t.setUser({id:'account-B'});await t.render();assert.equal(t.notice(),null);
  t.setUser({id:'account-A'});await t.render();
  const messageCount=t.messages.length;
  await act(async()=>refresh.resolve());
  assert.ok(t.notice());assert.equal(t.messages.length,messageCount);
  // A fresh, current-account restore can still recover without another purchase.
  t.setRefresh(undefined);await t.click('freeze-restore-btn');
  assert.equal(t.notice(),null);assert.equal(t.refreshCalls(),2);
  assert.deepEqual(t.calls(),{purchases:1,restores:2});
});
scenario('failed balance refresh retains pending guidance and permits restore retry',async t=>{
  await t.click('freeze-buy-btn');
  const refresh=deferred();t.setRefresh(refresh.promise);t.setRestore({ok:true,credited:0});
  await t.click('freeze-restore-btn');
  await act(async()=>refresh.reject(new Error('synthetic refresh failure')));
  assert.ok(t.notice());assert.equal(t.messages.at(-1).type,'error');
  assert.match(t.messages.at(-1).message,/Restore Purchases before buying again/);
  t.setRefresh(undefined);await t.click('freeze-restore-btn');
  assert.equal(t.notice(),null);assert.deepEqual(t.calls(),{purchases:1,restores:2});
});
for (const stage of ['restore','refresh']) {
  scenario(`late ${stage} after leaving the screen cannot affect a new shop instance`,async t=>{
    await t.click('freeze-buy-btn');
    const pending=deferred();
    t.setRestore(stage==='restore'?pending.promise:{ok:true,credited:5});
    if(stage==='refresh')t.setRefresh(pending.promise);
    await t.click('freeze-restore-btn');
    await t.hide();await t.render();
    // Give the new instance its own pending state before the old request completes.
    await t.click('freeze-buy-btn');assert.ok(t.notice());
    const messageCount=t.messages.length;
    await act(async()=>pending.resolve({ok:true,credited:5}));
    assert.ok(t.notice());assert.equal(t.messages.length,messageCount);
    assert.equal(t.refreshCalls(),stage==='refresh'?1:0);
    assert.deepEqual(t.calls(),{purchases:2,restores:1});
  });
}

for (const operation of ['purchase','restore']) {
  scenario(`unresolved ${operation} explains waiting without permitting a duplicate charge`,async t=>{
    const pending=deferred();
    if(operation==='purchase')t.setPurchase(pending.promise);else t.setRestore(pending.promise);
    await t.click(operation==='purchase'?'freeze-buy-btn':'freeze-restore-btn');
    const status=()=>t.container.querySelector('[data-testid="freeze-operation-pending"]');
    assert.equal(status()?.getAttribute('role'),'status');
    assert.match(status().textContent,/Avoid another purchase/);
    assert.equal(t.notice(),null);assert.equal(t.messages.length,0);
    assert.equal(t.container.querySelector('[data-testid="freeze-buy-btn"]').disabled,true);
    assert.equal(t.container.querySelector('[data-testid="freeze-restore-btn"]').disabled,true);
    await t.click('freeze-buy-btn');await t.click('freeze-restore-btn');
    assert.deepEqual(t.calls(),{purchases:operation==='purchase'?1:0,restores:operation==='restore'?1:0});
    // An unknown outcome stays pending; only actual completion releases the lock.
    await t.render();assert.ok(status());
    await act(async()=>pending.resolve({ok:false,error:'Synthetic provider rejection'}));
    assert.equal(status(),null);
    assert.equal(t.container.querySelector('[data-testid="freeze-buy-btn"]').disabled,false);
    assert.equal(t.container.querySelector('[data-testid="freeze-restore-btn"]').disabled,false);
  });
}

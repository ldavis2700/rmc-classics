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
function scenario(name, run) { test(name, async () => {
  const dom = new JSDOM('<div id="root"></div>', {url:'https://example.test'});
  global.window=dom.window; global.document=dom.window.document; global.IS_REACT_ACT_ENVIRONMENT=true;
  let user={id:'account-A'}, restoreResult={ok:false};
  let purchases=0, restores=0;
  const mocks = {
    react: React,
    '@/context/AuthContext': {useAuth:()=>({user,refresh:async()=>{}})},
    '@/lib/iap': {nativePlatform:()=> 'ios', getFreezePackPrice:async()=>'$0.99',
      purchaseFreezePack:async()=>{purchases++;return {ok:true,pending:true,credited:0};},
      restorePurchases:async()=>{restores++;return restoreResult;},
      IAP_PRODUCTS:{FREEZE_PACK_5:{id:'rmc.freeze.pack5'}}},
    '@/lib/sound':{sfx:{click(){}}}, '@/lib/analytics':{trackEvent(){}},
    sonner:{toast:{success(){},error(){}}},
  };
  const mod = new Module(source,module);
  mod.require = name => name.startsWith('react/') ? deps(name) : mocks[name] || new Proxy({}, {get:()=>()=>null});
  mod._compile(compiled,source);
  const container=document.getElementById('root'), root=createRoot(container);
  const render=()=>act(async()=>root.render(React.createElement(mod.exports.FreezePackShop)));
  const click=id=>act(async()=>container.querySelector(`[data-testid="${id}"]`).click());
  const notice=()=>container.querySelector('[data-testid="freeze-sync-pending"]');
  try {await render();await run({render,click,notice,container,
    setUser:value=>{user=value;},setRestore:value=>{restoreResult=value;},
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

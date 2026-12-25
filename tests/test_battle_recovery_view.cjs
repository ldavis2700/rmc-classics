// Render the actual JSX using the existing CRA toolchain; no live API/network.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const Module = require('node:module');
const deps = Module.createRequire(path.resolve(__dirname, '../frontend/package.json'));
const {JSDOM} = deps('jsdom');
const React = deps('react');
const {act} = React;
const {createRoot} = deps('react-dom/client');
const source = path.resolve(__dirname, '../frontend/src/pages/BattleRecoverySession.jsx');
const compiled = deps('@babel/core').transformSync(fs.readFileSync(source,'utf8'), {
  filename:source, babelrc:false, configFile:false,
  plugins:[deps.resolve('@babel/plugin-transform-react-jsx'),deps.resolve('@babel/plugin-transform-modules-commonjs')]
}).code;
const mod = new Module(source, module);
mod.filename = source; mod.paths = Module._nodeModulePaths(path.dirname(source)); mod._compile(compiled, source);
const View = mod.exports.default;
const deferred = () => { let resolve,reject; const promise = new Promise((a,b)=>{resolve=a;reject=b;}); return {promise,resolve,reject}; };
const board = (revision=0,ended=false) => ({status:'available',room_id:'ABC123',role:'host',state:{
  board:Array.from({length:6},()=>Array(7).fill(0)),revision,status:ended?'ended':'playing',turn:ended?null:'host',winner:ended?'host':null}});
function scenario(name,fn) { test(name,async()=>{
  const dom = new JSDOM('<div id="root"></div>',{url:'https://example.test',pretendToBeVisual:true});
  global.window=dom.window; global.document=dom.window.document; global.IS_REACT_ACT_ENVIRONMENT=true;
  const container=document.getElementById('root'), root=createRoot(container), navigations=[];
  const calls=[];
  const client={read:async()=>board(), waiting:async()=>({status:'waiting',room_id:'ABC123'}),
    move:async(...args)=>{calls.push(args);return {status:'persisted'};},
    rematch:async()=>({status:'waiting'}), complete:async()=>({status:'resolved'}), cancel:async()=>({status:'cancelled'})};
  let props={client,roomId:'ABC123',sessionKey:'login-1',onRoomChange:code=>navigations.push(code)};
  const render=async extra=>{props={...props,...extra}; await act(async()=>root.render(React.createElement(View,props)));};
  const button=text=>[...container.querySelectorAll('button')].find(b=>b.textContent===text);
  const click=async text=>act(async()=>button(text).click());
  const settle=async (d,value)=>act(async()=>d.resolve(value));
  try {await fn({container,client,calls,navigations,render,button,click,settle});}
  finally {await act(async()=>root.unmount());dom.window.close();}
}); }
scenario('host waiting state requires an admitted read after claimed',async t=>{
  await t.render({waiting:true});assert.match(t.container.textContent,/Waiting for your opponent/);
  t.client.waiting=async()=>({status:'claimed',room_id:'ABC123'});
  await t.click('Refresh battle');assert.match(t.container.textContent,/Your turn/);
  assert.equal(t.container.querySelectorAll('[aria-label^="Row "]').length,42);
});
scenario('host can cancel the invitation without starting a game',async t=>{
  await t.render({waiting:true});await t.click('Cancel invitation');assert.match(t.container.textContent,/Battle cancelled/);
  assert.equal(t.calls.length,0);
});
scenario('rematch waiting does not navigate or imply opponent consent',async t=>{
  t.client.read=async()=>board(7,true);await t.render();await t.click('Request rematch');
  assert.match(t.container.textContent,/opponent to agree/);assert.deepEqual(t.navigations,[]);
  t.client.rematch=async()=>({status:'admitted',room_id:'DEF456'});
  await t.click('Check rematch');assert.deepEqual(t.navigations,['DEF456']);
});
scenario('duplicate taps send one move with the displayed revision',async t=>{
  const d=deferred();t.client.read=async()=>board(4);t.client.move=(...args)=>{t.calls.push(args);return d.promise;};
  await t.render();await t.click('Drop in column 3');await t.click('Drop in column 3');
  assert.deepEqual(t.calls,[['ABC123',4,2]]);assert.equal(t.button('Refresh battle').disabled,true);
  t.client.read=async()=>board(5);await t.settle(d,{status:'persisted'});assert.match(t.container.textContent,/Moves: 5/);
});
scenario('poll response started before a move cannot roll back its board',async t=>{
  await t.render();const stale=deferred();t.client.read=()=>stale.promise;await t.click('Refresh battle');
  t.client.read=async()=>board(2);await t.click('Drop in column 1');assert.match(t.container.textContent,/Moves: 2/);
  await t.settle(stale,board(0));assert.match(t.container.textContent,/Moves: 2/);
});
scenario('unknown move acknowledgment disables stale input and never auto-retries',async t=>{
  t.client.move=async(...args)=>{t.calls.push(args);throw Error('unknown');};await t.render();await t.click('Drop in column 1');
  assert.equal(t.calls.length,1);assert.equal(t.button('Drop in column 1').disabled,true);
  t.client.read=async()=>board(1);await t.click('Refresh battle');assert.match(t.container.textContent,/Moves: 1/);
  assert.equal(t.calls.length,1);
});
for(const key of ['roomId','sessionKey']) scenario(`late rematch cannot navigate after ${key} changes`,async t=>{
  t.client.read=async()=>board(7,true);const d=deferred();t.client.rematch=()=>d.promise;
  await t.render();await t.click('Request rematch');await t.render({[key]:key==='roomId'?'DEF456':'login-2'});
  await t.settle(d,{status:'admitted',room_id:'FED321'});assert.deepEqual(t.navigations,[]);
});
scenario('result saving requires a confirmed completion response',async t=>{
  t.client.read=async()=>board(7,true);const d=deferred();t.client.complete=()=>d.promise;
  await t.render();await t.click('Save result');assert.equal(t.button('Save result').disabled,true);
  await t.settle(d,{status:'resolved'});assert.equal(t.button('Result saved').disabled,true);
});
scenario('opponent turn disables every drop button',async t=>{
  t.client.read=async()=>({...board(),role:'guest'});await t.render();
  for(let i=1;i<=7;i++) assert.equal(t.button('Drop in column '+i).disabled,true);
});
scenario('failed claimed-room read remains retryable without granting gameplay',async t=>{
  t.client.waiting=async()=>({status:'claimed'});t.client.read=async()=>{throw Error('admission incomplete');};
  await t.render({waiting:true});assert.match(t.container.textContent,/Could not refresh/);
  assert.equal(t.button('Drop in column 1'),undefined);
  t.client.read=async()=>board();await t.click('Refresh battle');assert.match(t.container.textContent,/Your turn/);
});
scenario('rendered view uses the real durable adapter across move and result recovery',async t=>{
  const {battleRecoveryClient}=await import('../frontend/src/lib/battleRecovery.mjs');
  const requests=[];let revision=0;
  const api={get:async url=>{requests.push(['GET',url]);return {data:board(revision,revision===7)};},
    post:async(url,body)=>{requests.push(['POST',url,body]);
      if(url.endsWith('/moves')){revision=7;return {data:{status:'persisted'}};}
      if(url.endsWith('/complete'))return {data:{status:'resolved'}};
      return {data:{status:'waiting'}};
    }};
  const client=battleRecoveryClient(api,()=> 'session-fixture');
  await t.render({client});await t.click('Drop in column 1');
  assert.match(t.container.textContent,/Game over/);
  await t.click('Request rematch');assert.deepEqual(t.navigations,[]);
  await t.click('Save result');assert.equal(t.button('Result saved').disabled,true);
  assert.deepEqual(requests,[['GET','/battle/recovery/ABC123'],
    ['POST','/battle/recovery/ABC123/moves',{revision:0,col:0}],
    ['GET','/battle/recovery/ABC123'],['POST','/battle/recovery/ABC123/rematch',{}],
    ['POST','/battle/recovery/ABC123/complete',{}]]);
});

scenario('rematch capacity stays visible after refresh while earned result saving remains available',async t=>{
 t.client.read=async()=>board(7,true);
 let attempts=0;t.client.rematch=async()=>{attempts++;throw {response:{status:409,data:{detail:{code:'battle_capacity_exhausted'}}}};};
 await t.render();await t.click('Request rematch');
 assert.match(t.container.textContent,/game-history limit/);assert.doesNotMatch(t.container.textContent,/retry the same action/);
 assert.equal(t.button('Request rematch').disabled,true);
 await t.click('Refresh battle');assert.match(t.container.textContent,/game-history limit/);
 await t.click('Request rematch');assert.equal(attempts,1);assert.deepEqual(t.navigations,[]);
 await t.click('Save result');assert.equal(t.button('Result saved').disabled,true);
 assert.equal(t.button('Request rematch').disabled,true);
});
scenario('late capacity failure does not disable a new session',async t=>{
 t.client.read=async()=>board(7,true);const d=deferred();t.client.rematch=()=>d.promise;
 await t.render();await t.click('Request rematch');await t.render({sessionKey:'login-2'});
 await act(async()=>d.reject({response:{status:409,data:{detail:{code:'battle_capacity_exhausted'}}}}));
 assert.equal(t.button('Request rematch').disabled,false);assert.doesNotMatch(t.container.textContent,/game-history limit/);
});


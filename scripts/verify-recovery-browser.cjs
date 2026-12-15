/* Test-only React entry/session/client acceptance; no production route activation. */
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const root = path.resolve(__dirname, '..');
if (process.argv.includes('--build')) {
  const esbuild = require(process.env.RMC_ESBUILD_MODULE || 'esbuild');
  const out = process.env.RMC_RECOVERY_FIXTURE_DIR;
  assert(out && path.isAbsolute(out));
  esbuild.buildSync({stdin: {contents: `
    import React from 'react';
    import {createRoot} from 'react-dom/client';
    import Entry from './src/pages/BattleRecoveryEntry.jsx';
    import {battleRecoveryClient} from './src/lib/battleRecovery.mjs';
    import {clearDeletedBattleRequest} from './src/lib/battleCreateRequest.mjs';
    const root=createRoot(document.getElementById('root'));
    let generation=0,client;
    window.clearDeletedRecovery=async(accountId,acknowledgment)=>{
      client?.dispose();generation++;root.unmount();
      await clearDeletedBattleRequest(localStorage,navigator.locks,accountId,acknowledgment);
    };
    window.mountRecovery=account=>{
      client?.dispose(); const session=++generation;
      const request=async(method,url,body)=>{
        const response=await fetch('/api'+url,{method,headers:{'Content-Type':'application/json',
          Authorization:'Bearer '+account.token},body:body===undefined?undefined:JSON.stringify(body)});
        if(!response.ok)throw Error('Unconfirmed request');
        return {data:await response.json()};
      };
      client=battleRecoveryClient({get:url=>request('GET',url),post:(url,body)=>request('POST',url,body)},()=>generation);
      root.render(<Entry client={client} accountId={account.user.id} sessionKey={session}
        storage={localStorage} locks={navigator.locks} newId={()=>crypto.randomUUID()}/>);
    };
  `, resolveDir:path.join(root,'frontend'), loader:'jsx'}, bundle:true, platform:'browser',
    outfile:path.join(out,'fixture.js'), define:{'process.env.NODE_ENV':'"production"'}});
  fs.writeFileSync(path.join(out,'index.html'), '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Isolated recovery acceptance</title></head><body><div id="root"></div><script src="/fixture.js"></script></body></html>');
} else {
  main().catch(error=>{console.error(error);process.exitCode=1;});
}
async function main() {
  const {chromium}=require(process.env.RMC_PLAYWRIGHT_MODULE || (process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES
    ? path.join(process.env.CODEX_PRIMARY_RUNTIME_NODE_MODULES,'playwright') : 'playwright'));
  const base=process.env.RMC_BROWSER_TEST_URL;
  assert(base && new URL(base).hostname==='127.0.0.1' && new URL(base).protocol==='http:');
  const browser=await chromium.launch({headless:true, ...(process.env.RMC_CHROMIUM_EXECUTABLE
    ? {executablePath:process.env.RMC_CHROMIUM_EXECUTABLE} : {}),args:['--no-sandbox']});
  const password='Disposable-Recovery-Test-2026!';
  const api=async(endpoint,account,body,method=body===undefined?'GET':'POST')=>{
    const response=await fetch(base+'/api'+endpoint,{method,headers:{'Content-Type':'application/json',
      ...(account?{Authorization:'Bearer '+account.token}:{})},body:body===undefined?undefined:JSON.stringify(body)});
    assert(response.ok, endpoint+': '+response.status);return response.json();
  };
  const register=role=>api('/auth/register',null,{name:'Recovery '+role,
    email:role+'-'+crypto.randomUUID()+'@example.com',password,accepted_terms:true});
  const contexts=[];
  const errors=[];
  async function pageFor(account,context) {
    if(!context){context=await browser.newContext();contexts.push(context);
      await context.route('**/*', route=>new URL(route.request().url()).origin===base?route.continue():route.abort());}
    const page=await context.newPage();page.on('pageerror',error=>errors.push(error.message));
    await page.goto(base);await page.evaluate(a=>window.mountRecovery(a),account);
    await page.getByRole('button',{name:'Create or recover battle',exact:true}).waitFor();return page;
  }
  const click=(p,name)=>p.getByRole('button',{name,exact:true}).click();
  const text=(p,value)=>p.getByText(value,{exact:true}).waitFor();
  const key=a=>'rmc.battle-create.v1.'+encodeURIComponent(a.user.id);
  const saved=(p,a)=>p.evaluate(k=>localStorage.getItem(k),key(a));
  const room=async p=>(await p.getByRole('heading',{name:/^Battle [A-F0-9]{6}$/}).innerText()).slice(7);
  try {
    const host=await register('host'),guest=await register('guest');
    const h=await pageFor(host);
    // A committed create whose response is lost must survive reload without a new UUID.
    let dropped=0;
    await h.route('**/api/battle/recovery/create',async route=>{
      const response=await route.fetch();assert.equal(response.status(),200);dropped++;
      await route.abort('failed');
    },{times:1});
    await click(h,'Create or recover battle');await h.getByRole('alert').waitFor();
    assert.equal(dropped,1);const first=await saved(h,host);assert(first);
    await h.reload();await h.evaluate(a=>window.mountRecovery(a),host);
    await click(h,'Create or recover battle');await text(h,'Waiting for your opponent…');
    const firstRoom=await room(h);assert.equal(await saved(h,host),first);
    const second=await pageFor(host,h.context());await click(second,'Create or recover battle');
    await text(second,'Waiting for your opponent…');assert.equal(await room(second),firstRoom);
    assert.equal(await saved(second,host),first);
    await click(h,'Cancel invitation');await text(h,'Battle cancelled');
    await click(h,'Return to new battle');
    // A browser click does not await the async server proof/storage lock. The
    // entry screen returns only after retirement has verified local removal.
    await h.getByRole('button',{name:'Create or recover battle',exact:true}).waitFor();
    assert.equal(await saved(h,host),null);
    // Two tabs allocate simultaneously using real navigator.locks and localStorage.
    await second.reload();await second.evaluate(a=>window.mountRecovery(a),host);
    await Promise.all([click(h,'Create or recover battle'),click(second,'Create or recover battle')]);
    await text(h,'Waiting for your opponent…');await text(second,'Waiting for your opponent…');
    const code=await room(h);assert.equal(await room(second),code);
    const next=await saved(h,host);assert(next && next!==first);assert.equal(await saved(second,host),next);
    await second.close();
    const g=await pageFor(guest);await g.getByRole('textbox',{name:'Battle code'}).fill(code.toLowerCase());
    await click(g,'Join battle');await text(g,'Opponent’s turn');
    await click(h,'Refresh battle');await text(h,'Your turn');
    // Normal legal UI actions build and finish a game through the actual staged API.
    for(let index=0;index<7;index++){
      const active=index%2===0?h:g;await click(active,'Refresh battle');await text(active,'Your turn');
      await click(active,'Drop in column '+(index%2===0?1:2));
      await text(active,'Moves: '+(index+1));
    }
    await click(g,'Refresh battle');await text(h,'Game over');await text(g,'Game over');
    await click(h,'Save result');await text(h,'Result saved');
    const before=(await api('/auth/me',host)).user;
    for(const field of ['xp','total_plays','total_wins'])assert(Number.isFinite(before[field]),field+' exists');
    await api('/battle/recovery/'+code+'/complete',host,{});
    const after=(await api('/auth/me',host)).user;
    for(const field of ['xp','total_plays','total_wins'])assert.equal(after[field],before[field],field+' replay');
    await click(h,'Request rematch');await text(h,'Waiting for your opponent to agree to a rematch.');
    await click(g,'Request rematch');await text(g,'Opponent’s turn');
    await click(h,'Check rematch');await text(h,'Your turn');
    assert.notEqual(await room(h),code);assert.equal(await room(g),await room(h));
    await text(h,'Moves: 0');await text(g,'Moves: 0');
    // Completed account deletion invalidates the rendered session; no stale move is accepted.
    const deletion=await api('/auth/account',host,{password},'DELETE');
    await click(h,'Refresh battle');await h.getByRole('alert').waitFor();
    assert.equal(await h.getByRole('button',{name:'Drop in column 1',exact:true}).isEnabled(),false);
    await h.evaluate(({id,ack})=>window.clearDeletedRecovery(id,ack),{id:host.user.id,ack:deletion});
    assert.equal(await saved(h,host),null);
    assert.deepEqual(errors,[]);
    console.log('PASS: real browser/HTTP recovery: lost create, reload, two-tab lock, cancellation/retirement, legal game, reward replay, bilateral rematch and deletion fence');
  } finally {for(const context of contexts)await context.close();await browser.close();}
}

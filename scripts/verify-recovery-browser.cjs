/* Test-only React entry/session/client acceptance; no production route activation. */
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const root = path.resolve(__dirname, '..');
if (process.argv.includes('--build')) {
  const esbuild = require(process.env.RMC_ESBUILD_MODULE || 'esbuild');
  const out = process.env.RMC_RECOVERY_FIXTURE_DIR;
  assert(out && path.isAbsolute(out));
  // Test-only provider boundaries. Requests still reach the disposable FastAPI
  // server; native purchase/Game Center SDKs are not invoked by this web test.
  fs.writeFileSync(path.join(out,'api.mjs'), `
    async function request(method,url,body){
      const token=localStorage.getItem('rmc_token');
      const response=await fetch('/api'+url,{method,headers:{'Content-Type':'application/json',
        ...(token?{Authorization:'Bearer '+token}:{})},body:body===undefined?undefined:JSON.stringify(body)});
      const data=await response.json();
      if(!response.ok){const error=new Error('Unconfirmed request');error.response={status:response.status,data};throw error;}
      return {data};
    }
    export default {get:url=>request('GET',url),post:(url,body)=>request('POST',url,body),
      delete:(url,options)=>request('DELETE',url,options?.data)};
    export const formatApiErrorDetail=()=> 'Request could not be confirmed';
  `);
  fs.writeFileSync(path.join(out,'native.mjs'), `
    export const configureIAP=async()=>false;
    export const suspendIAP=()=>{};
    export const signInGameCenter=()=>{};
    export const submitLeaderboardScore=()=>{};
  `);
  esbuild.buildSync({stdin: {contents: `
    import React,{useEffect,useMemo} from 'react';
    import {createRoot} from 'react-dom/client';
    import Entry from './src/pages/BattleRecoveryEntry.jsx';
    import {AuthProvider,useAuth} from './src/context/AuthContext.jsx';
    import {battleRecoveryClient} from './src/lib/battleRecovery.mjs';
    import api from '@/lib/api';
    const root=createRoot(document.getElementById('root'));
    let generation=0;
    function Session({user,token}){
      const client=useMemo(()=>battleRecoveryClient(api,()=>localStorage.getItem('rmc_token')===token?token:null),[token]);
      useEffect(()=>()=>client.dispose(),[client]);
      return <Entry client={client} accountId={user.id} sessionKey={token}
        storage={localStorage} locks={navigator.locks} newId={()=>crypto.randomUUID()}/>;
    }
    function Recovery(){
      const auth=useAuth();
      useEffect(()=>{
        window.deleteRecovery=password=>auth.deleteAccount(password);
        window.loginRecovery=(email,password,acceptedTerms)=>auth.login(email,password,acceptedTerms);
        return ()=>{delete window.deleteRecovery;delete window.loginRecovery;};
      },[auth]);
      if(auth.loading)return <p>Loading account</p>;
      if(!auth.user)return <p>Signed out</p>;
      const token=localStorage.getItem('rmc_token');
      return <Session key={token} user={auth.user} token={token}/>;
    }
    window.mountRecovery=account=>{
      localStorage.setItem('rmc_token',account.token);
      root.render(<AuthProvider key={++generation}><Recovery/></AuthProvider>);
    };
  `, resolveDir:path.join(root,'frontend'), loader:'jsx'}, bundle:true, platform:'browser',jsx:'automatic',
    alias:{'@/lib/api':path.join(out,'api.mjs'),'@/lib/iap':path.join(out,'native.mjs'),
      '@/lib/gameCenter':path.join(out,'native.mjs')},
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
    // Keep the second authenticated tab open for deletion invalidation acceptance.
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
    // Delete through the actual AuthProvider while another tab owns the local lock.
    // Deliberately fail the first tab's storage removal, then retry after a new login.
    await second.evaluate(k=>new Promise(ready=>{
      navigator.locks.request(k,()=>new Promise(release=>{window.releaseCleanupLock=release;ready();}));
    }),key(host));
    await h.evaluate(k=>{
      const remove=Storage.prototype.removeItem;
      window.blockCleanup=true;
      Storage.prototype.removeItem=function(name){
        if(name===k&&window.blockCleanup)throw new Error('Synthetic storage failure');
        return remove.call(this,name);
      };
    },key(host));
    let deleteRequests=0;
    h.on('request',request=>{if(request.method()==='DELETE'&&new URL(request.url()).pathname==='/api/auth/account')deleteRequests++;});
    const deletion=await h.evaluate(p=>window.deleteRecovery(p),password);
    assert.equal(deletion.ok,true);await text(h,'Signed out');await text(second,'Signed out');
    assert.equal(await h.evaluate(()=>localStorage.getItem('rmc_token')),null);
    assert.equal(await saved(h,host),next);
    await second.evaluate(()=>window.releaseCleanupLock());
    await h.getByRole('button',{name:'Retry local cleanup',exact:true}).waitFor();
    // Explicit synthetic consent: the server requires acceptance on every login.
    const login=await h.evaluate(({email,password,acceptedTerms})=>window.loginRecovery(email,password,acceptedTerms),
      {email:guest.user.email,password,acceptedTerms:true});
    assert.equal(login.ok,true,login.error||'Replacement account login was not confirmed');
    await h.getByRole('button',{name:'Create or recover battle',exact:true}).waitFor();
    await h.evaluate(k=>{localStorage.setItem(k,'abcdef00-0000-4000-8000-000000000001');window.blockCleanup=false;},key(guest));
    await click(h,'Retry local cleanup');
    // The retry button changes its name while the storage lock is pending.
    // Only removal of the whole notice confirms the cleanup queue is empty.
    await h.getByRole('status').filter({hasText:'Your account was deleted'}).waitFor({state:'detached'});
    assert.equal(await saved(h,host),null);
    assert.equal(await saved(h,guest),'abcdef00-0000-4000-8000-000000000001');
    assert.equal(deleteRequests,1);
    assert.equal(await h.evaluate(async()=>{
      const response=await fetch('/api/auth/me',{headers:{Authorization:'Bearer '+localStorage.getItem('rmc_token')}});
      return (await response.json()).user.id;
    }),guest.user.id);
    const deletedSession=await fetch(base+'/api/auth/me',{headers:{Authorization:'Bearer '+host.token}});
    assert.equal(deletedSession.status,401);
    assert.deepEqual(errors,[]);
    console.log('PASS: real browser/HTTP recovery: lost create, reload, two-tab lock, cancellation/retirement, legal game, reward replay, bilateral rematch, AuthProvider two-tab deletion and local-only cleanup retry after new login');
  } finally {for(const context of contexts)await context.close();await browser.close();}
}

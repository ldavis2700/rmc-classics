const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const deps=Module.createRequire(path.resolve(__dirname,'../frontend/package.json'));
const dom=new (deps('jsdom').JSDOM)('<body></body>',{url:'https://example.test'});
global.window=dom.window;global.document=dom.window.document;global.IS_REACT_ACT_ENVIRONMENT=true;
// Node 20 has no global navigator. Install the browser boundary before ReactDOM
// is imported; relying on Node 24's built-in navigator hides CI setup failures.
Object.defineProperty(global,'navigator',{configurable:true,value:dom.window.navigator});
const React=deps('react'),{act}=React,{createRoot}=deps('react-dom/client');
function compile(relative,imports){
 const file=path.resolve(__dirname,'../frontend/src/'+relative);
 const code=deps('@babel/core').transformSync(fs.readFileSync(file,'utf8'),{filename:file,babelrc:false,configFile:false,
  plugins:[[deps.resolve('@babel/plugin-transform-react-jsx'),{runtime:'automatic'}],deps.resolve('@babel/plugin-transform-modules-commonjs')]}).code;
 const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(path.dirname(file));
 const original=m.require.bind(m);m.require=id=>imports[id]||original(id);m._compile(code,file);return m.exports;
}
const key=id=>'rmc.battle-create.v1.'+encodeURIComponent(id),id='abcdef00-0000-4000-8000-000000000001';
function deferred(){let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j;});return {promise,resolve,reject};}
function scenario(name,fn){test(name,async()=>{
 const journal=await import('../frontend/src/lib/battleCreateRequest.mjs');
 const data=new Map([['rmc_token','old-token'],[key('old'),id],[key('other'),id]]),events=[],deletions=[];
 const storage={getItem:k=>data.get(k)??null,setItem:(k,v)=>data.set(k,v),removeItem:k=>{events.push('remove:'+k);data.delete(k);}};
 global.localStorage=storage;let chain=Promise.resolve();
 const locks={request:(k,opts,callback)=>{events.push('lock:'+k);const p=chain.then(callback);chain=p.catch(()=>{});return p;}};
 Object.defineProperty(global,'navigator',{configurable:true,value:dom.window.navigator});
 Object.defineProperty(global.navigator,'locks',{configurable:true,writable:true,value:locks});
 const api={get:async()=>({data:{user:{id:storage.getItem('rmc_token')==='new-token'?'new':'old'}}}),
  post:async()=>({data:{token:'new-token',user:{id:'new'}}}),delete:()=>{events.push('DELETE');const d=deferred();deletions.push(d);return d.promise;}};
 const hook=compile('hooks/useDeletedBattleCleanup.jsx',{'../lib/battleCreateRequest.mjs':journal});
 const auth=compile('context/AuthContext.jsx',{'@/lib/api':{__esModule:true,default:api,formatApiErrorDetail:()=> 'Request failed'},
  '@/lib/gameCenter':{signInGameCenter(){},submitLeaderboardScore(){}},'@/lib/iap':{configureIAP:async()=>{},suspendIAP:()=>events.push('suspend')},
  '../hooks/useDeletedBattleCleanup':hook});
 let current;function Probe(){current=auth.useAuth();return React.createElement('p',null,current.user?.id||'Signed out');}
 const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
 const render=()=>root.render(React.createElement(auth.AuthProvider,null,React.createElement(Probe)));
 const flush=()=>act(async()=>{});
 try{await act(async()=>render());await fn({data,events,storage,locks,api,deletions,container,journal,flush,get auth(){return current;}});}
 finally{await act(async()=>root.unmount());container.remove();}
});}
scenario('confirmed deletion invalidates session before clearing only its captured account key',async t=>{
 let result,pending;await act(async()=>{pending=t.auth.deleteAccount('fixture');});
 t.deletions[0].resolve({data:{deleted:true}});await act(async()=>{result=await pending;});
 assert.equal(result.ok,true);assert.equal(t.auth.user,null);assert.equal(t.data.has('rmc_token'),false);
 assert.equal(t.data.has(key('old')),false);assert.equal(t.data.has(key('other')),true);
 assert(t.events.indexOf('remove:rmc_token')<t.events.indexOf('lock:'+key('old')));
 assert.equal(t.events.filter(e=>e==='DELETE').length,1);assert.equal(t.container.querySelector('aside'),null);
});
scenario('failed cleanup remains visible after logout and retries locally without affecting a new account',async t=>{
 const remove=t.storage.removeItem;let blocked=true;
 t.storage.removeItem=k=>{if(k===key('old')&&blocked)throw Error('blocked');remove(k);};
 let pending;await act(async()=>{pending=t.auth.deleteAccount('fixture');});t.deletions[0].resolve({data:{deleted:true}});
 await act(async()=>assert.equal((await pending).ok,true));
 assert.equal(t.auth.user,null);assert.match(t.container.textContent,/account was deleted, but/);assert(t.data.has(key('old')));
 await act(async()=>assert.equal((await t.auth.login('new@example.invalid','fixture')).ok,true));
 blocked=false;await act(async()=>t.container.querySelector('aside button').click());
 assert.equal(t.auth.user.id,'new');assert.equal(t.data.get('rmc_token'),'new-token');assert.equal(t.data.has(key('old')),false);
 assert(t.data.has(key('other')));assert.equal(t.deletions.length,1);assert.equal(t.container.querySelector('aside'),null);
});
scenario('retry notice remains until the storage lock completes after another account signs in',async t=>{
 const remove=t.storage.removeItem;let blocked=true;
 t.storage.removeItem=k=>{if(k===key('old')&&blocked)throw Error('blocked');remove(k);};
 let pending;await act(async()=>{pending=t.auth.deleteAccount('fixture');});
 t.deletions[0].resolve({data:{deleted:true}});await act(async()=>pending);
 await act(async()=>assert.equal((await t.auth.login('new@example.invalid','fixture')).ok,true));
 const held=deferred(),original=t.locks.request;blocked=false;
 t.locks.request=(k,opts,fn)=>original(k,opts,async()=>{await held.promise;return fn();});
 await act(async()=>t.container.querySelector('aside button').click());
 const notice=t.container.querySelector('aside');assert(notice);
 assert.equal(notice.getAttribute('role'),'status');
 assert.equal(notice.querySelector('button').textContent,'Clearing saved data…');
 assert.equal(notice.querySelector('button').disabled,true);
 assert.equal(t.data.get(key('old')),id);assert.equal(t.deletions.length,1);
 await act(async()=>held.resolve());
 assert.equal(t.container.querySelector('aside'),null);assert.equal(t.data.has(key('old')),false);
 assert.equal(t.data.get(key('other')),id);assert.equal(t.auth.user.id,'new');
 assert.equal(t.data.get('rmc_token'),'new-token');assert.equal(t.deletions.length,1);
});
scenario('queued allocation behind deletion cleanup cannot recreate the deleted identity',async t=>{
 let unlock;const original=t.locks.request;
 t.locks.request=(k,opts,fn)=>original(k,opts,async()=>{await new Promise(r=>{unlock=r;});return fn();});
 let pending;await act(async()=>{pending=t.auth.deleteAccount('fixture');});t.deletions[0].resolve({data:{deleted:true}});
 await act(async()=>pending);assert.equal(t.auth.user,null);assert(t.container.querySelector('aside button').disabled);
 // An old component may still try to allocate before React's unmount effect.
 await assert.rejects(t.journal.persistedBattleRequest(t.storage,t.locks,'old',()=>id,()=>{
   if(t.storage.getItem('rmc_token')!=='old-token')throw Error('changed');
 }),/changed/);
 await act(async()=>unlock());assert.equal(t.data.has(key('old')),false);assert.equal(t.deletions.length,1);
});
for(const [label,response] of [['unconfirmed',{data:'<html>'}],['rejected',null]]) scenario(label+' deletion keeps identity and never schedules local cleanup',async t=>{
 let pending;await act(async()=>{pending=t.auth.deleteAccount('fixture');});
 if(response)t.deletions[0].resolve(response);else t.deletions[0].reject({response:{status:403,data:{detail:'Denied'}}});
 await act(async()=>assert.equal((await pending).ok,false));
 assert.equal(t.data.get(key('old')),id);assert.equal(t.data.get('rmc_token'),'old-token');assert.equal(t.container.querySelector('aside'),null);
 assert.equal(t.events.some(e=>e.startsWith('lock:')),false);assert.equal(t.deletions.length,1);
});
scenario('token changed before its storage event cannot attribute deletion to a stale profile',async t=>{
 t.storage.setItem('rmc_token','new-token');let result;
 await act(async()=>{result=await t.auth.deleteAccount('fixture');});
 assert.equal(result.ok,false);assert.equal(t.deletions.length,0);assert.equal(t.data.get(key('old')),id);
});
scenario('late deletion acknowledgment cannot clear another signed-in account',async t=>{
 let pending;await act(async()=>{pending=t.auth.deleteAccount('fixture');});
 await act(async()=>t.auth.login('new@example.invalid','fixture'));t.deletions[0].resolve({data:{deleted:true}});
 await act(async()=>assert.equal((await pending).ok,false));assert.equal(t.auth.user.id,'new');assert.equal(t.data.get('rmc_token'),'new-token');
 assert.equal(t.data.get(key('old')),id);assert.equal(t.events.some(e=>e.startsWith('lock:')),false);
});
scenario('legacy client without Web Locks and without a pending battle does not show a spurious failure',async t=>{
 t.data.delete(key('old'));global.navigator.locks=undefined;
 let pending;await act(async()=>{pending=t.auth.deleteAccount('fixture');});t.deletions[0].resolve({data:{deleted:true}});
 await act(async()=>assert.equal((await pending).ok,true));assert.equal(t.container.querySelector('aside'),null);assert.equal(t.auth.user,null);
});

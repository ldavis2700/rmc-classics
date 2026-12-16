const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const deps=Module.createRequire(path.resolve(__dirname,'../frontend/package.json'));
const dom=new (deps('jsdom').JSDOM)('<body></body>',{url:'https://example.test',pretendToBeVisual:true});
global.window=dom.window;global.document=dom.window.document;global.navigator=dom.window.navigator;global.IS_REACT_ACT_ENVIRONMENT=true;
const React=deps('react'),{act}=React,{createRoot}=deps('react-dom/client');
function compile(name,imports={}){
 const file=path.resolve(__dirname,'../frontend/src/pages/'+name+'.jsx');
 const code=deps('@babel/core').transformSync(fs.readFileSync(file,'utf8'),{filename:file,babelrc:false,configFile:false,plugins:[deps.resolve('@babel/plugin-transform-react-jsx'),deps.resolve('@babel/plugin-transform-modules-commonjs')]}).code;
 const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(path.dirname(file));
 const original=m.require.bind(m);m.require=id=>imports[id]||original(id);m._compile(code,file);return m.exports;
}
const id='abcdef00-0000-4000-8000-000000000001';
function scenario(name,fn){test(name,async()=>{
 const journal=await import('../frontend/src/lib/battleCreateRequest.mjs');
 const Entry=compile('BattleRecoveryEntry',{'./BattleRecoverySession':compile('BattleRecoverySession'),'../lib/battleCreateRequest.mjs':journal}).default;
 const container=document.createElement('div');document.body.append(container);const root=createRoot(container),data=new Map(),calls=[];
 let chain=Promise.resolve();
 const client={assertCurrent:()=>{},create:async request=>{calls.push(request);return {status:'waiting',room_id:'ABC123'};},join:async code=>{calls.push(code);return {status:'admitted',room_id:code};},
 waiting:async()=>({status:'waiting',room_id:'ABC123'}),read:async()=>({status:'available',role:'host',state:{board:Array.from({length:6},()=>Array(7).fill(0)),revision:0,status:'playing',turn:'host',winner:null}})};
 let props={client,accountId:'owner',sessionKey:'login-1',newId:()=>id,
 storage:{getItem:key=>data.get(key)??null,setItem:(key,value)=>data.set(key,value)},
 locks:{request:(key,options,fn)=>{const next=chain.then(fn);chain=next.catch(()=>{});return next;}}};
 const render=async extra=>{props={...props,...extra};await act(async()=>root.render(React.createElement(Entry,props)));};
 const button=text=>[...container.querySelectorAll('button')].find(b=>b.textContent===text);
 const click=async text=>act(async()=>button(text).click());
 try{await fn({client,calls,data,props,container,render,click,button});}finally{await act(async()=>root.unmount());container.remove();}
});}
scenario('create persists identity before API dispatch and opens host waiting view',async t=>{
 t.client.create=async request=>{assert.equal([...t.data.values()][0],request);t.calls.push(request);return {status:'waiting',room_id:'ABC123'};};
 await t.render();await t.click('Create or recover battle');assert.deepEqual(t.calls,[id]);assert.match(t.container.textContent,/Waiting for your opponent/);
});
scenario('lost response and remount recover the same create identity',async t=>{
 t.client.create=async request=>{t.calls.push(request);throw Error('lost');};await t.render();await t.click('Create or recover battle');
 await t.render({sessionKey:'login-2',newId:()=>{throw Error('must not reallocate');}});
 t.client.create=async request=>{t.calls.push(request);return {status:'claimed',room_id:'ABC123'};};
 t.client.waiting=async()=>({status:'claimed',room_id:'ABC123'});await t.click('Create or recover battle');
 assert.deepEqual(t.calls,[id,id]);assert.match(t.container.textContent,/Your turn/);
});
scenario('storage failure never sends create or falls back to memory',async t=>{
 await t.render({storage:{getItem:()=>null,setItem:()=>{throw Error('quota');}}});await t.click('Create or recover battle');
 assert.equal(t.calls.length,0);assert.match(t.container.textContent,/could not be confirmed/);
});
scenario('session change before storage completes prevents dispatch',async t=>{
 let finish;t.props.locks.request=()=>new Promise(r=>{finish=r;});await t.render();await t.click('Create or recover battle');
 await t.render({sessionKey:'login-2'});await act(async()=>finish(id));assert.equal(t.calls.length,0);
});
scenario('late create response cannot open a room in another account',async t=>{
 let finish;t.client.create=()=>new Promise(r=>{finish=r;});await t.render();await t.click('Create or recover battle');
 await t.render({accountId:'other',sessionKey:'login-2'});await act(async()=>finish({status:'waiting',room_id:'ABC123'}));
 assert.ok(t.button('Create or recover battle'));assert.doesNotMatch(t.container.textContent,/Battle ABC123/);
});
scenario('invalid invite is rejected without a request',async t=>{
 await t.render();await t.click('Join battle');assert.equal(t.calls.length,0);assert.match(t.container.textContent,/six-character/);
});
scenario('guest explicitly joins and enters the admitted board',async t=>{
 await t.render();const input=t.container.querySelector('input');
 await act(async()=>{Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set.call(input,'abc123');input.dispatchEvent(new window.Event('input',{bubbles:true}));});
 await t.click('Join battle');assert.deepEqual(t.calls,['ABC123']);assert.match(t.container.textContent,/Your turn/);assert.equal(t.data.size,0);
});
scenario('double create taps cannot allocate or send a second request',async t=>{
 let finish;t.client.create=request=>{t.calls.push(request);return new Promise(r=>{finish=r;});};
 await t.render();await t.click('Create or recover battle');await t.click('Create or recover battle');
 assert.deepEqual(t.calls,[id]);assert.equal(t.data.size,1);
 await act(async()=>finish({status:'waiting',room_id:'ABC123'}));assert.match(t.container.textContent,/Waiting for your opponent/);
});
scenario('confirmed cancellation permits returning to a new create identity',async t=>{
 t.props.storage.removeItem=key=>t.data.delete(key);t.client.requestStatus=async()=>({status:'retirable'});
 t.client.cancel=async()=>({status:'cancelled'});
 await t.render();await t.click('Create or recover battle');await t.click('Cancel invitation');
 await t.click('Return to new battle');assert.equal(t.data.size,0);assert.ok(t.button('Create or recover battle'));
 const next='abcdef00-0000-4000-8000-000000000002';await t.render({newId:()=>next});await t.click('Create or recover battle');
 assert.deepEqual(t.calls,[id,next]);
});
scenario('unverified cancellation proof keeps the existing request and view',async t=>{
 t.props.storage.removeItem=key=>t.data.delete(key);t.client.requestStatus=async()=>({status:'pending'});t.client.cancel=async()=>({status:'cancelled'});
 await t.render();await t.click('Create or recover battle');await t.click('Cancel invitation');await t.click('Return to new battle');
 assert.deepEqual([...t.data.values()],[id]);assert.equal(t.button('Create or recover battle'),undefined);assert.match(t.container.textContent,/could not be confirmed/);
});
scenario('return-to-entry waits for delayed server retirement proof and local removal',async t=>{
 let finish;
 t.props.storage.removeItem=key=>t.data.delete(key);
 t.client.requestStatus=()=>new Promise(resolve=>{finish=resolve;});
 t.client.cancel=async()=>({status:'cancelled'});
 await t.render();await t.click('Create or recover battle');await t.click('Cancel invitation');
 await t.click('Return to new battle');
 assert.equal(t.button('Create or recover battle'),undefined);
 assert.equal(t.button('Return to new battle').disabled,true);
 assert.deepEqual([...t.data.values()],[id]);
 await act(async()=>finish({status:'retirable'}));
 assert.ok(t.button('Create or recover battle'));
 assert.equal(t.data.size,0);
});

scenario('queued allocation after session replacement never writes the old account key',async t=>{
 let release;t.props.locks.request=(key,options,fn)=>new Promise((resolve,reject)=>{release=()=>Promise.resolve().then(fn).then(resolve,reject);});
 await t.render();await t.click('Create or recover battle');await t.render({accountId:'other',sessionKey:'login-2'});
 await act(async()=>release());assert.equal(t.data.size,0);assert.equal(t.calls.length,0);
});
scenario('client invalidation blocks allocation before a delayed React unmount',async t=>{
 t.client.assertCurrent=()=>{throw Error('changed');};await t.render();await t.click('Create or recover battle');
 assert.equal(t.data.size,0);assert.equal(t.calls.length,0);
});

const capacityError=()=>({response:{status:409,data:{detail:{code:'battle_capacity_exhausted'}}}});
scenario('create capacity stops repeat attempts without deleting the persisted request',async t=>{
 t.client.create=async request=>{t.calls.push(request);throw capacityError();};
 await t.render();await t.click('Create or recover battle');
 assert.match(t.container.textContent,/game-history limit/);
 assert.doesNotMatch(t.container.textContent,/Retry to recover/);
 assert.equal(t.button('Create or recover battle').disabled,true);
 await t.click('Create or recover battle');assert.deepEqual(t.calls,[id]);assert.deepEqual([...t.data.values()],[id]);
 // A later authenticated session can check again, using exactly the saved key.
 await t.render({sessionKey:'login-2',newId:()=>{throw Error('must not reallocate');}});
 t.client.create=async request=>{t.calls.push(request);return {status:'waiting',room_id:'ABC123'};};
 await t.click('Create or recover battle');assert.deepEqual(t.calls,[id,id]);
});
scenario('join capacity blocks only that code and preserves existing create recovery',async t=>{
 t.data.set('existing-key',id);
 t.client.join=async code=>{t.calls.push(code);throw capacityError();};
 await t.render();const input=t.container.querySelector('input');
 const type=async value=>act(async()=>{Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set.call(input,value);input.dispatchEvent(new window.Event('input',{bubbles:true}));});
 await type('abc123');await t.click('Join battle');assert.equal(t.button('Join battle').disabled,true);
 await t.click('Join battle');assert.deepEqual(t.calls,['ABC123']);assert.deepEqual([...t.data.values()],[id]);
 assert.equal(t.button('Create or recover battle').disabled,false);
 await type('def456');assert.equal(t.button('Join battle').disabled,false);
 await type('abc123');assert.equal(t.button('Join battle').disabled,true);
});
scenario('untyped conflict and wrong-status capacity remain ordinary recoverable failures',async t=>{
 for(const error of [{response:{status:409,data:{detail:'conflict'}}},{response:{status:503,data:{detail:{code:'battle_capacity_exhausted'}}}}]){
  t.client.create=async()=>{throw error;};await t.render();await t.click('Create or recover battle');
  assert.equal(t.button('Create or recover battle').disabled,false);assert.match(t.container.textContent,/Retry to recover/);
 }
});


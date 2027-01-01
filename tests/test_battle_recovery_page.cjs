const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const deps=Module.createRequire(path.resolve(__dirname,'../frontend/package.json'));
const dom=new (deps('jsdom').JSDOM)('<body></body>',{url:'https://example.test'});
global.window=dom.window;global.document=dom.window.document;global.localStorage=dom.window.localStorage;
Object.defineProperty(global,'navigator',{configurable:true,value:dom.window.navigator});
global.IS_REACT_ACT_ENVIRONMENT=true;
const React=deps('react'),{act}=React,{createRoot}=deps('react-dom/client');
const tick=()=>act(async()=>{});
test('staged page binds verified generations and fences old clients before React updates',async()=>{
 const {battleRecoveryClient}=await import('../frontend/src/lib/battleRecovery.mjs');
 let session={accountId:'one',token:'same'},auth,entry,calls=0,resolve;
 const getter=id=>session?.accountId===id?session:null;
 auth={user:{id:'one'},loading:false,refresh(){},getVerifiedBattleSession:getter};
 const api={post:()=>{calls++;return new Promise(r=>{resolve=r;});}};
 const file=path.resolve(__dirname,'../frontend/src/pages/BattleRecovery.jsx');
 const code=deps('@babel/core').transformSync(fs.readFileSync(file,'utf8'),{filename:file,babelrc:false,configFile:false,
 plugins:[[deps.resolve('@babel/plugin-transform-react-jsx'),{runtime:'automatic'}],deps.resolve('@babel/plugin-transform-modules-commonjs')]}).code;
 const imports={'../context/AuthContext':{useAuth:()=>auth},'../lib/api':{__esModule:true,default:api},
 '../lib/battleRecovery.mjs':{battleRecoveryClient},'./BattleRecoveryEntry':{__esModule:true,default:props=>{entry=props;return React.createElement('p',null,'Entry');}}};
 const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(path.dirname(file));
 const original=m.require.bind(m);m.require=id=>imports[id]||original(id);m._compile(code,file);
 const Page=m.exports.default,container=document.createElement('div');document.body.append(container);const root=createRoot(container);
 const render=()=>root.render(React.createElement(React.StrictMode,null,React.createElement(Page)));
 try{
  await act(async()=>render());assert(entry);entry.client.assertCurrent(); // StrictMode replay leaves a usable client.
  const first=entry,request=first.client.create('abcdef00-0000-4000-8000-000000000001');
  const rejected=assert.rejects(request,/session/i);await tick();
  session=null; // Token invalidation is visible before storage event/React commit.
  assert.throws(()=>first.client.assertCurrent(),/session/i);
  resolve({data:{status:'waiting',room_id:'ABCDEF'}});await rejected;assert.equal(calls,1);
  await act(async()=>render());assert.match(container.textContent,/Verify your account/);
  session={accountId:'one',token:'same'};await act(async()=>render());
  assert.notEqual(entry.client,first.client);assert.notEqual(entry.sessionKey,first.sessionKey);entry.client.assertCurrent();
  const second=entry;session={accountId:'one',token:'same'}; // Refresh/same-token login creates a new verified generation.
  assert.throws(()=>second.client.assertCurrent(),/session/i);
  await act(async()=>render());assert.notEqual(entry.sessionKey,second.sessionKey);
  session={accountId:'two',token:'new'};await act(async()=>render()); // Stale user cannot borrow another account's session.
  assert.match(container.textContent,/Verify your account/);
  auth={...auth,user:{id:'two'}};await act(async()=>render());assert.equal(entry.accountId,'two');
  session=null;auth={...auth,user:{id:'two',account_deletion_pending:true}};await act(async()=>render());
  assert.match(container.textContent,/Verify your account/);
  auth={...auth,user:null};await act(async()=>render());assert.equal(container.textContent,'Signed out');
  assert.equal(calls,1);
 }finally{await act(async()=>root.unmount());container.remove();}
});

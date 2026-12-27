const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const deps=Module.createRequire(path.resolve(__dirname,'../frontend/package.json'));
const dom=new (deps('jsdom').JSDOM)('<body></body>',{url:'https://example.test'});
global.window=dom.window;global.document=dom.window.document;global.IS_REACT_ACT_ENVIRONMENT=true;
Object.defineProperty(global,'navigator',{configurable:true,value:dom.window.navigator});
const React=deps('react'),{act}=React,{createRoot}=deps('react-dom/client');
const file=path.resolve(__dirname,'../frontend/src/pages/AccountSettings.jsx');
const code=deps('@babel/core').transformSync(fs.readFileSync(file,'utf8'),{filename:file,babelrc:false,configFile:false,plugins:[[deps.resolve('@babel/plugin-transform-react-jsx'),{runtime:'automatic'}],deps.resolve('@babel/plugin-transform-modules-commonjs')]}).code;
let user,requests,events;
const imports={'@/context/AuthContext':{useAuth:()=>({user,deleteAccount:password=>new Promise((resolve,reject)=>requests.push({password,resolve,reject}))})},
'react-router-dom':{useNavigate:()=>()=>events.push('navigate')},
'lucide-react':{Trash2:()=>null,ShieldAlert:()=>null},
'sonner':{toast:{success:()=>events.push('success'),error:()=>events.push('error')}}};
const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(path.dirname(file));
const original=m.require.bind(m);m.require=id=>imports[id]||original(id);m._compile(code,file);const Settings=m.exports.default;
function fill(input,value){Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set.call(input,value);input.dispatchEvent(new window.Event('input',{bubbles:true}));}
for(const outcome of ['success','failure','reject']) test('account switch clears deletion inputs and ignores late '+outcome,async()=>{
 user={id:'A',email:'a@example.invalid'};requests=[];events=[];window.confirm=()=>true;
 const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
 const render=()=>root.render(React.createElement(Settings));
 const input=name=>container.querySelector('[data-testid="delete-account-'+name+'-input"]');
 try{
  await act(async()=>render());
  await act(async()=>{fill(input('password'),'synthetic-password');fill(input('confirm'),'DELETE');});
  await act(async()=>container.querySelector('button').click());assert.equal(requests.length,1);
  user={id:'B',email:'b@example.invalid'};await act(async()=>render());
  assert.equal(input('password').value,'');assert.equal(input('confirm').value,'');
  assert.equal(container.querySelector('button').disabled,true);assert.match(container.textContent,/b@example.invalid/);
  await act(async()=>{if(outcome==='reject')requests[0].reject(Error('offline'));else requests[0].resolve({ok:outcome==='success',error:'old account'});});
  assert.deepEqual(events,[]);assert.equal(requests.length,1);
  await act(async()=>container.querySelector('button').click());assert.equal(requests.length,1);
  await act(async()=>{fill(input('password'),'new-synthetic-password');fill(input('confirm'),'DELETE');});
  user={...user,name:'Updated'};await act(async()=>render());
  assert.equal(input('password').value,'new-synthetic-password');assert.equal(container.querySelector('button').disabled,false);
 }finally{await act(async()=>root.unmount());container.remove();}
});


for(const outcome of ['success','failure','reject']) test('SPA route exit ignores late account deletion '+outcome,async()=>{
 user={id:'route-exit',email:'route-exit@example.invalid'};requests=[];events=[];window.confirm=()=>true;
 const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
 try{
  await act(async()=>root.render(React.createElement(Settings)));
  await act(async()=>{
   fill(container.querySelector('[data-testid="delete-account-password-input"]'),'synthetic-password');
   fill(container.querySelector('[data-testid="delete-account-confirm-input"]'),'DELETE');
  });
  await act(async()=>container.querySelector('[data-testid="delete-account-button"]').click());
  assert.equal(requests.length,1);
  // A React Router navigation away unmounts the page while the server request is pending.
  await act(async()=>root.render(null));
  await act(async()=>{
   if(outcome==='reject')requests[0].reject(Error('synthetic offline'));
   else requests[0].resolve({ok:outcome==='success',error:'synthetic failure'});
   await Promise.resolve();
  });
  assert.deepEqual(events,[]);
  assert.equal(container.textContent,'');
 }finally{await act(async()=>root.unmount());container.remove();}
});


test('rapid duplicate delete clicks dispatch only one request while pending',async()=>{
 user={id:'double-click',email:'double-click@example.invalid'};requests=[];events=[];window.confirm=()=>true;
 const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
 try{
  await act(async()=>root.render(React.createElement(Settings)));
  await act(async()=>{
   fill(container.querySelector('[data-testid="delete-account-password-input"]'),'synthetic-password');
   fill(container.querySelector('[data-testid="delete-account-confirm-input"]'),'DELETE');
  });
  const button=container.querySelector('[data-testid="delete-account-button"]');
  await act(async()=>{button.click();button.click();});
  assert.equal(requests.length,1);
  assert.equal(requests[0].password,'synthetic-password');
  assert.equal(button.disabled,true);
  assert.deepEqual(events,[]);
  await act(async()=>requests[0].resolve({ok:false,error:'synthetic retryable failure'}));
  assert.equal(container.querySelector('[data-testid="delete-account-button"]').disabled,false);
  assert.deepEqual(events,['error']);
 }finally{await act(async()=>root.unmount());container.remove();}
});

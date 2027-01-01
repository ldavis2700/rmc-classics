const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),Module=require('node:module');
const deps=Module.createRequire(path.resolve(__dirname,'../frontend/package.json'));
const dom=new (deps('jsdom').JSDOM)('<body></body>',{url:'https://example.test'});
global.window=dom.window;global.document=dom.window.document;global.IS_REACT_ACT_ENVIRONMENT=true;
Object.defineProperty(global,'navigator',{configurable:true,value:dom.window.navigator});
const React=deps('react'),{act}=React,{createRoot}=deps('react-dom/client');
function load(relative,imports={}){
 const file=path.resolve(__dirname,'../frontend/src',relative);
 const code=deps('@babel/core').transformSync(fs.readFileSync(file,'utf8'),{filename:file,babelrc:false,configFile:false,plugins:[[deps.resolve('@babel/plugin-transform-react-jsx'),{runtime:'automatic'}],deps.resolve('@babel/plugin-transform-modules-commonjs')]}).code;
 const m=new Module(file,module);m.filename=file;m.paths=Module._nodeModulePaths(path.dirname(file));
 const original=m.require.bind(m);m.require=id=>imports[id]||original(id);m._compile(code,file);return m.exports;
}
test('support preference remains usable with blocked storage and reports session-only choices',async()=>{
 const monetization=load('lib/monetization.js'),events=[];
 const Page=load('pages/SupportRMC.jsx',{
  '@/lib/monetization':monetization,'@/lib/analytics':{trackEvent:(...args)=>events.push(args)},
  'react-router-dom':{Link:({children})=>React.createElement('span',null,children)},
  'lucide-react':Object.fromEntries(['Crown','ExternalLink','Mail','ShieldCheck','ShoppingBag'].map(x=>[x,()=>null]))
 }).default;
 const descriptor=Object.getOwnPropertyDescriptor(window,'localStorage');
 Object.defineProperty(window,'localStorage',{configurable:true,get(){throw Error('blocked');}});
 const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
 try{
  await act(async()=>root.render(React.createElement(Page)));
  const buttons=container.querySelectorAll('[aria-label="Advertising preference"] button');
  assert.equal(buttons[0].getAttribute('aria-pressed'),'true');
  await act(async()=>buttons[1].click());
  assert.equal(buttons[1].getAttribute('aria-pressed'),'true');
  assert.match(container.querySelector('#ad-preference-status').textContent,/this tab only/);
  assert.equal(monetization.getAdPreference(),'personalized');
  await act(async()=>buttons[0].click());
  assert.equal(monetization.getAdPreference(),'contextual');
  Object.defineProperty(window,'localStorage',descriptor);
  await act(async()=>buttons[1].click());
  assert.equal(container.querySelector('#ad-preference-status').textContent,'Preference saved.');
  assert.equal(window.localStorage.getItem('rmc_ad_preference_v1'),'personalized');
  assert.deepEqual(events.map(x=>x[1].preference),['personalized','contextual','personalized']);
 }finally{await act(async()=>root.unmount());container.remove();Object.defineProperty(window,'localStorage',descriptor);window.localStorage.clear();}
});

function supportPage() {
 return load('pages/SupportRMC.jsx', {
  '@/lib/monetization':load('lib/monetization.js'), '@/lib/analytics':{trackEvent:()=>{}},
  'react-router-dom':{Link:({children})=>React.createElement('span',null,children)},
  'lucide-react':Object.fromEntries(['Crown','ExternalLink','Mail','ShieldCheck','ShoppingBag'].map(x=>[x,()=>null]))
 }).default;
}
for (const reducedMotion of [true, false, undefined]) {
 test(`sponsor deep link moves keyboard focus and respects reduced motion (${reducedMotion})`, async()=>{
  const old={raf:window.requestAnimationFrame,cancel:window.cancelAnimationFrame,media:window.matchMedia,scroll:window.HTMLElement.prototype.scrollIntoView};
  const pending=new Map(), calls=[];
  window.history.replaceState(null,'','#sponsorships');
  window.requestAnimationFrame=callback=>{pending.set(1,callback);return 1;};
  window.cancelAnimationFrame=id=>pending.delete(id);
  window.matchMedia=reducedMotion===undefined ? undefined : query=>{
   assert.equal(query,'(prefers-reduced-motion: reduce)');return {matches:reducedMotion};
  };
  window.HTMLElement.prototype.scrollIntoView=function(options){calls.push({node:this,options});};
  const container=document.createElement('div');document.body.append(container);const root=createRoot(container);
  try {
   await act(async()=>root.render(React.createElement(supportPage())));
   assert.equal(pending.size,1);
   await act(async()=>pending.get(1)());
   const target=container.querySelector('#sponsorships');
   assert.equal(document.activeElement===target,true,'deep link must move focus to the visible destination');
   assert.equal(target.getAttribute('tabindex'),'-1','destination must not add a regular tab stop');
   assert.equal(document.getElementById(target.getAttribute('aria-labelledby')).textContent.trim(),'Preview the placement before deciding');
   assert.equal(calls.length,1);
   assert.equal(calls[0].node===target,true);
   assert.deepEqual(calls[0].options,{behavior:reducedMotion?'instant':'smooth',block:'start'});
  } finally {
   await act(async()=>root.unmount());container.remove();window.history.replaceState(null,'','/');
   window.requestAnimationFrame=old.raf;window.cancelAnimationFrame=old.cancel;window.matchMedia=old.media;
   window.HTMLElement.prototype.scrollIntoView=old.scroll;
  }
 });
}
test('ordinary support entry leaves focus alone and unmount cancels pending deep-link movement',async()=>{
 const old={raf:window.requestAnimationFrame,cancel:window.cancelAnimationFrame};
 const pending=new Map();let requested=0;
 window.requestAnimationFrame=callback=>{pending.set(++requested,callback);return requested;};
 window.cancelAnimationFrame=id=>pending.delete(id);
 const trigger=document.createElement('button');document.body.append(trigger);trigger.focus();
 const container=document.createElement('div');document.body.append(container);
 let root=createRoot(container),mounted=true;
 try {
  window.history.replaceState(null,'','/');
  await act(async()=>root.render(React.createElement(supportPage())));
  assert.equal(requested,0);assert.equal(document.activeElement===trigger,true);
  await act(async()=>root.unmount());mounted=false;
  window.history.replaceState(null,'','#sponsorships');
  root=createRoot(container);mounted=true;
  await act(async()=>root.render(React.createElement(supportPage())));
  assert.equal(pending.size,1);
  await act(async()=>root.unmount());mounted=false;
  assert.equal(pending.size,0,'unmounted route must cancel pending focus/scroll');
  assert.equal(document.activeElement===trigger,true);
 } finally {
  if(mounted)await act(async()=>root.unmount());container.remove();trigger.remove();
  window.history.replaceState(null,'','/');window.requestAnimationFrame=old.raf;window.cancelAnimationFrame=old.cancel;
 }
});

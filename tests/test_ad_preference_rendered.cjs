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

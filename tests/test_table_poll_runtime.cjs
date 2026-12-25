const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/pages/TablePlay.jsx'),'utf8');
const start=source.indexOf('  useEffect(() => {\n    let cancelled = false;');
const end=source.indexOf('  useEffect(() => { const timer = setInterval',start);
assert(start>=0&&end>start);
function harness(){
 const requests=[],events=[],timers=new Map(),listeners=new Map();let cleanup,id=0;
 const document={visibilityState:'visible',addEventListener:(n,f)=>listeners.set(n,f),removeEventListener:n=>listeners.delete(n)};
 const request=(url,config)=>new Promise((resolve,reject)=>requests.push({url,config,resolve,reject}));
 vm.runInNewContext(source.slice(start,end),{
 useEffect:fn=>{cleanup=fn();},roomId:'ABCD1234',AbortController,document,
 window:{addEventListener:(n,f)=>listeners.set(n,f),removeEventListener:n=>listeners.delete(n)},
 api:{get:request,post:(url,body,config)=>request(url,config)},receive:r=>events.push(['receive',r]),
 setFatal:v=>events.push(['fatal',v]),setError:v=>events.push(['error',v]),setConnected:v=>events.push(['connected',v]),
 formatApiErrorDetail:()=> 'Unavailable',setTimeout:fn=>{timers.set(++id,fn);return id;},clearTimeout:i=>timers.delete(i)
 });
 return {requests,events,timers,listeners,document,cleanup,emit:n=>listeners.get(n)?.(),tick(){const [key,fn]=timers.entries().next().value;timers.delete(key);fn();}};
}
const settle=()=>new Promise(r=>setImmediate(r));
for(const status of [400,401,403,404,409,410])test('terminal '+status+' does not retry on online or visibility events',async()=>{
 const h=harness();h.requests[0].reject({response:{status}});await settle();
 assert.equal(h.timers.size,0);h.emit('online');h.emit('visibilitychange');assert.equal(h.requests.length,1);
 assert.deepEqual(h.events,[['fatal',true],['error','Unavailable']]);
});
test('ended table stops polling even after background/foreground and reconnect',async()=>{
 const h=harness();h.requests[0].resolve({data:{status:'ended'}});await settle();
 h.document.visibilityState='hidden';h.emit('visibilitychange');h.document.visibilityState='visible';h.emit('visibilitychange');h.emit('online');
 assert.equal(h.requests.length,1);assert.equal(h.timers.size,0);
});
test('transient failure still retries and successful join changes polling to GET',async()=>{
 const h=harness();h.requests[0].reject({response:{status:503}});await settle();assert.equal(h.timers.size,1);
 h.tick();assert.equal(h.requests[1].url,'/tables/ABCD1234/join');h.requests[1].resolve({data:{status:'playing'}});await settle();
 h.tick();assert.equal(h.requests[2].url,'/tables/ABCD1234');h.requests[2].resolve({data:{status:'ended'}});await settle();assert.equal(h.timers.size,0);
});
test('resume during in-flight request does not duplicate polling',async()=>{
 const h=harness();h.emit('online');h.emit('visibilitychange');assert.equal(h.requests.length,1);
 h.requests[0].resolve({data:{status:'waiting'}});await settle();assert.equal(h.timers.size,1);h.cleanup();assert.equal(h.timers.size,0);
});
test('cleanup aborts transport, removes listeners and ignores late response',async()=>{
 const h=harness();h.cleanup();assert.equal(h.requests[0].config.signal.aborted,true);assert.equal(h.listeners.size,0);
 h.requests[0].resolve({data:{status:'playing'}});await settle();assert.deepEqual(h.events,[]);assert.equal(h.timers.size,0);
});

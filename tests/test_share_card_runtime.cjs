const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/components/rmc/ShareCard.jsx'),'utf8');
const start=source.indexOf('export default function ShareCard('),end=source.indexOf('\n  if (!game) return null;',start);
assert(start>=0&&end>start);
// Run the component's actual hooks and callbacks, with deferred platform calls.
function harness(){
 const slots=[],effects=[],requests=[],events=[],timers=new Map();let cursor=0,ec=0,mounted=true,writes=0,timerId=0;
 const run=vm.runInNewContext('('+source.slice(start,end).replace('export default ','')+';return {doShare,copyText,copied,pending:typeof pending!=="undefined"?pending:false,close:typeof closeDialog!=="undefined"?closeDialog:onClose};})',{
 useState:v=>{const i=cursor++;if(!(i in slots))slots[i]=v;return[slots[i],n=>{if(!mounted)writes++;slots[i]=n;}];},
 useRef:v=>{const i=cursor++;return slots[i]||(slots[i]={current:v});},useMemo:fn=>fn(),
 useEffect:(fn,deps)=>{const i=ec++,old=effects[i];if(!old||deps.some((v,j)=>!Object.is(v,old.deps[j]))){old?.dispose?.();effects[i]={deps,dispose:fn()};}},
 share:payload=>new Promise((resolve,reject)=>requests.push({kind:'share',payload,resolve,reject})),
 navigator:{clipboard:{writeText:payload=>new Promise((resolve,reject)=>requests.push({kind:'copy',payload,resolve,reject}))}},
 sfx:{click(){}},haptic(){},publicGameShareUrl:p=>'https://rmcclassics.com'+p,
 toast:{success:m=>events.push(['success',m]),error:m=>events.push(['error',m])},
 setTimeout:fn=>{timers.set(++timerId,fn);return timerId;},clearTimeout:id=>timers.delete(id)
 });
 let props={open:true,onClose:()=>events.push(['close']),game:{name:'Spades',path:'/spades'},won:true,statLabel:'Score',statValue:120};
 function render(next={}){props={...props,...next};cursor=ec=0;return run(props);}
 return{render,requests,events,timers,get writes(){return writes;},unmount(){effects.forEach(e=>e.dispose?.());mounted=false;}};
}
test('same-event Share and Copy clicks start only one platform action',async()=>{
 const h=harness(),ui=h.render(),p=ui.doShare();ui.doShare();ui.copyText();assert.equal(h.requests.length,1);assert.equal(h.render().pending,true);
 h.requests[0].resolve(true);await p;assert.equal(h.render().pending,false);assert.equal(h.events.length,1);
});
test('same-event Copy clicks write once and reset confirmation on timer',async()=>{
 const h=harness(),ui=h.render(),p=ui.copyText();ui.copyText();assert.equal(h.requests.length,1);h.requests[0].resolve();await p;
 assert.equal(h.render().copied,true);assert.equal(h.timers.size,1);[...h.timers.values()][0]();assert.equal(h.render().copied,false);
});
for(const action of ['doShare','copyText'])for(const result of ['success','failure','reject'])test(action+' late '+result+' after close has no feedback',async()=>{
 const h=harness(),p=h.render()[action]();h.render({open:false});
 if(result==='reject'||(action==='copyText'&&result==='failure'))h.requests[0].reject(Error('private detail'));else h.requests[0].resolve(result==='success');
 await p;assert.deepEqual(h.events,[]);assert.equal(h.timers.size,0);assert.equal(h.render({open:true}).copied,false);
});
test('close handler invalidates feedback before parent rerenders',async()=>{
 const h=harness(),ui=h.render(),p=ui.doShare();ui.close();h.requests[0].resolve(true);await p;assert.deepEqual(h.events,[['close']]);
});
test('reopening waits for existing platform action and suppresses its result',async()=>{
 const h=harness(),p=h.render().doShare();h.render({open:false});let ui=h.render({open:true});ui.copyText();assert.equal(h.requests.length,1);
 h.requests[0].resolve(true);await p;assert.deepEqual(h.events,[]);ui=h.render();assert.equal(ui.pending,false);
 const retry=ui.copyText();h.requests[1].resolve();await retry;assert.equal(h.events.length,1);
});
test('changing displayed result invalidates old completion',async()=>{
 const h=harness(),p=h.render().doShare();h.render({statValue:240});h.requests[0].resolve(true);await p;assert.deepEqual(h.events,[]);
});
test('close clears copy timer and stale queued callback cannot alter new result',async()=>{
 const h=harness(),p=h.render().copyText();h.requests[0].resolve();await p;const old=[...h.timers.values()][0];h.render({open:false});assert.equal(h.timers.size,0);
 const next=h.render({open:true,statValue:240}).copyText();h.requests[1].resolve();await next;old();assert.equal(h.render().copied,true);
});
for(const action of ['doShare','copyText'])test(action+' rejection permits retry with generic error',async()=>{
 const h=harness(),p=h.render()[action]();h.requests[0].reject(Error('private detail'));await p;assert.equal(h.render().pending,false);assert.equal(h.events[0][0],'error');assert.ok(!h.events[0][1].includes('private detail'));
 const retry=h.render()[action]();h.requests[1].resolve(true);await retry;assert.equal(h.requests.length,2);
});
for(const action of ['doShare','copyText'])test(action+' completion after unmount has no state writes or feedback',async()=>{
 const h=harness(),p=h.render()[action]();h.unmount();h.requests[0].resolve(true);await p;assert.equal(h.writes,0);assert.deepEqual(h.events,[]);assert.equal(h.timers.size,0);
});
test('cancel is silent and closed dialogs cannot start actions',async()=>{
 const h=harness(),p=h.render().doShare();h.requests[0].resolve(null);await p;assert.deepEqual(h.events,[]);const ui=h.render({open:false});ui.doShare();ui.copyText();assert.equal(h.requests.length,1);
});

test('previous copy timer cannot clear a later confirmation in the same dialog',async()=>{
 const h=harness(),p=h.render().copyText();h.requests[0].resolve();await p;const old=[...h.timers.values()][0];
 const next=h.render().copyText();h.requests[1].resolve();await next;old();assert.equal(h.render().copied,true);
});

test('same-game metadata refresh preserves pending share and its current feedback',async()=>{
 const h=harness(),p=h.render().doShare();
 h.render({game:{name:'Spades',path:'/spades',color:'#00ffff'}});
 assert.equal(h.render().pending,true);h.requests[0].resolve(true);await p;
 assert.deepEqual(h.events,[['success','Result shared or copied']]);assert.equal(h.render().pending,false);
});
test('removing the game invalidates pending share and prevents new actions',async()=>{
 const h=harness(),p=h.render().doShare();const ui=h.render({game:null});ui.copyText();assert.equal(h.requests.length,1);
 h.requests[0].resolve(true);await p;assert.deepEqual(h.events,[]);
});

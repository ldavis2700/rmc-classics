const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/pages/TablePlay.jsx'),'utf8');
const start=source.indexOf('function OnlineTable({ roomId }) {'),end=source.indexOf('  if (fatal) return',start);
assert(start>=0&&end>start);
// Actual component hooks and invitation handler, no network or real share sheet.
function harness(){
 const slots=[],effects=[],requests=[],events=[];let cursor=0,ec=0,mounted=true,writes=0;
 const run=vm.runInNewContext('('+source.slice(start,end)+'return {invite,setRoom,setFatal,pending:typeof invitePending!=="undefined"?invitePending:false};})',{
 useState:v=>{const i=cursor++;if(!(i in slots))slots[i]=v;return[slots[i],n=>{if(!mounted)writes++;slots[i]=typeof n==='function'?n(slots[i]):n;}];},
 useRef:v=>{const i=cursor++;return slots[i]||(slots[i]={current:v});},useCallback:fn=>fn,
 useEffect:(fn,deps)=>{const i=ec++,old=effects[i];if(!old||deps.some((v,j)=>!Object.is(v,old.deps[j]))){old?.dispose?.();effects[i]={deps,dispose:fn()};}},
 useNavigate:()=>()=>{},AbortController,Date,
 document:{visibilityState:'hidden',addEventListener(){},removeEventListener(){}},window:{addEventListener(){},removeEventListener(){}},
 setTimeout:()=>1,clearTimeout(){},setInterval:()=>2,clearInterval(){},
 api:{},publicAppBaseUrl:()=> 'https://rmcclassics.com',
 share:payload=>new Promise((resolve,reject)=>requests.push({payload,resolve,reject})),
 toast:{error:m=>events.push(m)},formatApiErrorDetail:()=> 'Failed'
 });
 const render=()=>{cursor=ec=0;return run({roomId:'ABCD1234'});};
 render().setRoom({game:'spades',status:'waiting'});render();
 return{render,requests,events,get writes(){return writes;},status(status){render().setRoom({game:'spades',status});return render();},unmount(){effects.forEach(e=>e.dispose?.());mounted=false;}};
}
test('double click opens only one invitation and releases lock after cancellation',async()=>{
 const h=harness(),ui=h.render(),p=ui.invite();ui.invite();assert.equal(h.requests.length,1);assert.equal(h.render().pending,true);
 assert.equal(h.requests[0].payload.url,'https://rmcclassics.com/table/ABCD1234');assert.match(h.requests[0].payload.text,/Spades.*ABCD1234/);
 h.requests[0].resolve(null);await p;assert.equal(h.render().pending,false);assert.deepEqual(h.events,[]);
 const q=h.render().invite();h.requests[1].resolve(true);await q;assert.deepEqual(h.events,[]);
});
for(const result of [false,'reject'])test('current failure '+result+' is generic and permits retry',async()=>{
 const h=harness(),p=h.render().invite();if(result==='reject')h.requests[0].reject(Error('private detail'));else h.requests[0].resolve(result);
 await p;assert.equal(h.events.length,1);assert.match(h.events[0],/table code/);assert.ok(!h.events[0].includes('private detail'));assert.equal(h.render().pending,false);
 const q=h.render().invite();h.requests[1].resolve(null);await q;
});
for(const action of ['unmount','playing','ended'])for(const result of [false,'reject'])test(action+' suppresses stale '+result+' feedback',async()=>{
 const h=harness(),p=h.render().invite();if(action==='unmount')h.unmount();else h.status(action);
 if(result==='reject')h.requests[0].reject(Error('private detail'));else h.requests[0].resolve(result);await p;
 assert.deepEqual(h.events,[]);assert.equal(h.writes,0);
});
for(const status of ['playing','ended'])test('cannot invite after table becomes '+status,async()=>{const h=harness();await h.status(status).invite();assert.equal(h.requests.length,0);});
test('cannot invite from a fatal table error',async()=>{const h=harness();h.render().setFatal(true);await h.render().invite();assert.equal(h.requests.length,0);});
test('waiting-room polling update preserves the in-flight lock',async()=>{
 const h=harness(),p=h.render().invite();h.status('waiting').invite();assert.equal(h.requests.length,1);h.requests[0].resolve(false);await p;assert.equal(h.events.length,1);
});

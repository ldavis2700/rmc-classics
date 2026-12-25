const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/pages/TablePlay.jsx'),'utf8');
const start=source.indexOf('function OnlineTable({ roomId }) {'),end=source.indexOf('  if (fatal) return',start);
assert(start>=0&&end>start);
// Actual component hooks and invitation handler, no network or real share sheet.
function harness(){
 const slots=[],effects=[],requests=[],events=[];let cursor=0,ec=0,mounted=true,writes=0;
 const run=vm.runInNewContext('('+source.slice(start,end)+'return {move,leave,reportUser,blockUser,setRoom,setConnected,setReport,setReason,busy,room,report,reason};})',{
 useState:v=>{const i=cursor++;if(!(i in slots))slots[i]=v;return[slots[i],n=>{if(!mounted)writes++;slots[i]=typeof n==='function'?n(slots[i]):n;}];},
 useRef:v=>{const i=cursor++;return slots[i]||(slots[i]={current:v});},useCallback:fn=>fn,
 useEffect:(fn,deps)=>{const i=ec++,old=effects[i];if(!old||deps.some((v,j)=>!Object.is(v,old.deps[j]))){old?.dispose?.();effects[i]={deps,fn,dispose:fn()};}},
 useNavigate:()=>url=>events.push(["navigate",url]),AbortController,Date,
 document:{visibilityState:'hidden',addEventListener(){},removeEventListener(){}},window:{confirm:()=>true,addEventListener(){},removeEventListener(){}},
 setTimeout:()=>1,clearTimeout(){},setInterval:()=>2,clearInterval(){},
 api:{post:(url,body,config)=>new Promise((resolve,reject)=>requests.push({url,body,config,resolve,reject})),get:(url,config)=>new Promise((resolve,reject)=>requests.push({url,config,resolve,reject}))},publicAppBaseUrl:()=> 'https://rmcclassics.com',
 share:payload=>new Promise((resolve,reject)=>requests.push({payload,resolve,reject})),
 toast:{error:m=>events.push(m),success:m=>events.push(m)},formatApiErrorDetail:()=> 'Failed'
 });
 const render=()=>{cursor=ec=0;return run({roomId:'ABCD1234'});};
 render().setRoom({game:'spades',status:'playing',version:2});render().setConnected(true);render().setReport({id:'other'});render().setReason('fixture report');render();
 return{render,requests,events,get writes(){return writes;},status(status){render().setRoom({game:'spades',status});return render();},replay(){effects.forEach(e=>e.dispose?.());effects.forEach(e=>{e.dispose=e.fn();});},unmount(){effects.forEach(e=>e.dispose?.());mounted=false;}};
}

const trigger=(h,action)=>h.render()[action](action==='reportUser'?{preventDefault(){}}:action==='blockUser'?{id:'other',name:'Fixture'}:{type:'pass'});
const tick=()=>new Promise(r=>setImmediate(r));
for(const action of ['move','leave','reportUser','blockUser']) {
 for(const outcome of ['resolve','reject'])test(action+' late '+outcome+' after unmount is silent',async()=>{
  const h=harness(),p=trigger(h,action);assert.equal(h.requests.length,1);h.unmount();
  h.requests[0][outcome](outcome==='resolve'?{data:{game:'spades',status:'playing',version:3}}:Error('offline'));
  await tick();
  // Settle an unwanted refresh to expose every old implementation side effect.
  if(h.requests[1])h.requests[1].reject(Error('offline'));
  await p;assert.deepEqual(h.events,[]);assert.equal(h.writes,0);assert.equal(h.requests.length,1);
  assert.equal(h.requests[0].config.signal.aborted,true);
 });
 test(action+' live success remains functional and double click is ignored',async()=>{
  const h=harness(),p=trigger(h,action);await trigger(h,action);assert.equal(h.requests.length,1);assert.equal(h.render().busy,true);
  h.requests[0].resolve({data:action==='reportUser'?{ok:true,report_id:'report-fixture'}:action==='blockUser'?{ok:true,blocked_user_id:'other'}:{game:'spades',status:'playing',version:3}});await p;assert.equal(h.render().busy,false);
  if(action==='move')assert.equal(h.render().room.version,3);
  if(action==='leave')assert.deepEqual(h.events,[['navigate','/tables?game=spades']]);
  if(action==='reportUser')assert.deepEqual(h.events,['Report received.']);
  if(action==='blockUser')assert.deepEqual(h.events,['Player blocked.',['navigate','/tables']]);
 });
}
test('lost move response refreshes once without resending move',async()=>{
 const h=harness(),p=trigger(h,'move');h.requests[0].reject(Error('offline'));await tick();
 assert.equal(h.requests.length,2);assert.equal(h.requests[1].url,'/tables/ABCD1234');assert.equal(h.requests[1].body,undefined);
 h.requests[1].resolve({data:{game:'spades',status:'playing',version:3}});await p;assert.equal(h.render().room.version,3);
});
test('unmount during recovery refresh prevents delayed board updates',async()=>{
 const h=harness(),p=trigger(h,'move');h.requests[0].reject(Error('offline'));await tick();h.events.length=0;h.unmount();
 h.requests[1].resolve({data:{game:'spades',status:'playing',version:3}});await p;assert.equal(h.writes,0);assert.deepEqual(h.events,[]);
});

test('old action completion cannot unlock a new effect session',async()=>{
 const h=harness(),old=trigger(h,'leave');h.replay();const next=trigger(h,'move');
 h.requests[0].resolve({data:{}});await old;assert.deepEqual(h.events,[]);assert.equal(h.render().busy,true);
 await trigger(h,'move');assert.equal(h.requests.length,2);
 h.requests[1].resolve({data:{game:'spades',status:'playing',version:3}});await next;assert.equal(h.render().busy,false);
});

for(const action of ['reportUser','blockUser']) {
 const acknowledgement=action==='reportUser'?{ok:true,report_id:'report-fixture'}:{ok:true,blocked_user_id:'other'};
 for(const [label,data] of [
  ['HTML','<html>RMC CLASSICS</html>'],['missing',undefined],['null',null],['array',[]],['empty',{}],
  ['false acknowledgement',{...acknowledgement,ok:false}],['string acknowledgement',{...acknowledgement,ok:'true'}],
  ['missing receipt',{ok:true}],
  ['invalid receipt',action==='reportUser'?{ok:true,report_id:' '}:{ok:true,blocked_user_id:'wrong-player'}],
 ])test(action+' does not claim success for '+label,async()=>{
  const h=harness(),p=trigger(h,action);h.requests[0].resolve({data});await p;
  assert.equal(h.requests.length,1);assert.equal(h.render().busy,false);
  assert.equal(h.events.length,1);assert.match(h.events[0],/Unable to confirm/);
  assert.equal(h.render().report.id,'other');assert.equal(h.render().reason,'fixture report');
 });
}
for(const action of ['reportUser','blockUser'])test(action+' existing acknowledgement is accepted',async()=>{
 const h=harness(),p=trigger(h,action);
 h.requests[0].resolve({data:action==='reportUser'?{ok:true,report_id:'existing-report',duplicate:true}:{ok:true,blocked_user_id:'other',already_blocked:true}});await p;
 assert.equal(h.requests.length,1);assert.equal(h.render().busy,false);
 if(action==='reportUser'){assert.deepEqual(h.events,['Report received.']);assert.equal(h.render().report,null);assert.equal(h.render().reason,'');}
 else assert.deepEqual(h.events,['Player blocked.',['navigate','/tables']]);
});

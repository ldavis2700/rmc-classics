const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/pages/Friends.jsx'),'utf8');
const start=source.indexOf('function FriendsSession() {'),end=source.indexOf('\n  return (',start);
assert(start>=0&&end>start);
function harness(){
 const slots=[],effects=[],requests=[],mutations=[],events=[];let cursor=0,ec=0,mounted=true,writes=0,token='original';
 const run=vm.runInNewContext('('+source.slice(start,end).replace('export default ','')+'return {load,addFriend,blockUser,removeFriend,reportUser,friends,loading,adding,email,setFriends,setEmail};})',{
 useState:v=>{const i=cursor++;if(!(i in slots))slots[i]=v;return[slots[i],n=>{if(!mounted)writes++;slots[i]=typeof n==='function'?n(slots[i]):n;}];},
 useRef:v=>{const i=cursor++;return slots[i]||(slots[i]={current:v});},
 useEffect:(fn,deps)=>{const i=ec++;if(!effects[i])effects[i]={fn,dispose:fn()};},
 api:{get:()=>new Promise((resolve,reject)=>requests.push({resolve,reject})),post:()=>new Promise((resolve,reject)=>mutations.push({resolve,reject})),delete:()=>new Promise((resolve,reject)=>mutations.push({resolve,reject}))},
 localStorage:{getItem:()=>token},setInterval:()=>1,clearInterval(){},
 window:{confirm:()=>true,prompt:()=> 'fixture report'},sfx:{click(){}},toast:{success:m=>events.push(m),error:m=>events.push(m)},formatApiErrorDetail:()=> 'failed'
 });
 const render=()=>{cursor=ec=0;return run();};render();render().setEmail('fixture@example.test');
 return{render,requests,mutations,events,get writes(){return writes;},changeAccount(){token='new';},logout(){token=null;},replay(){effects.forEach(e=>e.dispose?.());effects.forEach(e=>{e.dispose=e.fn();});},unmount(){effects.forEach(e=>e.dispose?.());mounted=false;}};
}
const tick=()=>new Promise(r=>setImmediate(r));
const trigger=(h,action)=>h.render()[action](action==='addFriend'?{preventDefault(){}}:action==='removeFriend'?'other':{id:'other',name:'Fixture'});
for(const outcome of ['resolve','reject'])test('settled add after token replacement releases its own pending state: '+outcome,async()=>{
 const h=harness(),pending=trigger(h,'addFriend');
 assert.equal(h.render().adding,true);h.changeAccount();
 h.mutations[0][outcome](outcome==='resolve'?{data:{ok:true,friend:{id:'other'}}}:Error('offline'));await pending;
 assert.equal(h.render().adding,false);assert.equal(h.render().email,'fixture@example.test');assert.deepEqual(h.events,[]);
 assert.equal(h.requests.length,1);
 const next=trigger(h,'addFriend');assert.equal(h.mutations.length,2);
 h.mutations[1].resolve({data:{ok:true,friend:{id:'next'}}});await next;assert.equal(h.render().email,'');
});
for(const action of ['addFriend','removeFriend','reportUser','blockUser']){
 for(const departure of ['unmount','account change'])for(const outcome of ['resolve','reject'])test(action+' late '+outcome+' after '+departure+' is silent',async()=>{
  const h=harness();h.requests[0].resolve({data:{friends:[{id:'other'},{id:'keep'}]}});await tick();
  const pending=trigger(h,action);assert.equal(h.mutations.length,1);
  if(departure==='unmount')h.unmount();else h.changeAccount();
  h.mutations[0][outcome](outcome==='resolve'?{data:{ok:true,friend:{id:'other',name:'Fixture'},report_id:'receipt',blocked_user_id:'other'}}:Error('offline'));await pending;
  assert.deepEqual(h.events,[]);assert.equal(h.writes,0);assert.equal(h.requests.length,1);assert.equal(h.render().friends.length,2);
 });
 test(action+' repeated click sends only one request and unlocks after completion',async()=>{
  const h=harness(),first=trigger(h,action),duplicate=trigger(h,action);assert.equal(h.mutations.length,1);
  h.mutations[0].resolve({data:{ok:true,friend:{id:'other',name:'Fixture'},report_id:'receipt',blocked_user_id:'other'}});await Promise.all([first,duplicate]);
  if(action==='addFriend')h.render().setEmail('next@example.test');
  const next=trigger(h,action);assert.equal(h.mutations.length,2);h.mutations[1].reject(Error('offline'));await next;
 });
}
for(const action of ['addFriend','removeFriend','reportUser','blockUser'])for(const unavailable of ['departed','signed out'])test(action+' cannot start when '+unavailable,async()=>{
 const h=harness();if(unavailable==='departed')h.unmount();else h.logout();
 await trigger(h,action);assert.equal(h.mutations.length,0);assert.deepEqual(h.events,[]);assert.equal(h.writes,0);
});
test('old completion cannot unlock a new effect session action',async()=>{
 const h=harness(),old=trigger(h,'removeFriend');h.replay();const next=trigger(h,'reportUser');
 h.mutations[0].resolve({data:{ok:true}});await old;
 await trigger(h,'blockUser');assert.equal(h.mutations.length,2);assert.deepEqual(h.events,[]);
 h.mutations[1].resolve({data:{ok:true,report_id:'receipt'}});await next;assert.equal(h.events.length,1);
});
for(const action of ['addFriend','removeFriend']){
 const valid=action==='addFriend'?{ok:true,friend:{id:'other',name:'Fixture'}}:{ok:true};
 for(const [label,data] of [
  ['HTML','<html>RMC</html>'],['missing',undefined],['null',null],['array',[]],['empty',{}],
  ['false ok',{...valid,ok:false}],['string ok',{...valid,ok:'true'}],
  ...(action==='addFriend'?[
   ['missing friend',{ok:true}],['null friend',{ok:true,friend:null}],['array friend',{ok:true,friend:[]}],
   ['blank identity',{ok:true,friend:{id:' '}}],['numeric identity',{ok:true,friend:{id:42}}]
  ]:[])
 ])test(action+' rejects unconfirmed '+label+' without clearing input or hiding friend',async()=>{
  const h=harness();h.requests[0].resolve({data:{friends:[{id:'other'},{id:'keep'}]}});await tick();
  const p=trigger(h,action);h.mutations[0].resolve({data});await p;
  assert.equal(h.mutations.length,1);assert.equal(h.requests.length,1);assert.equal(h.render().friends.length,2);
  assert.equal(h.render().email,'fixture@example.test');assert.equal(h.render().adding,false);
  assert.equal(h.events.length,1);assert.match(h.events[0],/Unable to confirm/);
 });
 test(action+' valid acknowledgement remains functional',async()=>{
  const h=harness();h.requests[0].resolve({data:{friends:[{id:'other'},{id:'keep'}]}});await tick();
  const p=trigger(h,action);h.mutations[0].resolve({data:valid});await p;
  assert.equal(h.mutations.length,1);assert.equal(h.render().adding,false);
  if(action==='addFriend'){assert.equal(h.render().email,'');assert.equal(h.requests.length,2);assert.match(h.events[0],/Added/);}
  else assert.deepEqual(h.render().friends.map(f=>f.id),['keep']);
 });
}

const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/pages/Friends.jsx'),'utf8');
const start=source.indexOf('export default function Friends() {'),end=source.indexOf('\n  return (',start);
assert(start>=0&&end>start);
function harness(){
 const slots=[],effects=[],requests=[],events=[];let cursor=0,ec=0,mounted=true,writes=0,token='original';
 const run=vm.runInNewContext('('+source.slice(start,end).replace('export default ','')+'return {load,blockUser,removeFriend,friends,loading,setFriends};})',{
 useState:v=>{const i=cursor++;if(!(i in slots))slots[i]=v;return[slots[i],n=>{if(!mounted)writes++;slots[i]=typeof n==='function'?n(slots[i]):n;}];},
 useRef:v=>{const i=cursor++;return slots[i]||(slots[i]={current:v});},
 useEffect:(fn,deps)=>{const i=ec++;if(!effects[i])effects[i]={fn,dispose:fn()};},
 api:{get:()=>new Promise((resolve,reject)=>requests.push({resolve,reject})),post:async()=>({data:{ok:true,blocked_user_id:'other'}}),delete:async()=>({data:{ok:true}})},
 localStorage:{getItem:()=>token},setInterval:()=>1,clearInterval(){},
 window:{confirm:()=>true},sfx:{click(){}},toast:{success:m=>events.push(m),error:m=>events.push(m)},formatApiErrorDetail:()=> 'failed'
 });
 const render=()=>{cursor=ec=0;return run();};render();
 return{render,requests,events,get writes(){return writes;},changeAccount(){token='new';},unmount(){effects.forEach(e=>e.dispose?.());mounted=false;}};
}
const tick=()=>new Promise(r=>setImmediate(r));
for(const action of ['blockUser','removeFriend'])test('late list response cannot undo '+action,async()=>{
 const h=harness();h.render().setFriends([{id:'other'},{id:'keep'}]);
 await h.render()[action](action==='blockUser'?{id:'other',name:'Fixture'}:'other');
 h.requests[0].resolve({data:{friends:[{id:'other'},{id:'keep'}]}});await tick();
 assert.deepEqual(h.render().friends.map(f=>f.id),['keep']);assert.equal(h.render().loading,false);
});
for(const outcome of ['resolve','reject'])test('older '+outcome+' cannot replace latest refresh or end its loading state',async()=>{
 const h=harness();h.render().load();
 h.requests[0][outcome](outcome==='resolve'?{data:{friends:[{id:'old'}]}}:Error('offline'));await tick();
 assert.equal(h.render().loading,true);assert.equal(h.render().friends.length,0);
 h.requests[1].resolve({data:{friends:[{id:'new'}]}});await tick();
 assert.equal(h.render().friends[0].id,'new');assert.equal(h.render().loading,false);
});
for(const outcome of ['resolve','reject'])test('late refresh '+outcome+' after departure is ignored',async()=>{
 const h=harness();h.unmount();h.requests[0][outcome](outcome==='resolve'?{data:{friends:[{id:'old'}]}}:Error('offline'));await tick();assert.equal(h.writes,0);
});
test('refresh from previous account cannot expose its friend list',async()=>{
 const h=harness();h.changeAccount();h.requests[0].resolve({data:{friends:[{id:'old-account-friend'}]}});await tick();assert.equal(h.render().friends.length,0);
});
test('a fresh refresh still updates the list after confirmed block',async()=>{
 const h=harness();h.requests[0].resolve({data:{friends:[{id:'other'},{id:'keep'}]}});await tick();
 await h.render().blockUser({id:'other',name:'Fixture'});h.render().load();
 h.requests[1].resolve({data:{friends:[{id:'keep'},{id:'new'}]}});await tick();
 assert.deepEqual(h.render().friends.map(f=>f.id),['keep','new']);assert.equal(h.render().loading,false);
});
test('departed page cannot start another refresh',()=>{
 const h=harness();h.unmount();h.render().load();assert.equal(h.requests.length,1);assert.equal(h.writes,0);
});
for(const action of ['blockUser','removeFriend'])test('older failed refresh cannot clear list after '+action,async()=>{
 const h=harness();h.render().setFriends([{id:'other'},{id:'keep'}]);
 await h.render()[action](action==='blockUser'?{id:'other',name:'Fixture'}:'other');
 h.requests[0].reject(Error('offline'));await tick();
 assert.deepEqual(h.render().friends.map(f=>f.id),['keep']);assert.equal(h.render().loading,false);
});

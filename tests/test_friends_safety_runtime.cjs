const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/pages/Friends.jsx'),'utf8');
const start=source.indexOf('  const reportUser = async'),end=source.indexOf('\n  return (',start);
assert(start>=0&&end>start);
function harness(data,{reason='fixture report',confirmed=true,reject=false}={}){
 const requests=[],events=[],state={friends:[{id:'other',name:'Fixture'},{id:'keep',name:'Keep'}]};
 const actions=vm.runInNewContext(source.slice(start,end)+'\n({reportUser,blockUser})',{
 window:{prompt:()=>reason,confirm:()=>confirmed},sfx:{click(){}},
 listSession:{current:{active:true,version:0}},setLoading(){},localStorage:{getItem:()=> "fixture-token"},
 api:{post:async(url,body)=>{requests.push({url,body});if(reject)throw new Error('offline');return {data};}},
 toast:{success:m=>events.push(['success',m]),error:m=>events.push(['error',m])},
 setFriends:fn=>{state.friends=fn(state.friends);},formatApiErrorDetail:()=> 'Request failed'
 });
 return {actions,requests,events,state};
}
const friend={id:'other',name:'Fixture'};
for(const action of ['reportUser','blockUser']){
 const ack=action==='reportUser'?{ok:true,report_id:'receipt'}:{ok:true,blocked_user_id:'other'};
 for(const [label,data] of [
  ['HTML','<html>RMC</html>'],['missing',undefined],['null',null],['array',[]],['empty',{}],
  ['false ok',{...ack,ok:false}],['string ok',{...ack,ok:'true'}],['missing receipt',{ok:true}],
  ['invalid receipt',action==='reportUser'?{ok:true,report_id:' '}:{ok:true,blocked_user_id:'someone-else'}]
 ])test(action+' rejects '+label+' without claiming safety success or hiding the friend',async()=>{
  const h=harness(data);await h.actions[action](friend);
  assert.equal(h.requests.length,1);assert.equal(h.state.friends.length,2);
  assert.equal(h.events.length,1);assert.equal(h.events[0][0],'error');assert.match(h.events[0][1],/Unable to confirm/);
 });
 for(const existing of [false,true])test(action+' accepts '+(existing?'existing':'new')+' receipt',async()=>{
  const h=harness({...ack,...(existing?(action==='reportUser'?{duplicate:true}:{already_blocked:true}):{})});
  await h.actions[action](friend);assert.equal(h.requests.length,1);assert.equal(h.events[0][0],'success');
  assert.deepEqual(h.state.friends.map(f=>f.id),action==='blockUser'?['keep']:['other','keep']);
 });
 test(action+' cancelled by user sends nothing',async()=>{
  const h=harness(ack,{reason:null,confirmed:false});await h.actions[action](friend);
  assert.equal(h.requests.length,0);assert.deepEqual(h.events,[]);assert.equal(h.state.friends.length,2);
 });
 test(action+' transport failure does not retry or hide friend',async()=>{
  const h=harness(ack,{reject:true});await h.actions[action](friend);
  assert.equal(h.requests.length,1);assert.equal(h.events[0][0],'error');assert.equal(h.state.friends.length,2);
 });
}

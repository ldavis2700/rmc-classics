const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/context/AuthContext.jsx'),'utf8');
const refresh=source.slice(source.indexOf('  const refresh = useCallback('),source.indexOf('\n  useEffect('));
const effect=source.slice(source.indexOf('  // Keep open tabs'),source.indexOf('  const login = async'));
const login=source.slice(source.indexOf('  const login = async'),source.indexOf('  const register = async'));
function harness(){
 const state={token:'old',user:{id:'old-user'},loading:false},gets=[],posts=[],calls=[];
 const authAttempt={current:0},refreshAttempt={current:0},scoreBatch={current:{pending:1}};
 let listener,cleanup;
 const storage={getItem:()=>state.token,setItem:(k,v)=>{state.token=v;},removeItem:()=>{state.token=null;}};
 const context={verifiedSession:{current:null},localStorage:storage,authAttempt,refreshAttempt,scoreBatch,
  window:{addEventListener:(type,fn)=>{assert.equal(type,'storage');listener=fn;},removeEventListener:(type,fn)=>{assert.equal(type,'storage');assert.equal(listener,fn);listener=null;}},
  useEffect:fn=>{cleanup=fn();},useCallback:fn=>fn,
  setUser:user=>{state.user=user;},setLoading:value=>{state.loading=value;},setRefreshError:value=>{state.error=value;},
  suspendIAP:()=>calls.push('suspend'),configureIAP:async id=>calls.push('configure:'+id),formatApiErrorDetail:()=>'',
  api:{get:()=>new Promise((resolve,reject)=>gets.push({resolve,reject})),post:()=>new Promise(resolve=>posts.push(resolve))}};
 const actions=vm.runInNewContext(refresh+'\n'+effect+'\n'+login+'\n({refresh,login,getVerifiedBattleSession})',context);
 return {state,gets,posts,calls,actions,authAttempt,refreshAttempt,scoreBatch,cleanup:()=>cleanup(),
  dispatch:(extra={})=>listener?.({storageArea:storage,key:'rmc_token',oldValue:'old',newValue:state.token,...extra})};
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
test('other-tab logout clears account, loading and in-flight session work without a request',()=>{
 const h=harness();h.state.token=null;h.dispatch();
 assert.equal(h.state.user,null);assert.equal(h.state.loading,false);assert.equal(h.gets.length,0);
 assert.equal(h.authAttempt.current,1);assert.equal(h.refreshAttempt.current,2);assert.equal(h.scoreBatch.current,null);assert(h.calls.includes('suspend'));
});
test('other-tab login hides old identity until current token is verified',async()=>{
 const h=harness();h.state.token='new';h.dispatch();assert.equal(h.state.user,null);assert.equal(h.state.loading,true);
 h.gets[0].resolve({data:{user:{id:'new-user'}}});await tick();
 assert.equal(h.state.user.id,'new-user');assert.equal(h.state.loading,false);assert(h.calls.includes('configure:new-user'));
});
test('in-flight login cannot restore a session after another tab deletes/signs out',async()=>{
 const h=harness(),pending=h.actions.login('fixture@example.com','fixture');h.state.token=null;h.dispatch();
 h.posts[0]({data:{token:'late',user:{id:'old-user'}}});const result=await pending;
 assert.equal(result.ok,false);assert.equal(h.state.token,null);assert.equal(h.state.user,null);
});
test('late refresh cannot replace identity established by another tab',async()=>{
 const h=harness(),old=h.actions.refresh();h.state.token='new';h.dispatch();
 h.gets[1].resolve({data:{user:{id:'new-user'}}});await tick();h.gets[0].resolve({data:{user:{id:'old-user'}}});await old;
 assert.equal(h.state.user.id,'new-user');assert(!h.calls.includes('configure:old-user'));
});
test('storage clear invalidates the account; unrelated, foreign and no-op changes do not',()=>{
 const h=harness();for(const extra of [{key:'theme'},{storageArea:{}},{newValue:'old'}])h.dispatch(extra);
 assert.equal(h.authAttempt.current,0);assert.equal(h.state.user.id,'old-user');
 h.state.token=null;h.dispatch({key:null});assert.equal(h.state.user,null);
});
test('queued storage event refreshes actual current token and cleanup removes listener',async()=>{
 const h=harness();h.state.token='latest';h.dispatch({newValue:'stale-event-token'});
 h.gets[0].resolve({data:{user:{id:'latest-user'}}});await tick();assert.equal(h.state.user.id,'latest-user');
 h.cleanup();h.state.token=null;h.dispatch();assert.equal(h.state.user.id,'latest-user');
});

test('recovery gets only the verified account/token pair, including before a storage event',async()=>{
 const h=harness();assert.equal(h.actions.getVerifiedBattleSession('old-user'),null);
 const pending=h.actions.refresh();h.gets[0].resolve({data:{user:{id:'old-user'}}});await pending;
 const original=h.actions.getVerifiedBattleSession('old-user');assert(original);
 assert.equal(h.actions.getVerifiedBattleSession('other-user'),null);
 h.state.token='new';assert.equal(h.actions.getVerifiedBattleSession('old-user'),null);
 h.dispatch();assert.equal(h.actions.getVerifiedBattleSession('old-user'),null);
 h.gets[1].resolve({data:{user:{id:'new-user'}}});await tick();
 const next=h.actions.getVerifiedBattleSession('new-user');assert(next);assert.notEqual(next,original);
});
test('recovery generation changes even when a login returns the same token and account',async()=>{
 const h=harness(),first=h.actions.login('fixture@example.com','fixture');
 h.posts[0]({data:{token:'same',user:{id:'same-user'}}});await first;
 const session=h.actions.getVerifiedBattleSession('same-user');assert(session);
 const second=h.actions.login('fixture@example.com','fixture');
 h.posts[1]({data:{token:'same',user:{id:'same-user'}}});await second;
 assert.notEqual(h.actions.getVerifiedBattleSession('same-user'),session);
});
test('pending deletion never exposes a recovery session after refresh or login',async()=>{
 const h=harness(),refreshing=h.actions.refresh();
 h.gets[0].resolve({data:{user:{id:'old-user',account_deletion_pending:true}}});await refreshing;
 assert.equal(h.actions.getVerifiedBattleSession('old-user'),null);
 const login=h.actions.login('fixture@example.com','fixture');
 h.posts[0]({data:{token:'pending',user:{id:'pending-user',account_deletion_pending:true}}});await login;
 assert.equal(h.actions.getVerifiedBattleSession('pending-user'),null);
});

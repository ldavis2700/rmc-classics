import test from 'node:test';
import assert from 'node:assert/strict';
import { persistedBattleRequest as allocateBattleRequest } from '../frontend/src/lib/battleCreateRequest.mjs';
const persistedBattleRequest = (storage, locks, account, newId) => allocateBattleRequest(storage, locks, account, newId, () => {});
const id='abcdef00-0000-4000-8000-000000000001', other='abcdef00-0000-4000-8000-000000000002';
function fixture(){const data=new Map();let chain=Promise.resolve();return {data,
 storage:{getItem:key=>data.get(key)??null,setItem:(key,value)=>data.set(key,value)},
 locks:{request:(key,options,fn)=>{assert.equal(options.mode,'exclusive');const result=chain.then(fn);chain=result.catch(()=>{});return result;}}};}
test('concurrent/restarted creates reuse one saved identity',async()=>{
 const f=fixture();let allocations=0;const allocate=()=>{allocations++;return id;};
 const results=await Promise.all(Array.from({length:8},()=>persistedBattleRequest(f.storage,f.locks,'owner',allocate)));
 assert.deepEqual(new Set(results),new Set([id]));assert.equal(allocations,1);
 assert.equal(await persistedBattleRequest(f.storage,f.locks,'owner',()=>other),id);
});
test('accounts cannot reuse one another’s pending requests',async()=>{
 const f=fixture();assert.equal(await persistedBattleRequest(f.storage,f.locks,'first',()=>id),id);
 assert.equal(await persistedBattleRequest(f.storage,f.locks,'second',()=>other),other);assert.equal(f.data.size,2);
});
for(const failure of ['read','write','readback','lock','corrupt','uuid']) test(`fails closed on ${failure}`,async()=>{
 const f=fixture();
 if(failure==='read')f.storage.getItem=()=>{throw Error('unavailable');};
 if(failure==='write')f.storage.setItem=()=>{throw Error('quota');};
 if(failure==='readback')f.storage.setItem=()=>{};
 if(failure==='lock')f.locks.request=()=>Promise.reject(Error('locked'));
 if(failure==='corrupt')f.data.set('rmc.battle-create.v1.owner','broken');
 await assert.rejects(persistedBattleRequest(f.storage,f.locks,'owner',()=>failure==='uuid'?'bad':id));
 if(failure==='corrupt')assert.equal(f.data.get('rmc.battle-create.v1.owner'),'broken');
});

import { retireBattleRequest } from '../frontend/src/lib/battleCreateRequest.mjs';
for(const outcome of ['retirable','pending','unavailable','changed','remove_failure','readback_failure']) test(`retirement ${outcome} preserves identity unless completion is proven`,async()=>{
 const f=fixture();const key='rmc.battle-create.v1.owner';f.data.set(key,id);
 f.storage.removeItem=k=>{if(outcome==='remove_failure')throw Error('quota');if(outcome!=='readback_failure')f.data.delete(k);};
 const client={requestStatus:async request=>{
   assert.equal(request,id);
   if(outcome==='unavailable')throw Error('network');
   if(outcome==='changed')f.data.set(key,other);
   return {status:outcome==='pending'?'pending':'retirable'};
 }};
 if(outcome==='retirable'){
   await retireBattleRequest(f.storage,f.locks,'owner',client);
   assert.equal(f.data.has(key),false);
   assert.equal(await persistedBattleRequest(f.storage,f.locks,'owner',()=>other),other);
 }else{
   await assert.rejects(retireBattleRequest(f.storage,f.locks,'owner',client));
   assert.equal(f.data.get(key),outcome==='changed'?other:id);
 }
});

import { clearDeletedBattleRequest } from '../frontend/src/lib/battleCreateRequest.mjs';
for(const proof of [null,{},'<html>',[],{deleted:false},{deleted:'true'},{ok:true}]) test('unconfirmed deletion never clears local battle identity: '+JSON.stringify(proof),async()=>{
 const f=fixture(),key='rmc.battle-create.v1.owner';f.data.set(key,id);f.storage.removeItem=k=>f.data.delete(k);
 await assert.rejects(clearDeletedBattleRequest(f.storage,f.locks,'owner',proof));assert.equal(f.data.get(key),id);
});
test('confirmed deletion clears only the original account and cleanup retries are idempotent',async()=>{
 const f=fixture();f.storage.removeItem=k=>f.data.delete(k);
 f.data.set('rmc.battle-create.v1.deleted%2Fowner','corrupt');f.data.set('rmc.battle-create.v1.other',other);f.data.set('rmc_token','new-session');
 await clearDeletedBattleRequest(f.storage,f.locks,'deleted/owner',{deleted:true});
 await clearDeletedBattleRequest(f.storage,f.locks,'deleted/owner',{deleted:true});
 assert.deepEqual([...f.data],[['rmc.battle-create.v1.other',other],['rmc_token','new-session']]);
});
test('deletion cleanup waits for an earlier allocation under the same exclusive lock',async()=>{
 const f=fixture();f.storage.removeItem=k=>f.data.delete(k);
 const allocation=persistedBattleRequest(f.storage,f.locks,'owner',()=>id);
 const cleanup=clearDeletedBattleRequest(f.storage,f.locks,'owner',{deleted:true});
 assert.equal(await allocation,id);await cleanup;assert.equal(f.data.size,0);
});
for(const failure of ['lock','remove','readback'])test('deletion cleanup reports '+failure+' failure for local-only retry',async()=>{
 const f=fixture(),key='rmc.battle-create.v1.owner';f.data.set(key,id);
 f.storage.removeItem=k=>{if(failure==='remove')throw Error('blocked');if(failure!=='readback')f.data.delete(k);};
 if(failure==='lock')f.locks.request=()=>Promise.reject(Error('blocked'));
 await assert.rejects(clearDeletedBattleRequest(f.storage,f.locks,'owner',{deleted:true}));assert.equal(f.data.get(key),id);
});

test('queued allocation cannot recreate a key after confirmed deletion invalidates its session',async()=>{
 const f=fixture(),key='rmc.battle-create.v1.owner';f.storage.removeItem=k=>f.data.delete(k);
 let valid=true,generated=0;
 const cleanup=clearDeletedBattleRequest(f.storage,f.locks,'owner',{deleted:true});
 const allocation=allocateBattleRequest(f.storage,f.locks,'owner',()=>{generated++;return id;},()=>{if(!valid)throw Error('changed');});
 valid=false;await cleanup;await assert.rejects(allocation,/changed/);
 assert.equal(generated,0);assert.equal(f.data.has(key),false);
});
test('stale session cannot recover an existing identity or enter the allocation lock',async()=>{
 const f=fixture();f.data.set('rmc.battle-create.v1.owner',id);let locks=0;
 f.locks.request=()=>{locks++;};
 await assert.rejects(allocateBattleRequest(f.storage,f.locks,'owner',()=>other,()=>{throw Error('changed');}),/changed/);
 assert.equal(locks,0);assert.equal(f.data.size,1);
});

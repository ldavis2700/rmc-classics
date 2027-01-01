import test from 'node:test';
import assert from 'node:assert/strict';
import { battleRecoveryClient } from '../frontend/src/lib/battleRecovery.mjs';
const id = 'abcdef00-0000-4000-8000-000000000001';
function fixture() {
  let session = 'login-1', response = { status: 'waiting', room_id: 'ABC123' };
  const calls = [];
  const api = { async post(...args) { calls.push(args); return { data: response }; }, async get(...args) { calls.push(args); return { data: response }; } };
  return { api, calls, client: battleRecoveryClient(api, () => session), set(value) { response = value; }, session(value) { session = value; } };
}
test('lost create acknowledgment retries exactly the caller-persisted identity', async () => {
  const f = fixture(); let fail = true;
  f.api.post = async (...args) => { f.calls.push(args); if (fail) { fail = false; throw new Error('lost acknowledgment'); } return { data: { status: 'claimed', room_id: 'ABC123' } }; };
  await assert.rejects(f.client.create(id), /lost acknowledgment/);
  assert.equal(f.calls.length, 1);
  assert.deepEqual(await f.client.create(id), { status: 'claimed', room_id: 'ABC123' });
  assert.deepEqual(f.calls[0], f.calls[1]);
});
test('double taps coalesce; conflicting moves never queue or rebase', async () => {
  const f = fixture(); let resolve;
  f.api.post = (...args) => { f.calls.push(args); return new Promise(r => { resolve = r; }); };
  const a = f.client.move('abc123', 4, 2), b = f.client.move('ABC123', 4, 2);
  await assert.rejects(f.client.move('ABC123', 4, 3), /pending/);
  assert.equal(f.calls.length, 1);
  resolve({ data: { status: 'persisted' } });
  assert.deepEqual(await a, await b);
  assert.deepEqual(f.calls[0], ['/battle/recovery/ABC123/moves', { revision: 4, col: 2 }]);
});
for (const change of ['logout', 'relogin', 'dispose']) test(`late response discarded after ${change}`, async () => {
  const f = fixture(); let resolve;
  f.api.get = () => new Promise(r => { resolve = r; });
  const request = f.client.waiting('ABC123'); await Promise.resolve();
  change === 'dispose' ? f.client.dispose() : f.session(change === 'logout' ? null : 'login-2');
  resolve({ data: { status: 'waiting', room_id: 'ABC123' } });
  await assert.rejects(request, /session changed/);
  await assert.rejects(f.client.create(id), /session changed/);
});
test('all endpoint contracts strip private fields and never infer consent', async () => {
  const f = fixture();
  for (const [method, state, suffix] of [['join','admitted','join'],['cancel','cancelled','cancel'],['complete','resolved','complete'],['rematch','waiting','rematch'],['rematch','admitted','rematch']]) {
    f.set({ status: state, room_id: 'ABC123', completion_id: id, host_id: 'private' });
    const result = await f.client[method](' abc123 ');
    assert.deepEqual(result, ['join'].includes(method) || state === 'admitted' ? {status:state,room_id:'ABC123'} : {status:state});
    assert.deepEqual(f.calls.at(-1), [`/battle/recovery/ABC123/${suffix}`, {}]);
  }
});
test('HTML fallback and malformed success are rejected', async () => {
  const f = fixture();
  for (const data of ['<html>shell</html>', null, {}, {status:'admitted'}, {status:'admitted',room_id:'../other'}]) {
    f.set(data); await assert.rejects(f.client.join('ABC123'), /Invalid battle response/);
  }
});
test('invalid client inputs never reach network', async () => {
  const f = fixture();
  for (const args of [['../foo',0,1],['ABC123',true,1],['ABC123',42,1],['ABC123',0,1.5]]) await assert.rejects(f.client.move(...args));
  await assert.rejects(f.client.create('new-id'));
  assert.equal(f.calls.length, 0);
});
test('read returns role-based private-safe board and validates shape', async () => {
  const f = fixture(), board = Array.from({length:6}, () => Array(7).fill(0));
  f.set({status:'available',room_id:'ABC123',role:'host',state:{board,revision:0,status:'playing',turn:'host',winner:null,secret:'hidden'}});
  const result = await f.client.read('ABC123');
  assert.equal(result.state.secret, undefined);
  result.state.board[0][0] = 1; assert.equal(board[0][0], 0);
  f.set({...result,state:{...result.state,board:[[0]]}});
  await assert.rejects(f.client.read('ABC123'), /Invalid battle response/);
});
test('server conflict propagates once without legacy fallback', async () => {
  const f = fixture(); const error = Object.assign(new Error('conflict'),{response:{status:409}});
  f.api.post = async (...args) => { f.calls.push(args); throw error; };
  await assert.rejects(f.client.move('ABC123',1,2), e => e === error);
  assert.equal(f.calls.length, 1);
});
test('responses for another room cannot replace the requested room', async () => {
  const f = fixture();
  f.set({status:'admitted',room_id:'DEF456'});
  await assert.rejects(f.client.join('ABC123'), /room changed/);
  f.set({status:'waiting',room_id:'DEF456'});
  await assert.rejects(f.client.waiting('ABC123'), /room changed/);
});
test('request retirement proof is strict and private',async()=>{
 const f=fixture();f.set({status:'retirable',completion_id:id});
 assert.deepEqual(await f.client.requestStatus(id),{status:'retirable'});
 assert.deepEqual(f.calls.at(-1),['/battle/recovery/requests/'+id]);
 f.set({status:'missing'});await assert.rejects(f.client.requestStatus(id),/Invalid battle response/);
 await assert.rejects(f.client.requestStatus('../bad'));
});

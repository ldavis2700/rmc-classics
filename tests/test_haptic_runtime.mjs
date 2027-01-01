import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { test } from 'node:test';

const source = await readFile(new URL('../frontend/src/lib/native.js', import.meta.url), 'utf8');
// Execute the actual wrapper with only the plugin import and platform boundary
// simulated. This is not physical-device or installed-plugin acceptance.
function fixture({ native = true, navigator, plugin, importError } = {}) {
  let loads = 0;
  const loadHaptics = async () => {
    loads++;
    if (importError) throw importError;
    return { Haptics: plugin, ImpactStyle: { Light:'LIGHT', Medium:'MEDIUM', Heavy:'HEAVY' },
      NotificationType: { Success:'SUCCESS', Warning:'WARNING', Error:'ERROR' } };
  };
  const code = source.replaceAll('export ', '').replace('import("@capacitor/haptics")', 'loadHaptics()');
  const api = new Function('window','navigator','loadHaptics',code+'; return { haptic };')(
    { Capacitor:{isNativePlatform:()=>native} },navigator,loadHaptics);
  return {...api, loads:()=>loads};
}

for (const style of ['light','medium','heavy','success','warning','error']) {
  test('native '+style+' rejection is contained without web fallback', async () => {
    const calls=[];
    const reject = async data=>{calls.push(data);throw Error('Haptics unavailable');};
    const f=fixture({plugin:{impact:reject,notification:reject},
      navigator:{vibrate:()=>assert.fail('Do not retry native effects through web')}});
    await assert.doesNotReject(()=>f.haptic(style));
    assert.equal(calls.length,1);
  });
}
test('successful styles forward the exact native effect once',async()=>{
  const calls=[];
  const f=fixture({plugin:{impact:async data=>calls.push(['impact',data]),
    notification:async data=>calls.push(['notification',data])}});
  for(const style of ['light','medium','heavy','success','warning','error','unknown'])await f.haptic(style);
  assert.deepEqual(calls,[
    ['impact',{style:'LIGHT'}],['impact',{style:'MEDIUM'}],['impact',{style:'HEAVY'}],
    ['notification',{type:'SUCCESS'}],['notification',{type:'WARNING'}],['notification',{type:'ERROR'}],
    ['impact',{style:'LIGHT'}],
  ]);
});
test('native completion remains pending until plugin settles',async()=>{
  let finish;
  const f=fixture({plugin:{impact:()=>new Promise(resolve=>{finish=resolve;})}});
  let done=false;const result=f.haptic().then(()=>{done=true;});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(done,false);finish();await result;assert.equal(done,true);
});
test('missing native plugin and synchronous plugin errors are harmless',async()=>{
  for(const f of [fixture({importError:Error('Missing')}),fixture({plugin:{impact(){throw Error('Unavailable');}}})])
    await assert.doesNotReject(()=>f.haptic());
});
test('web vibration preserves timing and never imports native plugins',async()=>{
  const calls=[];const f=fixture({native:false,navigator:{vibrate:ms=>{calls.push(ms);return false;}}});
  for(const style of ['light','medium','heavy','success'])await f.haptic(style);
  assert.deepEqual(calls,[8,15,25,8]);assert.equal(f.loads(),0);
});
test('blocked or absent web vibration does not reject',async()=>{
  const blocked={get vibrate(){throw Error('Restricted');}};
  for(const navigator of [undefined,{},blocked,{vibrate(){throw Error('Denied');}}]){
    const f=fixture({native:false,navigator});
    await assert.doesNotReject(()=>f.haptic());assert.equal(f.loads(),0);
  }
});
test('a later haptic request can succeed after a transient plugin rejection',async()=>{
  let calls=0;
  const f=fixture({plugin:{impact:async()=>{if(++calls===1)throw Error('Temporary');}}});
  await assert.doesNotReject(()=>f.haptic());await f.haptic();assert.equal(calls,2);
});

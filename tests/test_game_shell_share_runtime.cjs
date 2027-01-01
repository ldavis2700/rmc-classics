const {test}=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../frontend/src/components/rmc/GameShell.jsx'),'utf8');
const start=source.indexOf('export default function GameShell('),end=source.indexOf('\n  return (',start);
assert(start>=0&&end>start);
// Execute actual component callbacks; deferred platform calls never send shares.
function harness(){
 const slots=[],effects=[],requests=[],events=[];let cursor=0,ec=0,mounted=true,writes=0,pathname='/play/memory';
 const run=vm.runInNewContext('('+source.slice(start,end).replace('export default ','')+';return {shareGame,pending:typeof pending!=="undefined"?pending:false};})',{
 useState:v=>{const i=cursor++;if(!(i in slots))slots[i]=v;return[slots[i],n=>{if(!mounted)writes++;slots[i]=n;}];},
 useRef:v=>{const i=cursor++;return slots[i]||(slots[i]={current:v});},
 useEffect:(fn,deps)=>{const i=ec++,old=effects[i];if(!old||deps.some((v,j)=>!Object.is(v,old.deps[j]))){old?.dispose?.();effects[i]={deps,dispose:fn()};}},
 useLocation:()=>({pathname}),sfx:{click(){}},publicGameShareUrl:p=>'https://rmcclassics.com'+p+'?ref=player-share',
 share:payload=>new Promise((resolve,reject)=>requests.push({payload,resolve,reject})),
 trackEvent:(...args)=>events.push(['analytics',...args]),
 toast:{success:m=>events.push(['success',m]),error:m=>events.push(['error',m])}
 });
 let title='Memory Match';
 return{requests,events,get writes(){return writes;},render(next={}){pathname=next.pathname||pathname;title=next.title||title;cursor=ec=0;return run({title});},unmount(){effects.forEach(e=>e.dispose?.());mounted=false;}};
}
test('repeated same-event clicks dispatch once and wait for completion',async()=>{
 const h=harness(),ui=h.render(),p=ui.shareGame();ui.shareGame();assert.equal(h.requests.length,1);assert.equal(h.render().pending,true);assert.deepEqual(h.events,[]);
 assert.deepEqual(JSON.parse(JSON.stringify(h.requests[0].payload)),{title:'Memory Match Online | RMC CLASSICS',text:'Play Memory Match online at RMC CLASSICS.',url:'https://rmcclassics.com/play/memory?ref=player-share',dialogTitle:'Share Memory Match'});
 h.requests[0].resolve(true);await p;assert.equal(h.render().pending,false);assert.equal(h.events.filter(e=>e[0]==='analytics').length,1);assert.equal(h.events[0][2].game_id,'memory');assert.equal(h.events[1][0],'success');
});
for(const result of [true,false,null,'reject'])test('navigation suppresses old completion: '+result,async()=>{
 const h=harness(),p=h.render().shareGame();h.render({pathname:'/play/spades',title:'Spades'}).shareGame();assert.equal(h.requests.length,1);
 if(result==='reject')h.requests[0].reject(Error('private detail'));else h.requests[0].resolve(result);
 await p;assert.deepEqual(h.events,[]);assert.equal(h.render().pending,false);
 const retry=h.render().shareGame();assert.equal(h.requests[1].payload.url,'https://rmcclassics.com/play/spades?ref=player-share');h.requests[1].resolve(null);await retry;
});
test('cancellation is silent and permits retry',async()=>{
 const h=harness(),p=h.render().shareGame();h.requests[0].resolve(null);await p;assert.deepEqual(h.events,[]);assert.equal(h.render().pending,false);
 const q=h.render().shareGame();h.requests[1].resolve(false);await q;assert.equal(h.events.length,1);assert.equal(h.events[0][0],'error');
});
test('rejection is handled generically and permits retry',async()=>{
 const h=harness(),p=h.render().shareGame();h.requests[0].reject(Error('private detail'));await p;assert.equal(h.render().pending,false);assert.equal(h.events.length,1);assert.equal(h.events[0][0],'error');assert.ok(!h.events[0][1].includes('private detail'));
 const q=h.render().shareGame();h.requests[1].resolve(null);await q;
});
for(const result of [true,false,'reject'])test('unmount suppresses feedback and state writes: '+result,async()=>{
 const h=harness(),p=h.render().shareGame();h.unmount();if(result==='reject')h.requests[0].reject(Error('private'));else h.requests[0].resolve(result);await p;assert.deepEqual(h.events,[]);assert.equal(h.writes,0);
});
test('same-game rerender preserves pending action',async()=>{
 const h=harness(),p=h.render().shareGame();h.render();h.requests[0].resolve(true);await p;assert.equal(h.events.length,2);assert.equal(h.render().pending,false);
});

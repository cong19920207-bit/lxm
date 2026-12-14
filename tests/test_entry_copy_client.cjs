const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const lib = import('../frontend/static/js/app/entry-copy.js');
const day = 86400000;
function browser() {
  const data = new Map();
  const requests = [];
  return {localStorage:{getItem:key=>data.get(key) ?? null, setItem:(k,v)=>data.set(k,v), clear:()=>data.clear()},
    fetch:(url,options) => {
      const request = Promise.withResolvers();
      requests.push({...request, url, options});
      return request.promise;
    }, requests, data};
}
const response = groups => ({ok:true, json:async()=>({code:0, data:{groups}})});
const off = {ok:false};
const first = {id:'A', first_text:'原句。', second_text:'原版！'};

test('auto opening uses the local day and the last actual start, inclusive at three hours', async () => {
  const {autoEntryDue,entryRound}=await lib;
  const host=browser(), key='lxm_entry_last_played_at_v2';
  const at=(day,hour,minute=0)=>new Date(2026,0,day,hour,minute).getTime();
  const now=at(1,9);
  assert(autoEntryDue(host,now));
  const start=entryRound(host,()=>0,()=>now);
  assert(!start([],()=>true));
  assert(!start([first],()=>false));
  assert.equal(host.localStorage.getItem(key),null);
  assert(start([first],()=>true));
  assert.equal(JSON.parse(host.localStorage.getItem(key)),now);
  assert(!autoEntryDue(host,at(1,12)-1));
  assert(autoEntryDue(host,at(1,12)));
  assert(entryRound(host,()=>0,()=>at(1,23,59))([first],()=>true));
  assert(autoEntryDue(host,at(2,0)));
  for (const value of ['bad','null','{}','"0"',String(at(1,10))]) {
    host.localStorage.setItem(key,value);
    assert(autoEntryDue(host,now));
  }
  assert.equal(host.requests.length,0);
  Object.defineProperty(host,'localStorage',{get(){throw Error('denied');}});
  assert(autoEntryDue(host,now));
  assert(entryRound(host)([first],()=>true));
});

test('pairs bundled with the build match actual seed UUIDs and pair text', async () => {
  const {fallbackGroups} = await lib;
  const rows = [...fs.readFileSync('alembic/versions/v11a_entry_seed.py','utf8')
    .matchAll(/^    \("([^"]+)", "([^"]+)", "([^"]+)"\),/gm)];
  assert.equal(rows.length,12);
  assert.deepEqual(fallbackGroups,rows.map(([,id,first_text,second_text])=>({id,first_text,second_text})));
});

test('parallel startup, failed fetch, exact TTL, permanent withdrawals, new config', async () => {
  const {entryCatalog,fallbackGroups} = await lib;
  const host=browser(), built=fallbackGroups[2], changed={...built,second_text:'更新。'};
  let time=1000;
  const load=()=>entryCatalog(host,null,()=>time);
  const page=load();
  assert.equal(host.requests[0].url,'/api/app/entry-copy');
  assert.deepEqual(host.requests[0].options,{credentials:'omit',cache:'no-store'});
  assert.deepEqual(page.groups(), fallbackGroups);
  host.requests[0].reject(Error('offline'));
  assert.equal(await page.updated,false);
  const refreshed=load(), inFlight=refreshed.groups()[2];
  host.requests.at(-1).resolve(response([changed,first]));
  assert(await refreshed.updated);
  assert.deepEqual(refreshed.groups(),[changed,first]);
  assert.equal(inFlight.second_text,'好吧，在发呆。');
  for (const age of [day-1,day,day+1]) {
    time=1000+age;
    const cached=load();
    const expected=age<day?[changed,first]:[built];
    assert.deepEqual(cached.groups(),expected);
    host.requests.at(-1).resolve(off);
    assert.equal(await cached.updated,false);
    assert.deepEqual(cached.groups(),expected);
  }
  for (const list of [[first],[]]) {
    const sync=load();
    host.requests.at(-1).resolve(response(list));
    assert(await sync.updated);
    assert.deepEqual(sync.groups(),list);
    time+=day+1;
    const expired=load();
    host.requests.at(-1).resolve(off);
    assert.equal(await expired.updated,false);
    assert.deepEqual(expired.groups(),[]);
  }
  const reopened=load();
  assert.deepEqual(reopened.groups(),[]);
  host.requests.at(-1).resolve(response([built]));
  assert(await reopened.updated);
  assert.deepEqual(reopened.groups(),[built]);
});

test('invalid responses do not erase data and older requests cannot revive withdrawals',async()=>{
  const {entryCatalog} = await lib;
  const host=browser();
  const old=entryCatalog(host,null,()=>1), recent=entryCatalog(host,null,()=>2);
  host.requests[1].resolve(response([]));
  await recent.updated;
  host.requests[0].resolve(response([first]));
  await old.updated;
  assert.deepEqual(old.groups(),[]);
  for (const reply of [response(null),response([first,first]),response([{}]),{ok:true,json:()=>({code:11000})}]) {
    const c=entryCatalog(host);
    host.requests.at(-1).resolve(reply);
    assert.equal(await c.updated,false);
    assert.deepEqual(c.groups(),[]);
  }
  Object.defineProperty(host,'localStorage',{get(){throw Error('denied');}});
  const blocked=entryCatalog(host);
  host.requests.at(-1).resolve(response([]));
  assert(await blocked.updated);
  assert.deepEqual(blocked.groups(),[]);
});

test('13 performances with shared storage, cross-round exclusion and one group',async()=>{
  const {entryRound,fallbackGroups}=await lib;
  const host=browser(), ids=[];
  const play = g=>!!ids.push(g.id);
  for(let i=0;i<13;i++) assert(entryRound(host)(fallbackGroups,play));
  assert.deepEqual(ids.slice(0,12).sort(),fallbackGroups.map(g=>g.id).sort());
  assert(ids[12]!==ids[11] && ids.slice(0,12).includes(ids[12]));
  console.log('round / release ordinals', ids.map(id=>fallbackGroups.findIndex(g=>g.id===id)+1));
  for(let i=0;i<2;i++) assert(entryRound(host)([first],play));
  assert.deepEqual(ids.slice(-2),['A','A']);
});

test('no play, interrupted startup, double click, resume, skip, edit, add, withdraw, reload, clear',async()=>{
  const {entryRound}=await lib;
  const host=browser(), other=browser(), played=[];
  const read=h=>JSON.parse(h.localStorage.getItem('lxm_entry_round_v2'));
  const groups=[first,{...first,id:'B'},{...first,id:'C'}];
  const play = g=>!!played.push(g);
  const open=h=>entryRound(h,()=>0);
  open(host);
  assert(!open(host)([],play));
  assert(!open(host)(groups,()=>false));
  assert.equal(read(host),null);
  const start=open(host);
  assert(start(groups,play));
  assert(!start(groups,play));
  assert(!start(groups,play));
  assert.deepEqual(read(host),{used:['A'],last:'A'});
  const edited={...first, second_text:'新版！'};
  const changed=[edited,groups[2],{...first,id:'D'}];
  assert(open(host)(changed,play));
  assert(open(host)(changed,play));
  assert.deepEqual(read(host),{used:['A','C','D'],last:'D'});
  assert(open(host)(changed,play));
  assert.deepEqual(played,[first,groups[2],changed[2],edited]);
  assert.equal(read(other),null);
  assert(open(other)(groups,play));
  host.localStorage.clear();
  assert.equal(read(host),null);
  assert(open(host)(groups,play));
  assert.deepEqual(read(host),{used:['A'],last:'A'});
});

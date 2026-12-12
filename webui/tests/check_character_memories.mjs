// Offline browser regression: Firefox or CHROME_BIN.
import {createServer} from 'node:http';
import {readFile, mkdtemp, realpath, rm} from 'node:fs/promises';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {join, resolve, sep} from 'node:path';
import {tmpdir} from 'node:os';

function mockFetch() {
  const h = window.harness = {rawFetch: window.fetch.bind(window), requests: [], sessions: {}};
  window.fetch = async (url, opts) => {
    if (url === '/api/group/turn') return new Response(new ReadableStream({start(c){h.stream=c}}));
    if (url === '/api/group/memories') {
      const request = JSON.parse(opts.body); h.requests.push(request);
      if (h.fail) return Response.json({error:'Lỗi thử nghiệm'}, {status:400});
      if (h.defer) return new Promise(resolve => { h.release = resolve; });
      return Response.json({memories:[{turn_id:4, actor_id:'npc', text:'<img src=x onerror=alert(1)>',
        source_type:'relay', status:'active', confidence:'reported', belief:'preferred', belief_reason:'trust', retrieval_reason:'keyword', clock:{hour:8,minute:5}},
        ...['recent','subject','semantic','unknown','toString',null].map((reason,i)=>({turn_id:10+i,actor_id:'npc',text:'Lời '+i,retrieval_reason:reason}))],
        agenda:[{turn_id:5,kind:'appointment',text:'Hẹn <img src=x> thư viện',status:'scheduled',due:{day:14,month:12,year:2026,hour:8,minute:0}},
          {turn_id:6,kind:'intention',text:'X'.repeat(400),status:'planned',due:{mode:'day_counter',day:13,hour:9,minute:0}},
          {turn_id:7,kind:'intention',text:'Việc trước đó',status:'past',due:{mode:'day_counter',day:12,hour:8,minute:0}}]});
    }
    if (url === '/api/db/session' && opts?.method === 'POST') {
      const saved=JSON.parse(opts.body);saved.state.simulation_revision++;
      h.sessions[saved.id]=saved;return Response.json({ok:true,simulation_revision:saved.state.simulation_revision});
    }
    if (url.startsWith('/api/db/session?id=')) return Response.json({session:h.sessions[new URL(url, location.href).searchParams.get('id')]});
    if (url.startsWith('/api/db/sessions?')) return Response.json({sessions:[]}, {status:503});
    if (url.startsWith('/api/db/settings?') || url.startsWith('/api/db/lorebooks?')) return new Response(null,{status:503});
    return Response.json({});
  };
}

async function testPage() {
  const h=window.harness, tick=()=>new Promise(r=>setTimeout(r,0));
  const check=(ok,message)=>{if(!ok)throw new Error(message)};
  const fixtureState=(sim)=>({simulation_enabled:sim,simulation_revision:0,clock:{mode:'timeless',hour:8,minute:0},
    entities:{user:{location_id:'room'},npc:{location_id:'room'}},co_mat:['npc'],
    locations:{room:{name:'Room'}},active_channel:{channel_type:'in_person',participants:['user','npc']},
    relationships:{edges:{npc:{user:{is_fallback:true,lock:null,level:50,tag:'quen biết',default:{self:'mình',call:'bạn'}}}}}});
  try {
    pack={name:'Fixture',cast:[{id:'npc',name:'Vy'}],relationships:{edges:{npc:{user:{trust:77}}}}};state=fixtureState(true);history=[];sessionId='first';
    renderState();
    const box=$('characterMemoryBox');
    check(!box.hidden && $('characterMemoryViewer').value==='npc','simulation panel and viewer');
    box.open=true;await tick();await tick();
    check(h.requests.at(-1).session_id==='first' && h.requests.at(-1).viewer==='npc','session and viewer request');
    check(h.requests.at(-1).include_agenda===true,'agenda requested explicitly');
    check($('characterAgendaList').textContent.includes('14/12/2026 08:00') && $('characterAgendaList').textContent.includes('Đã hẹn') &&
      !$('characterAgendaList').querySelector('img'),'agenda date and safe content');
    check($('characterAgendaList').textContent.includes('Dự định · Dự kiến · Ngày 13 09:00') &&
      $('characterAgendaList').textContent.includes('Qua giờ dự kiến · Ngày 12 08:00') &&
      $('characterAgendaList').textContent.includes('X'.repeat(400)),'intention labels, relative day and full text');
    check($('characterMemoryList').textContent.includes('Nghe kể lại') && $('characterMemoryList').textContent.includes('Đang nghiêng về') &&
      $('characterMemoryList').textContent.includes('độ tin cậy nguồn khác nhau') &&
      $('characterMemoryList').textContent.includes('08:05'), 'provenance and time rendered');
    check(!$('characterMemoryList').querySelector('img') && $('characterMemoryList').textContent.includes('<img'), 'content displayed as text');
    const rows=[...$('characterMemoryList').children].map(row=>row.textContent);
    check(rows[0].includes('Truy xuất: Khớp từ khóa') && rows[0].includes('độ tin cậy nguồn khác nhau') &&
      rows[1].includes('Truy xuất: Ký ức gần đây') && rows[2].includes('Truy xuất: Liên quan đến chủ đề') &&
      rows[3].includes('Truy xuất: Tương đồng về nghĩa') && rows.slice(4).every(row=>!row.includes('Truy xuất:')),
      'retrieval reasons are distinct from belief and unknown values are hidden');
    $('characterMemoryQuery').value='mã';$('characterMemorySearch').click();await tick();
    check(h.requests.at(-1).query==='mã','search query submitted');
    const countBeforeReload=h.requests.length;
    state={...state,simulation_revision:1};renderState();await tick();await tick();
    check(h.requests.length===countBeforeReload+1,'same session new revision refreshes once');
    const countBeforeTurn=h.requests.length;
    const turnPromise=turn('Xin chào',null,0);
    for(let i=0;i<20&&!h.stream;i++)await tick();
    const nextState={...structuredClone(state),simulation_revision:2};
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'commit',state:nextState,
      turn:{turn_id:2,speaker:'npc',content:'Chào',channel_type:'in_person',witnesses:['user','npc'],user_witnesses:['user','npc'],user_events:[]},info:{}})+'\n\n'));
    h.stream.close();await turnPromise;await tick();await tick();
    check(h.requests.length===countBeforeTurn+1,'committed turn refreshes once');
    h.fail=true;$('characterMemorySearch').click();await tick();await tick();
    check($('characterMemoryStatus').textContent.includes('Lỗi thử nghiệm') && !$('characterMemoryList').children.length,'error clears stale results');
    check($('characterAgendaStatus').textContent.includes('Không tải được') && !$('characterAgendaList').children.length,'agenda error clears stale results');
    h.fail=false;h.defer=true;$('characterMemorySearch').click();await tick();
    h.sessions.second={id:'second',pack,state:fixtureState(false),history:[]};
    await loadSessionById('second');
    check(box.hidden,'V2 session hides panel');
    h.release(Response.json({memories:[{turn_id:99,actor_id:'npc',text:'STALE',source_type:'direct',status:'active',confidence:'heard'}]}));
    await tick();check(!$('characterMemoryList').textContent.includes('STALE'),'late response ignored after session switch');
    h.defer=false;h.sessions.third={id:'third',pack,state:fixtureState(true),history:[]};
    await loadSessionById('third');await tick();
    check(!box.hidden && h.requests.at(-1).session_id==='third','new simulation refreshes');
    openRelModal('');
    const edgeBefore=JSON.stringify(state.relationships.edges.npc.user), authoredBefore=JSON.stringify(pack.relationships||{});
    const trust=$('relBody').querySelector('[data-source="npc"][data-target="user"] [data-f="trust"]');
    check(trust && trust.placeholder==='50' && trust.value==='77','directed trust input with authored fallback');
    trust.value='87';trust.dispatchEvent(new Event('change'));
    for(let i=0;i<30 && !$('relStatus').textContent.includes('Đã lưu mức tin tưởng');i++)await tick();
    const edgeAfter=structuredClone(state.relationships.edges.npc.user);delete edgeAfter.trust;
    check(JSON.stringify(edgeAfter)===edgeBefore && state.relationships.edges.npc.user.trust===87,'trust leaves relationship and lock intact');
    check(JSON.stringify(pack.relationships||{})===authoredBefore,'trust remains session-specific');
    check(h.sessions.third.state.relationships.edges.npc.user.trust===87,'fallback edge trust saved');
    const expectedRevision=state.simulation_revision;
    await loadSessionById('third');await tick();
    check(state.relationships.edges.npc.user.trust===87 && state.simulation_revision===expectedRevision,'trust survives reload');
    openRelModal('');
    const restored=$('relBody').querySelector('[data-source="npc"][data-target="user"] [data-f="trust"]');
    restored.value='';restored.dispatchEvent(new Event('change'));
    for(let i=0;i<30 && !$('relStatus').textContent.includes('Đã lưu mức tin tưởng');i++)await tick();
    check(restored.value==='77' && !Object.hasOwn(state.relationships.edges.npc.user,'trust'),'clearing trust immediately restores authored fallback');
    check(!Object.hasOwn(h.sessions.third.state.relationships.edges.npc.user,'trust'),'cleared override saved');
    await h.rawFetch('/report',{method:'POST',body:JSON.stringify({passed:['memory lookup, provenance, HTML escaping, errors, session switch and V2']})});
  } catch(e) { await h.rawFetch('/report',{method:'POST',body:JSON.stringify({error:e.message+'\n'+e.stack})}); }
}

const original=await readFile(new URL('../group.html',import.meta.url),'utf8');
const document=original.replace('<script>',`<script>(${mockFetch})()</script><script>`).replace('</body>',`<script>(${testPage})()</script></body>`);
const profile=await mkdtemp(join(tmpdir(),'rplab-memory-browser-'));
const resolvedTemp=resolve(await realpath(tmpdir())), resolvedProfile=resolve(await realpath(profile));
if(!resolvedProfile.startsWith(resolvedTemp+sep))throw new Error('Profile is outside the temporary directory');
let receive;const report=new Promise(resolve=>{receive=resolve});
const server=createServer(async(req,res)=>{
  if(req.url==='/report'&&req.method==='POST'){const chunks=[];for await(const chunk of req)chunks.push(chunk);receive(JSON.parse(Buffer.concat(chunks)));res.writeHead(204).end()}
  else if(req.url==='/')res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'}).end(document);
  else res.writeHead(404).end();
});
server.listen(0,'127.0.0.1');await once(server,'listening');
const address=`http://127.0.0.1:${server.address().port}/`, chrome=process.env.CHROME_BIN;
const browser=chrome||process.env.FIREFOX_BIN||'firefox';
const args=chrome?['--headless=new','--disable-background-networking','--disable-gpu','--disable-extensions','--no-first-run','--no-default-browser-check',`--user-data-dir=${profile}`,address]:['--headless','--no-remote','--profile',profile,address];
const child=spawn(browser,args,{stdio:'ignore'}), childExit=once(child,'exit');let timer;
try{
  const result=await Promise.race([report,childExit.then(([code])=>({error:`Browser exited: ${code}`})),new Promise(r=>{timer=setTimeout(()=>r({error:'Timed out waiting for browser'}),12000)})]);
  console.log(JSON.stringify(result,null,2));if(result.error)process.exitCode=1;
}finally{
  clearTimeout(timer);server.close();if(child.exitCode===null)child.kill();await childExit;
  if(resolve(await realpath(profile))!==resolvedProfile||!resolvedProfile.startsWith(resolvedTemp+sep))throw new Error('Refusing to remove profile outside temporary directory');
  await rm(resolvedProfile,{recursive:true,force:true});
}

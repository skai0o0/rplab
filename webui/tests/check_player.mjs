// Offline Player browser regression using only mocked projections.
import { createServer } from 'node:http';
import { readFile, mkdtemp, realpath, rm } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { join, resolve, sep } from 'node:path';
import { tmpdir } from 'node:os';

function mockFetch() {
  const h=window.harness={rawFetch:window.fetch.bind(window),requests:[],fail:false};
  Object.defineProperty(crypto,'randomUUID',{value:undefined});
  window.fetch=async(url,opts)=>{
    if(url!=='/api/group/player') throw Error('unexpected endpoint '+url);
    const req=JSON.parse(opts.body);h.requests.push(req);
    if(h.noReaction) return Response.json({error:'Không còn nhân vật phù hợp để tiếp diễn.',error_kind:'no_reaction'},{status:409});
    if(h.fail) return Response.json({error:'Không thể hoàn tất lượt chơi.'},{status:409});
    return Response.json({session_id:'fixture',title:'Ván thử',simulation_revision:req.action==='view'?4:5,
      clock:{mode:'day_counter',day:1,hour:8,minute:15},location:'Sân trường',participants:['Vy'],
      history:[{speaker:'Vy',content:'<img src=x> Chào bạn'}],observations:['Một người vẫy tay.']});
  };
}
async function testPage() {
  const h=window.harness,tick=()=>new Promise(r=>setTimeout(r,0));
  const check=(value,message)=>{if(!value)throw Error(message)};
  try {
    for(let i=0;i<30 && !h.requests.length;i++) await tick();
    await tick();
    check(h.requests[0].action==='view' && h.requests[0].session_id==='fixture','load projection');
    check(document.getElementById('place').textContent==='Sân trường' &&
      document.getElementById('people').textContent.includes('Vy'), 'visible scene');
    check(document.getElementById('title').textContent.includes('Player'), 'Player role visible');
    check(!document.querySelector('#history img') && document.querySelector('#history').textContent.includes('<img'), 'escape player content');
    check(document.getElementById('director').getAttribute('href')==='/group?session_id=fixture','return to same session');
    const input=document.getElementById('input');input.value='  Xin chào  ';
    h.fail=true;document.getElementById('composer').requestSubmit();await tick();await tick();
    const first=h.requests.at(-1);
    check(first.action==='turn' && first.user_msg==='Xin chào' && first.simulation_revision===4 &&
      first.request_id.length===32,'turn and LAN request ID fallback');
    check(input.value==='  Xin chào  ' && document.getElementById('status').textContent.includes('Không thể'), 'failure keeps input');
    h.fail=false;input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true}));await tick();await tick();
    check(h.requests.at(-1).request_id===first.request_id && input.value==='', 'retry reuses ID and clears trimmed input');
    document.getElementById('continue').click();await tick();await tick();
    check(h.requests.at(-1).user_msg==='' && h.requests.at(-1).simulation_revision===5, 'continue uses updated revision');
    const beforeNoReaction=document.querySelector('#history').textContent;
    h.noReaction=true;document.getElementById('continue').click();await tick();await tick();
    check(document.getElementById('status').textContent.includes('Không còn nhân vật phù hợp') &&
      document.querySelector('#history').textContent===beforeNoReaction, 'no reaction shown without a fake turn');
    h.noReaction=false;
    const count=h.requests.length;
    input.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',shiftKey:true,bubbles:true,cancelable:true}));await tick();
    check(h.requests.length===count, 'Shift Enter does not send');
    window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));await tick();await tick();
    check(h.requests.length===count+1 && h.requests.at(-1).action==='view','bfcache restores fresh projection');
    await h.rawFetch('/report',{method:'POST',body:JSON.stringify({passed:['projection, escaping, failed retry, LAN ID, continue, return']})});
  } catch(error) {await h.rawFetch('/report',{method:'POST',body:JSON.stringify({error:error.message+'\n'+error.stack})});}
}
const original=await readFile(new URL('../player.html',import.meta.url),'utf8');
const document=original.replace('<script>',`<script>(${mockFetch})()</script><script>`).replace('</body>',`<script>(${testPage})()</script></body>`);
const profile=await mkdtemp(join(tmpdir(),'rplab-player-browser-'));
const temp=resolve(await realpath(tmpdir())),resolved=resolve(await realpath(profile));
if(!resolved.startsWith(temp+sep)) throw Error('Profile outside temporary directory');
let receive;
const report=new Promise(resolve=>{receive=resolve});
const server=createServer(async(req,res)=>{
  if(req.url==='/report' && req.method==='POST') {const chunks=[];for await(const c of req) chunks.push(c);receive(JSON.parse(Buffer.concat(chunks)));res.writeHead(204).end();}
  else if(req.url.startsWith('/player')) res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'}).end(document);
  else res.writeHead(404).end();
});
server.listen(0,'127.0.0.1');await once(server,'listening');
const address=`http://127.0.0.1:${server.address().port}/player?session_id=fixture`;
const chrome=process.env.CHROME_BIN,browser=chrome || process.env.FIREFOX_BIN || 'firefox';
const args=chrome?['--headless=new','--disable-background-networking','--disable-gpu','--disable-extensions','--no-first-run','--no-default-browser-check',`--user-data-dir=${profile}`,address]:['--headless','--no-remote','--profile',profile,address];
const child=spawn(browser,args,{stdio:'ignore'}),childExit=once(child,'exit');let timer;
try {
  const result=await Promise.race([report,childExit.then(([code])=>({error:`Browser exited: ${code}`})),new Promise(r=>{timer=setTimeout(()=>r({error:'Timed out'}),12000)})]);
  console.log(JSON.stringify(result,null,2));if(result.error) process.exitCode=1;
} finally {
  clearTimeout(timer);server.close();if(child.exitCode===null) child.kill();await childExit;
  if(resolve(await realpath(profile))!==resolved || !resolved.startsWith(temp+sep)) throw Error('Unsafe profile');
  await rm(resolved,{recursive:true,force:true});
}

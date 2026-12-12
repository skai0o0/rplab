// Offline blind-scoring browser regression with synthetic exports.
import {createServer} from 'node:http';
import {readFile,mkdtemp,realpath,rm} from 'node:fs/promises';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {join,resolve,sep} from 'node:path';
import {tmpdir} from 'node:os';
function mockFetch(){
  const h=window.harness={rawFetch:window.fetch.bind(window),calls:[]};
  window.fetch=async url=>{
    h.calls.push(url);
    if(url!=='/api/group/quality-scenes')throw Error('unexpected network');
    return Response.json({scenes:Array.from({length:30},(_,i)=>({id:'S'+String(i+1).padStart(2,'0'),title:'Cảnh '+i,setup:'Bối cảnh',prompt:'Lời chơi',check:'Điều cần kiểm tra',
      ...(i===0?{variants:[{prompt:'Chào Ngân',setup:'Bối cảnh biến thể',check:'Kiểm tra biến thể'}]}:{})})),
      criteria:['voice','pronouns','subtext','initiative','pacing','continuity','variety'].map(id=>({id,label:id,hint:'Chọn 1–5'}))});
  };
}
async function testPage(){
  const h=window.harness,tick=()=>new Promise(r=>setTimeout(r,0)),check=(ok,msg)=>{if(!ok)throw Error(msg)};
  try {
    for(let n=0;n<30 && document.querySelectorAll('#scene option').length<32;n++)await tick();
    check(document.querySelectorAll('#scene option').length===32 && document.querySelector('#scene option[value=custom]'),
      'loads 30 scenes and custom');
    const base=[{speaker:'user',content:'Chào Ngân'},
      {speaker:'ngan',speaker_name:'Ngân',content:'<img src=x> Chào cậu',usage:{elapsed_ms:670,first_token_ms:210,cost:0.002},director:{speaker_name:'Ngân',secret:'private debug string'}},
      {speaker:'command',content:'sk-SECRET1234567890',in_context:false},
      {speaker:'anh',content:'Không thuộc lượt trước'},
      {speaker:'user',content:'(OOC: kiểm tra)'},
      {speaker:'anh',content:'Cũng không thuộc lượt trước'},
      {speaker:'user',content:'Kể tiếp nào'},
      {speaker:'anh',speaker_name:'Ánh',reaction_action:'silent'},
      {speaker:'anh',speaker_name:'Ánh',reaction_action:'silent'}];
    const sim=structuredClone(base);sim[1].content='Một lời đáp khác';sim[1].request_budget={cost:0.001,cost_complete:true,elapsed_ms:300,first_token_ms:100};
    function loadFiles(left,right) {
      document.getElementById('loadStatus').textContent='';
      const dt1=new DataTransfer(),dt2=new DataTransfer();
      dt1.items.add(new File([JSON.stringify(left)],'one.json',{type:'application/json'}));
      dt2.items.add(new File([JSON.stringify(right)],'two.json',{type:'application/json'}));
      document.getElementById('file1').files=dt1.files;document.getElementById('file2').files=dt2.files;
      document.getElementById('load').click();
    }
    const v2={state:{},history:base},simulation={state:{simulation_enabled:true},history:sim};
    const wrong=structuredClone(simulation);wrong.history[0].content='Câu khác';
    loadFiles(v2,wrong);for(let i=0;i<50 && !document.getElementById('loadStatus').textContent;i++) await tick();
    check(document.getElementById('loadStatus').textContent.includes('không khớp'),'mismatched input rejected');
    const missing=structuredClone(simulation);missing.history.splice(1,1);
    loadFiles(v2,missing);for(let i=0;i<50 && !document.getElementById('loadStatus').textContent;i++)await tick();
    check(document.getElementById('loadStatus').textContent.includes('thiếu phản hồi'),'incomplete pair rejected');
    loadFiles(v2,simulation);for(let i=0;i<20 && document.getElementById('workspace').hidden;i++) await tick();
    check(!document.getElementById('workspace').hidden && document.getElementById('position').textContent.includes('1 / 2'),'matched pair loaded');
    check(!document.querySelector('#workspace img') && document.getElementById('workspace').textContent.includes('<img'),
      'message displayed safely as text');
    check(!document.getElementById('workspace').textContent.includes('private debug string') &&
      !document.getElementById('workspace').textContent.includes('sk-SECRET') &&
      !document.getElementById('workspace').textContent.includes('không thuộc lượt trước'),'debug, command and orphan response excluded');
    check(document.getElementById('result').textContent==='' && document.getElementById('export').disabled,'source and export hidden before scoring');
    function score(scene) {
      document.getElementById('scene').value=scene;
      for(const select of document.querySelectorAll('.criteria select'))select.value='4';
      document.getElementById('notesA').value='Nhận xét sk-abcdefghijklmnop';
      document.getElementById('save').click();
    }
    document.getElementById('scene').value='S01';document.getElementById('scene').dispatchEvent(new Event('change'));
    check(document.getElementById('sceneInfo').textContent.includes('Bối cảnh biến thể') &&
      document.getElementById('sceneInfo').textContent.includes('Kiểm tra biến thể'), 'scene selection displays matched variant');
    score('S01');document.getElementById('next').click();
    check(document.getElementById('workspace').textContent.includes('Im lặng lặp lại'),'consecutive silent NPC flagged');
    check(document.getElementById('result').textContent==='' && document.getElementById('export').disabled,'source hidden until all pairs');
    score('custom');
    check(!document.getElementById('export').disabled && document.getElementById('result').textContent.includes('V2'),'reveal only after completion');
    document.getElementById('previous').click();
    check(document.getElementById('sceneInfo').textContent.includes('Bối cảnh biến thể'), 'render restores matched variant');
    document.getElementById('next').click();
    check(document.getElementById('result').textContent.includes('V2: điểm trung bình 4.00/5') &&
      document.getElementById('result').textContent.includes('Mô phỏng: điểm trung bình 4.00/5') &&
      document.getElementById('result').textContent.includes('Cặp có im lặng lặp 1'), 'summary appears without CLI');
    const exported=exportResult();
    check(exported.scores.length===2 && exported.scores[0].scene_id==='S01' && exported.scores[1].scene_id==='custom','each pair has chosen scene');
    check(exported.scores[1].metrics.v2.silences===2 && exported.scores[1].metrics.v2.repeated_silence===true,'silent metrics exported');
    check(exported.scores[0].metrics.simulation.cost===0.001 && exported.scores[0].ratings.v2.voice===4,'metrics and mapped ratings');
    check(exported.scores[0].metrics.v2.elapsed_ms===670 && exported.scores[0].metrics.v2.first_token_ms===210,
      'live elapsed and first-token milliseconds exported');
    const chain=metrics({responses:[{silent:true,usage:{elapsed_ms:250}},{silent:false,usage:{elapsed_ms:800,first_token_ms:300}},
      {silent:false,usage:{elapsed_ms:600,first_token_ms:10}}]});
    check(chain.first_token_ms===550,'first token follows preceding silence and first speaking response');
    check(metrics({responses:[{silent:true,usage:{}},{silent:false,usage:{first_token_ms:300}}]}).first_token_ms===null,
      'missing silence duration yields unknown first token');
    check(metrics({responses:[{silent:true,usage:{elapsed_ms:250}}]}).first_token_ms===null,
      'all-silent sequence has no first token');
    const stored=Object.keys(localStorage).filter(k=>k.startsWith('rplab-quality-v1-')).map(k=>localStorage.getItem(k)).join();
    check(!stored.includes('Chào Ngân') && !stored.includes('<img') && !stored.includes('sk-abcdefghijklmnop'),
      'local progress contains no conversation or key');
    check(!JSON.stringify(exported).includes('Chào Ngân') && !JSON.stringify(exported).includes('sk-abcdefghijklmnop'),
      'export excludes conversation and key');
    check(sideMode('A',0)!==sideMode('A',1), 'balanced assignment across pairs');
    document.getElementById('workspace').hidden=true;
    loadFiles(v2,simulation);for(let i=0;i<50 && document.getElementById('workspace').hidden;i++)await tick();
    check(document.getElementById('progress').textContent.includes('2/2') && !document.getElementById('export').disabled,
      'local score progress restores after files reloaded');
    const before=stored;document.getElementById('demo').click();score('S01');
    const after=Object.keys(localStorage).filter(k=>k.startsWith('rplab-quality-v1-')).map(k=>localStorage.getItem(k)).join();
    check(document.getElementById('loadStatus').textContent.includes('Hiền vắng mặt') &&
      document.getElementById('export').disabled && before===after,'demo never saves or exports');
    check(h.calls.length===1 && h.calls[0]==='/api/group/quality-scenes','no chat or admin endpoints called');
    await h.rawFetch('/report',{method:'POST',body:JSON.stringify({passed:['blind scoring, matching, silence, privacy, demo']})});
  }catch(error){await h.rawFetch('/report',{method:'POST',body:JSON.stringify({error:error.message+'\n'+error.stack})});}
}
const source=await readFile(new URL('../quality.html',import.meta.url),'utf8');
const page=source.replace('<script>',`<script>(${mockFetch})()</script><script>`).replace('</body>',`<script>(${testPage})()</script></body>`);
const profile=await mkdtemp(join(tmpdir(),'rplab-quality-browser-'));
const temp=resolve(await realpath(tmpdir())),resolved=resolve(await realpath(profile));
if(!resolved.startsWith(temp+sep))throw Error('Profile outside temporary directory');
let receive;const report=new Promise(resolve=>{receive=resolve});
const server=createServer(async(req,res)=>{
  if(req.url==='/report' && req.method==='POST'){const chunks=[];for await(const chunk of req)chunks.push(chunk);receive(JSON.parse(Buffer.concat(chunks)));res.writeHead(204).end();}
  else if(req.url==='/')res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'}).end(page);else res.writeHead(404).end();
});
server.listen(0,'127.0.0.1');await once(server,'listening');
const address=`http://127.0.0.1:${server.address().port}/`,chrome=process.env.CHROME_BIN,browser=chrome||process.env.FIREFOX_BIN||'firefox';
const args=chrome?['--headless=new','--disable-background-networking','--disable-gpu','--disable-extensions','--no-first-run','--no-default-browser-check',`--user-data-dir=${profile}`,address]:['--headless','--no-remote','--profile',profile,address];
const child=spawn(browser,args,{stdio:'ignore'}),childExit=once(child,'exit');let timer;
try{const result=await Promise.race([report,childExit.then(([code])=>({error:`Browser exited: ${code}`})),new Promise(r=>{timer=setTimeout(()=>r({error:'Timed out'}),12000)})]);
  console.log(JSON.stringify(result,null,2));if(result.error)process.exitCode=1;
}finally{clearTimeout(timer);server.close();if(child.exitCode===null)child.kill();await childExit;
  if(resolve(await realpath(profile))!==resolved || !resolved.startsWith(temp+sep))throw Error('Unsafe profile');
  await rm(resolved,{recursive:true,force:true});}

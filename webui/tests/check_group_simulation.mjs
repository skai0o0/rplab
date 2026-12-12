// Offline UI regression: node webui/tests/check_group_simulation.mjs (Firefox or CHROME_BIN).
import { createServer } from 'node:http';
import { readFile, mkdtemp, realpath, rm } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { join, resolve, sep } from 'node:path';
import { tmpdir } from 'node:os';

function mockFetch() {
  const harness = window.harness = { rawFetch: window.fetch.bind(window), writes: [], sessions: {}, request: null };
  window.fetch = async (url, opts) => {
    if (url === '/api/group/preview') {
      harness.previewRequest = JSON.parse(opts.body);
      return Response.json(harness.preview || {speaker:'npc',speaker_name:'Vy',reaction_action:'silent',
        zones_info:[],messages:[],request_preview:null});
    }
    if (url.startsWith('/api/group/trace?')) {
      return Response.json({output:{reaction_action:'silent'},zones_info:null,requests:{}});
    }
    if (url === '/api/group/timeline') {
      const req=JSON.parse(opts.body);harness.timelineRequests=harness.timelineRequests||[];harness.timelineRequests.push(req);
      const session=harness.sessions[req.session_id];
      if (!session || session.state.simulation_revision!==req.simulation_revision)
        return Response.json({error:'revision conflict'},{status:409});
      const result={checkpoints:[{id:'checkpoint123456',label:'Trước khi chỉnh'}]};
      if(req.action==='preview' || req.action==='apply') result.diff=[{field:'hour',before:8,after:req.changes.hour}];
      if(req.action==='apply') {session.state.clock.hour=req.changes.hour;session.state.simulation_revision++;}
      if(req.action==='branch') {
        harness.sessions.branchFixture=structuredClone(session);harness.sessions.branchFixture.id='branchFixture';
        harness.sessions.branchFixture.title=req.label || 'Nhánh mới';harness.sessions.branchFixture.state.simulation_revision=0;
        result.branch_id='branchFixture';
      }
      if(req.action==='restore') session.state.simulation_revision++;
      return Response.json(result);
    }
    if (url === '/api/group/background') {
      const req=JSON.parse(opts.body);harness.backgroundRequests=harness.backgroundRequests||[];harness.backgroundRequests.push(req);
      const session=harness.sessions[req.session_id];
      if (harness.failBackground || session.state.simulation_revision !== req.simulation_revision)
        return Response.json({error:'revision conflict'}, {status:409});
      const bg=session.state.background ||= {queue:[],log:[]};
      if(req.action==='schedule') bg.queue.push({id:'task-1',actor_id:req.actor_id,location_id:req.location_id,
        due:{mode:'day_counter',day:1,hour:9,minute:0},activity:req.activity,share:req.share,phase:'depart'});
      if(req.action==='cancel') bg.queue=bg.queue.filter(task=>task.id!==req.task_id);
      if(req.action==='advance') {
        session.state.clock={mode:'day_counter',day:1,hour:11,minute:0};
        bg.log.push({id:'event-1',clock:session.state.clock,actor_id:'npc',location_id:'old',
          text:'Tin gửi an toàn <img src=x>',witnesses:['npc']});
      }
      session.state.simulation_revision++;
      return Response.json({state:structuredClone(session.state)});
    }
    if (url === '/api/group/delete-message') {
      const req = JSON.parse(opts.body);
      harness.deleteRequests = harness.deleteRequests || [];
      harness.deleteRequests.push(req);
      if (harness.failDelete) return Response.json({error:'revision conflict'}, {status:409});
      if (harness.deferDelete) await new Promise(resolve => { harness.releaseDelete=resolve; });
      const session = harness.sessions[req.session_id];
      if (session.state.simulation_revision !== req.simulation_revision)
        return Response.json({error:'revision conflict'}, {status:409});
      session.history.splice(req.index, 1);
      session.state.simulation_revision++;
      return Response.json({state:structuredClone(session.state),history:structuredClone(session.history)});
    }
    if (url === '/api/group/edit-message' || url === '/api/group/regenerate-message') {
      const req=JSON.parse(opts.body),kind=url.endsWith('edit-message')?'edit':'regen';
      harness.messageRequests=harness.messageRequests||[];harness.messageRequests.push({kind,...req});
      if (kind==='edit' && harness.failEdit) return Response.json({error:'revision conflict'},{status:409});
      if (kind==='edit' && harness.deferEdit) await new Promise(resolve=>{harness.releaseEdit=resolve;});
      if (kind==='regen' && harness.failRegen) throw Error('mất kết nối');
      if (kind==='regen' && harness.deferRegen) await new Promise(resolve=>{harness.releaseRegen=resolve;});
      const session=harness.sessions[req.session_id];
      if (!session || session.state.simulation_revision!==req.simulation_revision)
        return Response.json({error:'revision conflict'},{status:409});
      if (kind==='edit') session.history[req.index].content=req.content;
      else {session.history=session.history.slice(0,req.index+1);session.history[req.index].content='Phản hồi được tạo lại';}
      session.state.simulation_revision++;
      return Response.json({state:structuredClone(session.state),history:structuredClone(session.history)});
    }
    if (url === '/api/group/turn') {
      harness.turns = (harness.turns || 0) + 1;
      harness.request = JSON.parse(opts.body);
      return new Response(new ReadableStream({ start(c) { harness.stream = c; } }));
    }
    if (url === '/api/db/session' && opts?.method === 'POST') {
      const data = JSON.parse(opts.body); harness.writes.push(structuredClone(data));
      if (harness.failSave) return Response.json({error:'save failed'}, {status:500});
      const old = harness.sessions[data.id];
      const rev = old ? old.state.simulation_revision + 1 : 0;
      if (old && old.state.simulation_revision !== data.state.simulation_revision)
        return Response.json({error:'stale'}, {status:409});
      data.state.simulation_revision = rev; harness.sessions[data.id] = data;
      return Response.json({ok:true, simulation_revision:rev, title:data.title});
    }
    if (url.startsWith('/api/db/session?id=')) {
      const id = new URL(url, location.href).searchParams.get('id');
      return Response.json({session:harness.sessions[id]});
    }
    if (url.startsWith('/api/db/sessions?')) return Response.json({sessions:[]}, {status:503});
    if (url.startsWith('/api/db/settings?') || url.startsWith('/api/db/lorebooks?')) return new Response(null,{status:503});
    return Response.json({});
  };
}


async function testPage() {
  const h=window.harness, tick=()=>new Promise(r=>setTimeout(r,0));
  const check=(x,msg)=>{if(!x)throw new Error(msg)};
  try {
    state={clock:{mode:'timeless',hour:8,minute:0},entities:{user:{location_id:'old'},npc:{location_id:'old'}},
      co_mat:['npc'],locations:{old:{name:'Trạm'},next:{name:'Sân'}},
      active_channel:{channel_type:'in_person',participants:['user','npc']}};
    pack={name:'Fixture',cast:[{id:'npc',name:'Vy'}],state:structuredClone(state)};
    history=[{turn_id:1,speaker:'npc',content:'Trước'}];sessionId='original';
    renderState();render();
    check(!document.querySelector('.reaction-goal'), 'V2 has no reaction controls');
    check(!$('threeRequestMode'), 'V2 has no request limit control');
    check($('backgroundBox').hidden, 'background controls are hidden for V2');
    await $('simulationCopyBtn').onclick();
    const simId=sessionId;
    check(simId.startsWith('sim_') && simId!=='original','copy new session ID');
    check(!$('backgroundBox').hidden && !$('backgroundBox').open, 'background controls are collapsed in simulation');
    check($('threeRequestMode') && !$('threeRequestMode').checked, 'request limit disabled by default');
    check(state.simulation_revision===0 && state.simulation_enabled && history.length===1,'copy state and history');
    check(h.writes.length===1 && h.writes[0].id===simId,'copy saves new ID only');
    state.scene_vibe='awkward';saveAll();await syncSessionToDB(true);
    check(state.simulation_revision===1 && h.writes.length===2,'manual save advances revision');
    const turnPromise=turn('Tôi chào Vy',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    check($('backgroundFields').disabled, 'background controls disabled while sending');
    check(h.request.request_id && h.request.state.simulation_revision===1,'turn carries revision and request ID');
    check(h.request.history.length===1,'turn carries copy history');
    const events=[{kind:'speech',text:'Tôi chào Vy',location_id:'old',clock:{hour:8,minute:0},witnesses:['user','npc'],observers:[]}];
    const committedState={...structuredClone(state),simulation_revision:2};
    const result={turn_id:3,speaker:'npc',content:'Chào bạn',channel_type:'in_person',witnesses:['user','npc'],
      user_witnesses:['user','npc'],user_events:events};
    h.sessions[simId]={...h.sessions[simId],state:committedState,
      history:[...history,{turn_id:2,speaker:'user',content:'Tôi chào Vy',events},result]};
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'commit',state:committedState,turn:result,info:{}})+'\n\n'));
    h.stream.close();await turnPromise;
    check(state.simulation_revision===2 && history[1].events[0].text==='Tôi chào Vy','commit stores events and revision');
    check(!history[2].user_events && h.writes.length===2,'commit does not double-save events or session');
    check(document.querySelector('.msg.user details')?.textContent.includes('Lời nói'),'timeline appears');
    check($('undoBtn').disabled, 'undo disabled for simulation');
    const beforeUndo = JSON.stringify({state, history});
    $('undoBtn').onclick();
    check(JSON.stringify({state, history}) === beforeUndo, 'undo handler preserves simulation revision and history');
    state.entities.user.transit = {from:'old',to:'next'};
    state.entities.npc.location_id = 'old';
    renderState();
    check(state.co_mat.length === 0 && state.active_channel.participants.join() === 'user',
      'travelling user does not share an in-person audience at origin');
    delete state.entities.user.transit;
    state.entities.npc.transit = {from:'old',to:'next'};
    renderState();
    check(state.co_mat.length === 0 && state.active_channel.participants.join() === 'user',
      'travelling NPC does not share an in-person audience at origin');
    state.active_channel = {channel_type:'dm_text',participants:['user','npc']};
    renderState();
    check(state.co_mat.length === 0 && state.active_channel.participants.join() === 'user,npc',
      'presence normalization leaves DM participants unchanged');
    delete state.entities.npc.transit;
    state.active_channel = {channel_type:'in_person',participants:['user','npc']};
    state.entities.user.location_id = 'next';
    state.entities.npc.location_id = 'old';
    state.dia_diem = 'next';
    state.co_mat = [];
    state.active_channel.participants = ['user'];
    renderState();
    document.querySelector('[data-act=toggle][data-cid=npc]').click();
    await syncSessionToDB(true);
    check(state.entities.npc.location_id === 'next' && state.co_mat.includes('npc'),
      'bring NPC to the current location and save');
    check(state.simulation_revision === 3, 'presence edit advances revision');
    const firstRequestId=h.request.request_id;
    const second=turn('Tiếp',null,0);
    for(let i=0;i<20 && h.request.request_id===firstRequestId;i++) await tick();
    const retryId=h.request.request_id;
    check(h.request.history.some(m=>m.events?.length),'next turn sends event history');
    h.stream.error(new Error('offline'));await second;
    h.request=null; h.stream=null;
    const retry=turn('Tiếp',null,0);
    for(let i=0;i<20 && !h.request;i++) await tick();
    check(h.request.request_id===retryId,'ambiguous retry reuses ID');
    h.stream.error(new Error('offline'));await retry;
    await loadSessionById(simId);
    check(state.simulation_revision===3 && history[1].events[0].kind==='speech','reload persists committed events');
    check(state.entities.npc.location_id==='next', 'reload restores changed presence');
    check($('undoBtn').disabled, 'undo remains disabled after reload');
    state.scene_vibe='relaxed'; saveAll();
    h.sessions[simId].state.simulation_revision += 1;
    check(!(await syncSessionToDB(true)), 'stale save is rejected');
    check(state.simulation_revision===3 && simulationDirty, 'stale save preserves unsaved state');
    check($('dbBadge').textContent.includes('Lỗi'), 'stale save shows error');
    simulationDirty = false;
    await loadSessionById(simId);
    let select = document.querySelector('.reaction-goal[data-cid=npc]');
    check(select && select.value === 'auto', 'simulation default goal');
    select.value='verify';select.dispatchEvent(new Event('change'));
    await simulationSave;
    check(h.sessions[simId].state.entities.npc.reaction_goal === 'verify', 'goal saved to simulation session');
    await loadSessionById(simId);
    check(document.querySelector('.reaction-goal').value === 'verify', 'goal survives session reload');
    h.failSave = true;
    window.alert = () => {};
    select = document.querySelector('.reaction-goal'); select.value='observe';select.dispatchEvent(new Event('change'));
    await simulationSave; await tick();
    check(simulationDirty && $('dbBadge').textContent.includes('Lỗi'), 'failed goal save stays dirty and shows error');
    h.failSave = false;
    check(await syncSessionToDB(true), 'failed goal save can retry');
    h.request=null; h.stream=null;
    applyDebugMode(false);
    S.group_mode='single'; S.chain_max=2;
    const silentTurn = turn('Chúng ta cùng chờ.',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    const silentRequest = h.request;
    check(document.querySelector('.reaction-goal').disabled, 'goal control disabled while sending');
    const silentState={...structuredClone(state),simulation_revision:state.simulation_revision+1};
    const silentResult={turn_id:5,speaker:'npc',content:'',reaction_action:'silent',events:[],channel_type:'in_person',witnesses:['user','npc'],
      request_budget:{limit:3,requests:1,roles:{logic:1,decision:0,writer:0},cost:0.01}};
    h.sessions[simId]={...h.sessions[simId],state:silentState,
      history:[...history,{turn_id:4,speaker:'user',content:'Chúng ta cùng chờ.'},silentResult]};
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'director',speaker:'npc',speaker_name:'Vy',reaction_action:'silent',reaction_toward:'user'})+'\n\n'));
    await tick();
    check($('chat').querySelector('.silent-turn') && getComputedStyle($('chat').querySelector('.silent-turn')).display==='none',
      'silent streaming frame hidden before commit');
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'commit',state:silentState,turn:silentResult,info:{next_speaker:'npc',next_requested:true}})+'\n\n'));
    h.stream.close();await silentTurn;
    await tick();
    check(h.request === silentRequest, 'silent action does not trigger another turn');
    check(history.at(-1).content === '' && history.at(-1).reaction_action === 'silent', 'silent content stays empty');
    check(getComputedStyle($('chat').querySelector('.silent-turn')).display==='none' &&
      $('chat').querySelector('.silent-turn').getBoundingClientRect().height===0, 'committed silent card takes no space');
    check(!$('chat').innerText.includes('$0.010000'), 'silent cost remains hidden outside debug');
    check([...$('chat').querySelectorAll('.reaction-meta')].every(item=>getComputedStyle(item).display==='none'),
      'intent labels hidden outside debug');
    applyDebugMode(true);
    check(getComputedStyle($('chat').querySelector('.silent-turn')).display!=='none' &&
      $('chat').querySelector('.silent-turn [data-a=xray]'), 'debug reveals silent card and X-ray');
    applyDebugMode(false);
    check(!document.querySelector('.reaction-goal').disabled, 'goal control enabled after commit');
    await loadSessionById(simId);
    check(history.at(-1).content === '' && getComputedStyle($('chat').querySelector('.silent-turn')).display==='none', 'saved silent remains hidden after reload');
    const beforeSynthetic=history.length;
    history.push({turn_id:900,speaker:'npc',content:'Cô im lặng nhìn qua cửa.',reaction_action:'silent'},
      {turn_id:901,speaker:'user',content:'',reaction_action:'silent'});
    render();
    check([...$('chat').querySelectorAll('.msg')].some(node=>node.textContent.includes('Cô im lặng nhìn qua cửa.') && getComputedStyle(node).display!=='none'),
      'silent marker with actual text remains visible');
    check([...$('chat').querySelectorAll('.msg.user')].some(node=>getComputedStyle(node).display!=='none'), 'user messages remain visible');
    let deletedIndex=null;const oldDelete=delMsg;delMsg=i=>{deletedIndex=i};
    const visibleMsg=[...$('chat').querySelectorAll('.msg')].find(node=>node.textContent.includes('Cô im lặng nhìn qua cửa.'));
    visibleMsg.querySelector('[data-a=del]').click();
    check(deletedIndex===beforeSynthetic, 'visible delete uses original index with hidden turns');
    delMsg=oldDelete;history.splice(beforeSynthetic);render();
    const askView=msgEl({speaker:'npc',content:'Cậu có biết không?',reaction_action:'ask',reaction_toward:'user'});
    check(askView.querySelector('.reaction-meta').textContent.includes('Hỏi lại') &&
      askView.querySelector('.reaction-meta').textContent.includes('Hướng tới'), 'question and addressee shown outside debug');
    let mode=$('threeRequestMode');
    mode.checked=true;mode.dispatchEvent(new Event('change'));await simulationSave;
    check(h.sessions[simId].state.three_request_mode === true, 'request mode saved');
    await loadSessionById(simId);
    check($('threeRequestMode').checked, 'request mode survives reload');
    h.request=null;h.stream=null;
    const beforeLimited=h.turns;
    const limitedTurn=turn('Vy, Tuấn, cho mình biết nhé.',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    check(h.request.state.three_request_mode && $('threeRequestMode').disabled, 'mode sent and locked while busy');
    const budget={limit:3,requests:3,roles:{logic:1,decision:1,writer:1},blocked:0,
      first_token_ms:120,elapsed_ms:1200,total_tokens:45,tokens_complete:false,cost:0.0001,cost_complete:false};
    const limitedState={...structuredClone(state),simulation_revision:state.simulation_revision+1};
    const limitedResult={turn_id:7,speaker:'npc',content:'Chào cậu.',events:[],reaction_action:'reply',request_budget:budget};
    h.sessions[simId]={...h.sessions[simId],state:limitedState,
      history:[...history,{turn_id:6,speaker:'user',content:'Vy, Tuấn, cho mình biết nhé.'},limitedResult]};
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'commit',state:limitedState,turn:limitedResult,info:{next_speaker:'npc',next_requested:true}})+'\n\n'));
    h.stream.close();await limitedTurn;await tick();
    check(h.turns === beforeLimited+1, 'limited mode does not chain automatically');
    check($('chat').textContent.includes('Request ngoài: 3/3') &&
      $('chat').textContent.includes('Token 45 (một phần)') &&
      $('chat').textContent.includes('Chi phí $0.000100 (một phần)'), 'request budget marks partial usage');
    check(requestBudgetText({...budget,cost:null}).includes('Chi phí không rõ'), 'missing cost is distinct from zero');
    await loadSessionById(simId);
    check($('threeRequestMode').checked && $('chat').textContent.includes('Request ngoài: 3/3'), 'budget remains visible after reload');
    h.request=null;h.stream=null;
    const continuation=turn('',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    check(h.turns === beforeLimited+2 && h.request.user_msg === '', 'continue sends one separate turn');
    const failedBudget={...budget,requests:2,roles:{logic:1,decision:1,writer:0},blocked:1};
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'error',error_kind:'budget',text:'Lượt chưa được lưu.',request_budget:failedBudget})+'\n\n'));
    h.stream.close();await continuation;
    check($('chat').textContent.includes('Đã hết giới hạn request') &&
      $('chat').textContent.includes('Request ngoài: 2/3'), 'error shows category and budget');
    h.request=null;h.stream=null;
    const beforeNoReaction=JSON.stringify({state,history});
    const noReaction=turn('',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'error',error_kind:'no_reaction',text:'Không còn nhân vật phù hợp để tiếp diễn.'})+'\n\n'));
    h.stream.close();await noReaction;
    check(JSON.stringify({state,history})===beforeNoReaction &&
      $('phaseBar').textContent.includes('Không còn nhân vật phù hợp để tiếp diễn.') &&
      !$('chat').querySelector('.turn-error'), 'no-reaction continue displays status and leaves no fake turn');
    h.request=null;h.stream=null;
    const noReactionAgain=turn('',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'error',error_kind:'no_reaction',text:'Không còn nhân vật phù hợp để tiếp diễn.'})+'\n\n'));
    h.stream.close();await noReactionAgain;
    check(JSON.stringify({state,history})===beforeNoReaction && !$('chat').querySelector('.turn-error') &&
      document.querySelectorAll('#phaseBar').length===1, 'repeated no-reaction does not accumulate cards');
    h.request=null;h.stream=null; $('input').value='';
    const failedText=turn('Giữ câu này',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'error',error_kind:'refusal',text:'Provider từ chối.',request_budget:failedBudget})+'\n\n'));
    h.stream.close();await failedText;
    check($('input').value === 'Giữ câu này' && $('chat').textContent.includes('Nhà cung cấp từ chối'), 'failure restores input with category');
    h.failSave=true; mode=$('threeRequestMode'); mode.checked=false;mode.dispatchEvent(new Event('change'));await simulationSave;
    check(simulationDirty && $('dbBadge').textContent.includes('Lỗi'), 'failed mode save stays dirty');
    const countBeforeFailedSave=h.turns;
    await turn('Không gửi khi lưu lỗi',null,0);
    check(h.turns === countBeforeFailedSave, 'turn does not bypass failed mode save');
    h.failSave=false;check(await syncSessionToDB(true), 'mode save succeeds on retry');
    mode=$('threeRequestMode'); mode.checked=true;mode.dispatchEvent(new Event('change'));await simulationSave;
    await $('previewBtn').onclick();
    check(h.previewRequest.session_id === simId, 'preview includes the current session ID');
    check($('xrayTitle').textContent.includes('Im lặng') && $('xrayBody').textContent.includes('không gửi yêu cầu tới Writer') &&
      !$('xrayBody').querySelector('.zone-box, .cache-bar'), 'silent preview explains Writer is not called');
    document.querySelector('[data-tab=raw]').click();
    check($('xrayBody').textContent.includes('không gửi yêu cầu tới Writer') &&
      !$('xrayBody').textContent.includes('Request Body dự kiến'), 'silent preview has no fake raw request');
    $('xrayDlg').close();
    const savedSilent = history.find(message => message.reaction_action === 'silent');
    check(savedSilent, 'silent fixture remains in history for trace');
    await openTurnXRay(savedSilent);
    check($('xrayBody').textContent.includes('đã im lặng') &&
      $('xrayBody').textContent.includes('không gửi yêu cầu tới Writer') &&
      !$('xrayBody').querySelector('.zone-box, .cache-bar'), 'saved silent trace has no zones');
    document.querySelector('[data-tab=raw]').click();
    check($('xrayBody').textContent.includes('đã im lặng') &&
      !$('xrayBody').textContent.includes('Pass 1'), 'saved silent trace has no Writer request');
    $('xrayDlg').close();
    $('backgroundBox').open=true;
    $('backgroundDelay').value='15';$('backgroundActivity').value='Đọc sách';$('backgroundShare').value='Gặp nhau nhé';
    const chatBeforeBackground=JSON.stringify(history);
    $('backgroundSchedule').click();
    for(let i=0;i<20 && busy;i++) await tick();
    check(h.backgroundRequests.at(-1).action==='schedule' && h.backgroundRequests.at(-1).minutes===15 &&
      h.backgroundRequests.at(-1).actor_id==='npc' && h.backgroundRequests.at(-1).activity==='Đọc sách',
      'schedule uses saved session and requested plan');
    check($('backgroundQueue').textContent.includes('Đọc sách') && $('backgroundQueue').querySelector('[data-task-id]'),
      'queue shows scheduled plan and cancel');
    const temporaryState=structuredClone(state);
    temporaryState.background.queue[0].phase='arrive';
    renderBackground(temporaryState,false);
    check($('backgroundQueue').textContent.includes('Đang đi') && !$('backgroundQueue').querySelector('[data-task-id]'),
      'in-progress travel cannot be cancelled');
    renderBackground(state,false);
    $('backgroundQueue').querySelector('[data-task-id]').click();
    for(let i=0;i<20 && busy;i++) await tick();
    check(h.backgroundRequests.at(-1).action==='cancel' && !$('backgroundQueue').querySelector('[data-task-id]'), 'cancel removes pending task');
    $('background180').click();
    for(let i=0;i<20 && busy;i++) await tick();
    check(h.backgroundRequests.at(-1).minutes===180 && $('backgroundClock').textContent.includes('11:00') &&
      $('backgroundLog').textContent.includes('Vy') && !$('backgroundLog').querySelector('img'), 'time advance and escaped witness log');
    check(JSON.stringify(history)===chatBeforeBackground, 'background actions do not add chat messages');
    await loadSessionById(simId);
    check($('backgroundLog').textContent.includes('Tin gửi an toàn'), 'background events persist after reload');
    $('backgroundBox').open=true;
    const requestsBeforeInvalid=h.backgroundRequests.length;
    $('backgroundMinutes').value='1441';$('backgroundAdvance').click();
    check(h.backgroundRequests.length===requestsBeforeInvalid && $('backgroundStatus').textContent.includes('1440'), 'invalid minutes blocked');
    h.failBackground=true;const beforeConflict=JSON.stringify(state);
    $('background30').click();for(let i=0;i<20 && busy;i++) await tick();
    check(JSON.stringify(state)===beforeConflict && $('backgroundStatus').textContent.includes('revision conflict'), 'stale background request keeps state');
    h.failBackground=false;
    const record = h.sessions[simId];
    record.history = [
      {turn_id:1,speaker:'user',content:'Tin người chơi',events:[{kind:'speech',text:'Tin người chơi'}]},
      {turn_id:30,speaker:'npc',content:'Tin nhân vật',events:[{kind:'speech',text:'Tin nhân vật'}]},
      {turn_id:50,speaker:'command',content:'Thẻ lệnh',in_context:false}
    ];
    await loadSessionById(simId);
    const buttons = $('chat').querySelectorAll('[data-a=del]');
    check(buttons.length === 3 && getComputedStyle(buttons[0].closest('.acts')).opacity === '1', 'delete controls visible for user, NPC and command');
    const oldName=pack.cast[0].name;
    pack.cast[0].name='TênNhânVậtRấtDàiKhôngCóKhoảngTrắngĐểThửNútXoáTrênMànHìnhNhỏ';
    const narrow=document.createElement('div');narrow.style.width='180px';document.body.append(narrow);
    narrow.append(msgEl(history[1]),msgEl({...history[2],summary:'ThẻLệnhRấtDàiKhôngCóKhoảngTrắngĐểThửNútXoá'}));
    for (const button of narrow.querySelectorAll('[data-a=del]')) {
      check(button.getBoundingClientRect().right <= narrow.getBoundingClientRect().right + 1,
        'delete button remains within narrow viewport');
    }
    narrow.remove();pack.cast[0].name=oldName;
    let confirmText='';
    window.confirm = message => {confirmText=message;return false};
    await delMsg(0);
    check(confirmText.includes('Chỉ xoá tin này và sự kiện đi kèm') && !h.deleteRequests, 'cancel confirms scope without sending');
    window.confirm=()=>true;
    h.failDelete=true;let alerts=[];window.alert=message=>alerts.push(message);
    const beforeError=JSON.stringify({state,history});
    await delMsg(0);
    check(JSON.stringify({state,history})===beforeError && alerts.at(-1).includes('revision conflict'), 'error leaves simulation untouched');
    h.failDelete=false;
    const oldRevision=state.simulation_revision;
    pendingSimulationTurn={requestId:'previous'};
    h.deferDelete=true;h.releaseDelete=null;
    $('chat').querySelector('[data-a=del]').click();
    for(let i=0;i<20 && !h.releaseDelete;i++) await tick();
    history.at(-1)._open=true;
    h.deferDelete=false;h.releaseDelete();
    for(let i=0;i<20 && busy;i++) await tick();
    check(history.length===2 && history[0].content==='Tin nhân vật' && state.simulation_revision===oldRevision+1 &&
      pendingSimulationTurn===null, 'deleting player message keeps other turns and updates revision even if command expands');
    check(h.deleteRequests.at(-1).index===0 && h.deleteRequests.at(-1).simulation_revision===oldRevision, 'delete posts saved revision and index');
    $('chat').querySelector('.msg.cmd [data-a=del]').click();
    for(let i=0;i<20 && busy;i++) await tick();
    check(history.length===1 && history[0].turn_id===30, 'command card uses same endpoint');
    await loadSessionById(simId);
    check(history.length===1 && $('chat').querySelector('[data-a=del]'), 'deletion survives reload');
    h.request=null;h.stream=null;
    const idTurn=turn('Sau khi xoá',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    check($('chat').textContent.includes('Sau khi xoá'), 'new pending message visible');
    const simPending=$('chat').querySelectorAll('.msg.user');
    check(simPending.length && simPending[simPending.length-1], 'new user message rendered');
    h.stream.error(new Error('offline'));await idTurn;
    state.simulation_enabled=false;
    history=[{turn_id:40,speaker:'user',content:'Cũ'}, {turn_id:70,speaker:'npc',content:'Cũ hơn'}];
    renderState();render();
    check($('chat').querySelectorAll('[data-a=del]').length===2 && $('chat').querySelectorAll('[data-a=edit]').length===2,
      'V2 retains edit and delete');
    await delMsg(0);
    check(history.length===1 && history[0].turn_id===70, 'V2 delete keeps legacy behavior');
    history.push({turn_id:90,speaker:'command',content:'Lệnh',in_context:false});
    render();
    h.request=null;h.stream=null;
    const v2turn=turn('Mới',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    check(h.request.history.at(-1).turn_id===90 && h.request.history.at(-1).in_context===false &&
      !Object.hasOwn(h.request.history.at(-1),'content'), 'V2 sends only command ID for allocation');
    const expectedUser=91, expectedAssistant=92;
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'commit',state,turn:{turn_id:expectedAssistant,speaker:'npc',content:'Chào'},info:{}})+'\n\n'));
    h.stream.close();await v2turn;
    check(history.at(-2).turn_id===expectedUser, 'next player turn uses max ID after deletion');
    history=[{speaker:'user',content:'A'},{speaker:'npc',content:'B'},{speaker:'user',content:'C'}];
    render();
    h.request=null;h.stream=null;
    const legacyTurn=turn('Tin tiếp',null,0);
    for(let i=0;i<20 && !h.stream;i++) await tick();
    h.stream.enqueue(new TextEncoder().encode('data: '+JSON.stringify({type:'commit',state,turn:{turn_id:5,speaker:'npc',content:'Đáp'},info:{}})+'\n\n'));
    h.stream.close();await legacyTurn;
    check(history.at(-2).turn_id===4, 'legacy history without IDs uses history length floor');
    const abSilent=renderABBoxHtml({turn_id:5,original:{text:'Trước'},replay:{reaction_action:'silent',zones_info:[],text:''}});
    check(abSilent.includes('Im lặng. Không gửi yêu cầu tới Writer.') &&
      !abSilent.includes('Soi 4 Zone'), 'silent replay shows no Writer request');
    h.preview={speaker:'npc',speaker_name:'Vy',zones_info:{z1:{label:'Hồ sơ',text:'fixture',tokens:1},prefix_tokens:1,total_tokens:1},messages:[{role:'system',content:'fixture'}]};
    await $('previewBtn').onclick();
    check($('xrayBody').textContent.includes('Hồ sơ') && $('xrayBody').querySelector('.zone-box'),
      'ordinary preview still shows zones');
    $('xrayDlg').close();
    if (_sessSyncTimer) { clearTimeout(_sessSyncTimer);_sessSyncTimer=null; }
    await loadSessionById(simId);
    check(!$('roleControls').hidden && $('roleLabel').textContent.includes('Director') && $('timelineBox').hidden,
      'simulation opens in Director');
    $('godMode').click();for(let i=0;i<20 && busy;i++) await tick();
    check(!$('timelineBox').hidden && $('roleLabel').textContent.includes('God Mode') &&
      $('checkpointSelect').textContent.includes('checkpoi'), 'God Mode lists checkpoints with IDs');
    $('timelineHour').value='9';$('timelineHour').dispatchEvent(new Event('input',{bubbles:true}));
    check($('timelineApply').disabled, 'apply requires preview');
    await timelineAction('preview',{changes:timelineChanges()});
    check(!$('timelineApply').disabled && $('timelineDiff').textContent.includes('9'), 'preview shows diff');
    $('timelineHour').value='10';$('timelineHour').dispatchEvent(new Event('input',{bubbles:true}));
    check($('timelineApply').disabled, 'editing after preview disables apply');
    await timelineAction('preview',{changes:timelineChanges()});
    await timelineAction('apply',{changes:timelineChanges()});
    check(state.clock.hour===10 && h.timelineRequests.at(-1).action==='apply', 'apply reloads session');
    await timelineAction('list');
    await timelineAction('checkpoint',{label:'Mốc A'});
    check(h.timelineRequests.at(-1).action==='checkpoint', 'checkpoint submitted');
    await timelineAction('restore',{checkpoint_id:$('checkpointSelect').value});
    check(h.timelineRequests.at(-1).action==='restore', 'restore reloads session');
    await timelineAction('list');
    $('timelineFact').value='Bí mật từ nhánh cũ';
    $('backgroundActivity').value='Hoạt động nhánh cũ';
    $('backgroundShare').value='Lời riêng nhánh cũ';
    $('checkpointLabel').value='Nhánh test';
    await timelineAction('branch',{checkpoint_id:$('checkpointSelect').value,label:'Nhánh test'});
    check(sessionId==='branchFixture' && $('roleLabel').textContent.includes('Nhánh test'), 'branch switches to named session');
    check(!$('timelineFact').value && !$('backgroundActivity').value && !$('backgroundShare').value &&
      !$('checkpointLabel').value, 'branch clears old administrative inputs');
    h.sessions.branchFixture.state.simulation_revision=3;
    window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));await tick();await tick();
    check(state.simulation_revision===3,'Director refreshes branch after bfcache return');
    simulationDirty=true;h.sessions.branchFixture.state.simulation_revision=4;
    window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));await tick();
    check(state.simulation_revision===3 && $('dbBadge').textContent.includes('chưa lưu'), 'bfcache preserves dirty edits');
    simulationDirty=false;
    const editFixture=structuredClone(h.sessions.branchFixture);
    editFixture.id='editFixture';editFixture.title='Sửa và tạo lại';editFixture.state.simulation_revision=0;
    editFixture.history=[
      {turn_id:1,speaker:'user',content:'Câu người chơi'},
      {turn_id:2,speaker:'npc',content:'Câu nhân vật'},
      {turn_id:3,speaker:'npc',content:'',reaction_action:'silent'},
      {turn_id:4,speaker:'npc',content:'Câu sau'},
      {turn_id:5,speaker:'command',content:'/state',in_context:false}
    ];
    h.sessions.editFixture=editFixture;await loadSessionById('editFixture');
    S.fallback_model='fixture-fallback';
    books=[{name:'Được bật',enabled:true},{name:'Đang tắt',enabled:false}];
    applyDebugMode(false);render();
    const userCard=$('chat').querySelector('.msg.user');
    const npcCard=[...$('chat').querySelectorAll('.msg')].find(node=>node.textContent.includes('Câu nhân vật'));
    const silentCard=$('chat').querySelector('.silent-turn');
    check(userCard.querySelector('[data-a=edit]') && !userCard.querySelector('[data-a=regen]') &&
      npcCard.querySelector('[data-a=edit]') && npcCard.querySelector('[data-a=regen]') && npcCard.querySelector('[data-a=regen_fb]') &&
      !$('chat').querySelector('.msg.cmd [data-a=edit]') && !silentCard.querySelector('[data-a=edit]') &&
      !silentCard.querySelector('[data-a=regen]'), 'simulation message controls follow speaker and silent status');
    check(getComputedStyle(npcCard.querySelector('.acts')).opacity==='1', 'controls visible without debug');
    userCard.querySelector('[data-a=edit]').click();
    let editor=userCard.querySelector('.edit');editor.querySelector('textarea').value='Nội dung hủy';
    editor.querySelectorAll('button')[1].click();
    check(history[0].content==='Câu người chơi' && !h.messageRequests, 'cancel editing leaves data untouched');
    let currentUser=$('chat').querySelector('.msg.user');currentUser.querySelector('[data-a=edit]').click();
    editor=currentUser.querySelector('.edit');editor.querySelector('textarea').value='Câu đã sửa';
    h.failEdit=true;editor.querySelector('button').click();for(let i=0;i<20 && busy;i++) await tick();
    check(history[0].content==='Câu người chơi' && editor.querySelector('textarea').value==='Câu đã sửa' &&
      editor.textContent.includes('revision conflict'), 'failed edit preserves editor and history');
    h.failEdit=false;editor.querySelector('button').click();for(let i=0;i<20 && busy;i++) await tick();
    check(history[0].content==='Câu đã sửa' && state.simulation_revision===1 &&
      h.messageRequests.at(-1).index===0 && h.messageRequests.at(-1).content==='Câu đã sửa', 'edit sends index and applies saved result');
    await loadSessionById('editFixture');check(history[0].content==='Câu đã sửa', 'edit survives reload');
    let editNpc=[...$('chat').querySelectorAll('.msg')].find(node=>node.textContent.includes('Câu nhân vật'));
    editNpc.querySelector('[data-a=edit]').click();
    editor=editNpc.querySelector('.edit');editor.querySelector('textarea').value='Câu nhân vật đã sửa';
    editor.querySelector('button').click();for(let i=0;i<20 && busy;i++) await tick();
    check(history[1].content==='Câu nhân vật đã sửa' && h.messageRequests.at(-1).index===1 &&
      state.simulation_revision===2, 'NPC edit saves only target message');
    let confirmMessage='';window.confirm=message=>{confirmMessage=message;return false;};
    let currentNpc=[...$('chat').querySelectorAll('.msg')].find(node=>node.textContent.includes('Câu nhân vật đã sửa'));
    const countBeforeCancel=h.messageRequests.length;currentNpc.querySelector('[data-a=regen_fb]').click();await tick();
    check(h.messageRequests.length===countBeforeCancel && confirmMessage.includes('Nếu tạo lại thành công'), 'cancel regeneration preserves later turns');
    let errors=[];window.alert=message=>errors.push(message);window.confirm=()=>true;
    h.failRegen=true;currentNpc.querySelector('[data-a=regen_fb]').click();for(let i=0;i<20 && busy;i++) await tick();
    const failedRequest=h.messageRequests.at(-1);
    check(history.length===5 && errors.at(-1).includes('mất kết nối') && failedRequest.options.writer_route_mode==='fallback' &&
      failedRequest.lorebooks.length===1 && failedRequest.lorebooks[0].name==='Được bật', 'failed regeneration keeps all turns and includes selected route and lore');
    h.failRegen=false;h.deferRegen=true;h.releaseRegen=null;currentNpc.querySelector('[data-a=regen_fb]').click();
    for(let i=0;i<20 && !h.releaseRegen;i++) await tick();
    check(busy && $('phaseBar').textContent.includes('Đang tạo lại') && currentNpc.querySelector('[data-a=regen_fb]').disabled,
      'regeneration shows progress and disables repeated clicks');
    check(h.messageRequests.at(-1).request_id===failedRequest.request_id, 'regeneration retry reuses request ID');
    h.deferRegen=false;h.releaseRegen();for(let i=0;i<20 && busy;i++) await tick();
    check(history.length===2 && history[1].speaker==='npc' && history[1].content==='Phản hồi được tạo lại' &&
      state.simulation_revision===3, 'successful regeneration replaces target and truncates later turns');
    await loadSessionById('editFixture');
    check(history.length===2 && history[1].content==='Phản hồi được tạo lại', 'regenerated message survives reload');
    let confirmations=0;window.confirm=()=>{confirmations++;return true;};
    S.writer_route_mode='primary';
    currentNpc=[...$('chat').querySelectorAll('.msg')].find(node=>node.textContent.includes('Phản hồi được tạo lại'));
    currentNpc.querySelector('[data-a=regen]').click();for(let i=0;i<20 && busy;i++) await tick();
    check(confirmations===0 && h.messageRequests.at(-1).kind==='regen' && h.messageRequests.at(-1).index===1 &&
      h.messageRequests.at(-1).options.writer_route_mode==='primary' && history.length===2 &&
      history.filter(item=>item.speaker==='user').length===1, 'last reply regenerates normally without duplicate user or forced fallback');
    h.sessions.otherFixture=structuredClone(h.sessions.editFixture);
    h.sessions.otherFixture.id='otherFixture';h.sessions.otherFixture.title='Phiên khác';
    h.sessions.otherFixture.history=[{turn_id:70,speaker:'user',content:'Giữ phiên khác'}];
    currentUser=$('chat').querySelector('.msg.user');currentUser.querySelector('[data-a=edit]').click();
    editor=currentUser.querySelector('.edit');editor.querySelector('textarea').value='Sửa ở phiên cũ';
    h.deferEdit=true;h.releaseEdit=null;editor.querySelector('button').click();
    for(let i=0;i<20 && !h.releaseEdit;i++) await tick();
    await loadSessionById('otherFixture');
    h.deferEdit=false;h.releaseEdit();for(let i=0;i<20 && busy;i++) await tick();
    check(sessionId==='otherFixture' && history.length===1 && history[0].content==='Giữ phiên khác',
      'late edit response does not overwrite a different session');
    await h.rawFetch('/report',{method:'POST',body:JSON.stringify({passed:['copy, CAS, goal save and errors, silent turn, retry, reload']})});
  } catch(e) {
    await h.rawFetch('/report',{method:'POST',body:JSON.stringify({error:e.message+'\n'+e.stack})});
  }
}

const original = await readFile(new URL('../group.html', import.meta.url), 'utf8');
const document = original.replace('<script>', `<script>(${mockFetch})()</script><script>`).replace('</body>', `<script>(${testPage})()</script></body>`);
const profile = await mkdtemp(join(tmpdir(), 'rplab-simulation-browser-'));
const resolvedTemp = resolve(await realpath(tmpdir()));
const resolvedProfile = resolve(await realpath(profile));
if (!resolvedProfile.startsWith(resolvedTemp + sep)) throw new Error('Profile is outside the temporary directory');
let receive;
const report = new Promise(resolve => { receive = resolve; });
const server = createServer(async (req, res) => {
  if (req.url === '/report' && req.method === 'POST') {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    receive(JSON.parse(Buffer.concat(chunks)));
    res.writeHead(204).end();
  } else if (req.url === '/') {
    res.writeHead(200, {'Content-Type':'text/html; charset=utf-8'}).end(document);
  } else res.writeHead(404).end();
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
const address = `http://127.0.0.1:${server.address().port}/`;
const chrome = process.env.CHROME_BIN;
const browser = chrome || process.env.FIREFOX_BIN || 'firefox';
const browserArgs = chrome
  ? ['--headless=new', '--disable-background-networking', '--disable-gpu', '--disable-extensions',
      '--no-first-run', '--no-default-browser-check', `--user-data-dir=${profile}`, address]
  : ['--headless', '--no-remote', '--profile', profile, address];
const child = spawn(browser, browserArgs, {stdio:'ignore'});
const childExit = once(child, 'exit');
let timer;
try {
  const result = await Promise.race([report, childExit.then(([code]) => ({error:`Browser exited: ${code}`})), new Promise(r => { timer = setTimeout(() => r({error:'Timed out waiting for browser'}), 12000); })]);
  console.log(JSON.stringify(result, null, 2));
  if (result.error) process.exitCode = 1;
} finally {
  clearTimeout(timer);
  server.close();
  if (child.exitCode === null) child.kill();
  await childExit;
  if (resolve(await realpath(profile)) !== resolvedProfile || !resolvedProfile.startsWith(resolvedTemp + sep)) {
    throw new Error('Refusing to remove profile outside the temporary directory');
  }
  await rm(resolvedProfile, {recursive:true, force:true});
}

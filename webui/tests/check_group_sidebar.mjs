// Offline UI regression: node webui/tests/check_group_sidebar.mjs (Firefox or CHROME_BIN).
import { createServer } from 'node:http';
import { readFile, mkdtemp, realpath, rm } from 'node:fs/promises';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { join, resolve, sep } from 'node:path';
import { tmpdir } from 'node:os';

function mockFetch() {
  const harness = window.harness = { rawFetch: window.fetch.bind(window), writes: [], session: null };
  window.fetch = async (url, opts) => {
    if (url === '/api/group/turn') {
      harness.request = JSON.parse(opts.body);
      return new Response(new ReadableStream({ start(c) { harness.stream = c; } }));
    }
    if (url === '/api/db/session' && opts?.method === 'POST') harness.writes.push(JSON.parse(opts.body));
    if (url.startsWith('/api/db/session?id=')) return Response.json({ session: harness.session });
    if (url.startsWith('/api/db/sessions?')) return Response.json({ sessions: [] }, { status: 503 });
    if (url.startsWith('/api/db/settings?') || url.startsWith('/api/db/lorebooks?')) return new Response(null, {status: 503});
    return Response.json({});
  };
}

async function testPage() {
  const h = window.harness, tick = () => new Promise(r => setTimeout(r, 0));
  const passed = [];
  const check = (value, message) => { if (!value) throw new Error(message); };
  const profile = (id, hour, co_mat = []) => ({
    clock: { mode: 'timeless', hour, minute: 0 },
    entities: { user: {location_id: id}, npc: {location_id: id, activity: `activity-${id}`} },
    co_mat, scene_vibe: id === 'next' ? 'awkward' : 'lively',
    locations: { world: {name: 'World'}, old: {name:'Old room', parent:'world'}, next: {name:'Preview room', parent: 'world'}, lone: {name:'Final room', parent:'world'} },
    active_channel: { channel_type: id === 'next' ? 'phone' : 'in_person', participants: ['user', ...co_mat] },
  });
  const fresh = () => {
    state = profile('old', 10);
    pack = { name: 'Fixture world', cast: [{ id: 'npc', name: 'Fixture NPC' }], opening: 'Opening', state: structuredClone(state) };
    history = []; sessionId = 'first'; sidebarPreviewState = null; h.writes.length = 0;
    $('input').value = '';
    renderState(); render();
    store.set('state', state); store.set('history', history);
  };
  const frame = async (ev) => { h.stream.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(ev)}\n\n`)); await tick(); };
  const preview = () => frame({ type: 'state', state: profile('next', 11), info: { pre_render: true } });
  const commit = () => frame({type:'commit', turn:{ turn_id:2, speaker:'npc', content:'Final line', channel_type:'in_person' }, state:profile('lone',12,['npc']), info:{}});
  const inactive = () => !$('sidebarPreviewStatus').textContent && !$('vibeSelect').disabled && !$('relBtn').disabled;
  const text = () => $('stateBox').textContent;
  const finish = async (p) => { h.stream.close(); await p; };
  try {
    fresh();
    const baseline = JSON.stringify(state), baselineRef = state, historyRef = history;
    const saved = JSON.stringify(store.get('state'));
    const oldSelect = $('vibeSelect');
    const oldToggle = document.querySelector('[data-act=toggle]');
    const p = turn('A turn');
    await frame({ type: 'state', state: profile('lone', 8), info: {merged_async_summary: true} });
    check(inactive() && text().includes('World > Old room'), 'summary frames must not preview');
    await preview();
    check(text().includes('World > Preview room') && text().includes('11:00'), 'preview location and time');
    check($('castBox').textContent.includes('(Preview room · activity-next)') && !$('castBox').textContent.includes('World'), 'NPC uses location leaf');
    check($('secStateMeta').textContent.startsWith('0/1'), 'use snapshot presence, not recalculated presence');
    check($('vibeSelect').selectedOptions[0].value === 'awkward' && $('vibeSelect').disabled && $('relBtn').disabled, 'read-only preview select and editor');
    check($('sidebarPreviewStatus').getAttribute('role') === 'status' && !!$('sidebarPreviewStatus').textContent, 'preview live status');
    check([...$('castBox').querySelectorAll('button')].every(b => b.disabled) && !$('stateBox').querySelector('.chip[data-cid]'), 'no active cast controls or speaker chips');
    oldSelect.onchange(); oldToggle.onclick(); $('relBtn').click();
    check(!$('relDlg').open && state === baselineRef && history === historyRef && JSON.stringify(state) === baseline && h.writes.length === 0 && JSON.stringify(store.get('state')) === saved, 'preview must not touch committed objects or storage');
    check(JSON.stringify(h.request.state) === baseline, 'request uses committed state');
    await frame({type:'state', state:profile('lone', 12), info:{}});
    check(text().includes('Preview room') && state === baselineRef, 'final state frame is not the commit');
    await commit();
    check(inactive() && text().includes('World > Final room') && state.entities.user.location_id === 'lone' && history.length === 2 && history[1].stateInfo.after.startsWith('Final room'), 'authoritative commit and control restoration');
    check(store.get('state').entities.user.location_id === 'lone', 'only commit updates storage');
    await finish(p);
    passed.push('pre-render, read-only controls, breadcrumb, non-authoritative frames, commit');

    fresh();
    const errorState = state;
    const a = turn('Fails');
    await preview();
    await frame({type:'error', text:'Fixture stream error'});
    check(inactive() && state === errorState && text().includes('Old room'), 'rollback immediately on error before EOF');
    await preview();
    check(inactive(), 'ignore preview after fatal error');
    await finish(a);
    check($('chat').querySelector('.turn-error').textContent.includes('Fixture stream error') && history.length === 0 && $('input').value === 'Fails', 'rollback input and history on error');
    passed.push('error rollback, retry input, ignored post-error preview');

    fresh();
    const b = turn('Disconnect');
    await preview();
    h.stream.error(new Error('Fixture dropped stream'));
    await b;
    check(inactive() && history.length === 0 && text().includes('Old room'), 'rollback on transport error');
    const c = turn('Early EOF');
    await preview();
    await finish(c);
    check(inactive() && history.length === 0 && text().includes('Old room'), 'rollback on EOF without commit');
    passed.push('transport failure and truncated EOF rollback');

    fresh();
    const d = turn('Stale baseline');
    await preview();
    state.localChange = 'unrelated edit';
    await commit();
    await finish(d);
    check(inactive() && history.length === 0 && state.localChange === 'unrelated edit' && text().includes('Old room') && $('chat').querySelector('.turn-error').textContent.includes('Ván đã thay đổi'), 'baseline guard rejects and preserves edits');
    passed.push('in-place baseline guard');

    fresh();
    const e = turn('Old session');
    await preview();
    h.session = {id:'second', pack: structuredClone(pack), state:profile('lone', 20, ['npc']), history: []};
    await loadSessionById('second');
    check(inactive() && sessionId === 'second' && text().includes('World > Final room'), 'switch immediately discards departed session preview');
    await frame({type:'phase', label: 'Old session phase'});
    await preview();
    await commit();
    await finish(e);
    check(inactive() && !$('phaseBar').textContent && history.length === 0 && state.clock.hour === 20 && text().includes('World > Final room'), 'old stream must not affect new session');
    passed.push('session switch and stale stream frames');
  } catch (e) {
    await h.rawFetch('/report', { method: 'POST', body: JSON.stringify({ error: `${e.message}\n${e.stack}`, passed }) });
    return;
  }
  await h.rawFetch('/report', { method: 'POST', body: JSON.stringify({ passed }) });
}

const original = await readFile(new URL('../group.html', import.meta.url), 'utf8');
const document = original.replace('<script>', `<script>(${mockFetch})()</script><script>`).replace('</body>', `<script>(${testPage})()</script></body>`);
const profile = await mkdtemp(join(tmpdir(), 'rplab-sidebar-browser-'));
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

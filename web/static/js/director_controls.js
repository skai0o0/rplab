(() => {
  'use strict';

  let _ctx = null;

  function _el(id) {
    return document.getElementById(id);
  }

  function refreshCameraOptions() {
    const sel = _el('cameraLocSelect');
    if (!sel || !_ctx) return;
    const pack = _ctx.getPack();
    const state = _ctx.getState();
    const prev = sel.value || '__user__';
    if (!pack || !state) {
      sel.innerHTML = '<option value="__user__">🎥 Camera: Theo người chơi</option>';
      return;
    }
    const locs = Object.assign({}, (pack && pack.locations) || {}, (state && state.locations) || {});
    const ents = state.entities || {};
    const userLoc = (ents.user && ents.user.location_id) || state.dia_diem || '';
    const byLoc = {};
    for (const c of (pack && pack.cast) || []) {
      const cid = c.char_id || c.id;
      const ent = cid && ents[cid];
      if (!ent || !ent.location_id || ent.transit || ent.presence_mode === 'in_transit') continue;
      (byLoc[ent.location_id] ||= []).push(_ctx.nameOf ? _ctx.nameOf(cid) : cid);
    }

    const opts = ['<option value="__user__">🎥 Camera: Theo người chơi</option>'];
    for (const [lid, node] of Object.entries(locs)) {
      const names = (byLoc[lid] || []).slice(0, 3).join(', ');
      const suffix = names ? ` (${names}${byLoc[lid].length > 3 ? '…' : ''})` : (lid === userLoc ? ' (tại đây)' : '');
      const label = ((node && node.name) || lid) + suffix;
      opts.push(`<option value="${lid.replace(/"/g, '&quot;')}">${label.replace(/</g, '&lt;')}</option>`);
    }
    sel.innerHTML = opts.join('');
    if (Array.from(sel.options).some(o => o.value === prev)) {
      sel.value = prev;
    } else {
      sel.value = '__user__';
    }
  }

  function getPayload() {
    const camSel = _el('cameraLocSelect');
    const noteEl = _el('directorNoteInput');
    const cameraLoc = camSel && camSel.value && camSel.value !== '__user__' ? camSel.value : '';
    const directorNote = noteEl ? noteEl.value.trim() : '';
    const out = {};
    if (cameraLoc) out.camera_location = cameraLoc;
    if (directorNote) out.director_note = directorNote;
    return out;
  }

  function consumeAfterCommit() {
    const pin = _el('directorPinChk');
    const noteEl = _el('directorNoteInput');
    if (noteEl && !(pin && pin.checked)) {
      noteEl.value = '';
    }
    updateToggleBadge();
  }

  function updateToggleBadge() {
    const btn = _el('directorToggleBtn');
    const bar = _el('directorBar');
    if (!btn) return;
    const payload = getPayload();
    const hasActive = !!(payload.camera_location || payload.director_note);
    btn.classList.toggle('on', (bar && !bar.classList.contains('hidden')) || hasActive);
    btn.textContent = hasActive ? '🎬 Đạo diễn ●' : '🎬 Đạo diễn';
  }

  async function injectEvent(rawText) {
    if (!_ctx || _ctx.isBusy?.()) return false;
    const text = String(rawText || '').trim();
    if (!text) return false;
    const state = _ctx.getState();
    const sid = _ctx.getSessionId();
    if (!state || !sid || state.simulation_enabled !== true) {
      alert('Bơm biến cố (/event) chỉ hoạt động trên phiên mô phỏng V3 đang lưu SQLite.');
      return false;
    }
    if (_ctx.ensureSynced && !await _ctx.ensureSynced()) {
      alert('Không thể đồng bộ phiên. Hãy tải lại trước khi bơm biến cố.');
      return false;
    }
    if (sid !== _ctx.getSessionId() || _ctx.isBusy?.()) return false;
    const freshSt = _ctx.getState();
    const camSel = _el('cameraLocSelect');
    const userLoc = (freshSt.entities && freshSt.entities.user && freshSt.entities.user.location_id) || freshSt.dia_diem;
    const locId = (camSel && camSel.value && camSel.value !== '__user__') ? camSel.value : userLoc;

    const btn = _el('directorEventBtn');
    if (btn) btn.disabled = true;
    try {
      const r = await fetch('/api/group/event', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          session_id: sid,
          simulation_revision: freshSt.simulation_revision || 0,
          location_id: locId,
          text,
        }),
      });
      const j = await r.json();
      if (!r.ok || j.error) throw new Error(j.error || ('HTTP ' + r.status));
      if (sid !== _ctx.getSessionId()) return false;
      _ctx.applyRemoteUpdate({ state: j.state, history: j.history });
      const evInput = _el('directorEventInput');
      if (evInput) evInput.value = '';
      return true;
    } catch (e) {
      alert('Không bơm được biến cố: ' + e.message);
      return false;
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  // ---- Director slash commands typed in the chat box -------------------------------------
  const SERVER_CMDS = ['/skip', '/move', '/mood', '/rel', '/fact', '/mute', '/unmute', '/checkpoint'];

  function _fold(s) {
    return String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase().trim();
  }

  function _toast(msg, isErr) {
    let t = document.getElementById('directorToast');
    if (!t) {
      t = document.createElement('div');
      t.id = 'directorToast';
      t.className = 'director-toast';
      document.body.append(t);
    }
    t.textContent = msg;
    t.classList.toggle('err', !!isErr);
    t.classList.add('show');
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.remove('show'), isErr ? 4200 : 2600);
  }

  function _setCamera(query) {
    const sel = _el('cameraLocSelect');
    if (!sel) return false;
    const q = _fold(query);
    if (!q) { sel.value = '__user__'; updateToggleBadge(); return true; }
    const opts = Array.from(sel.options).filter(o => o.value !== '__user__');
    const hit = opts.find(o => _fold(o.value) === q.replace(/\s+/g, '_'))
      || opts.find(o => _fold(o.textContent).includes(q));
    if (!hit) return false;
    sel.value = hit.value;
    updateToggleBadge();
    return true;
  }

  async function runCommand(rawText) {
    const text = String(rawText || '').trim();
    const head = (text.split(/\s+/)[0] || '').toLowerCase();
    const arg = text.slice(head.length).trim();
    if (head === '/goto') {
      refreshCameraOptions();
      if (_setCamera(arg)) _toast(arg ? 'Camera: ' + _el('cameraLocSelect').selectedOptions[0].textContent.trim() : 'Camera theo người chơi');
      else _toast('Không tìm thấy địa điểm "' + arg + '"', true);
      return true;
    }
    if (head === '/say') {
      const m = arg.match(/^@(\S+)\s*([\s\S]*)$/);
      const cid = m && _ctx.resolveChar ? _ctx.resolveChar(m[1]) : null;
      if (!cid) { _toast('Cú pháp: /say @Vy <hướng nói>', true); return true; }
      const noteEl = _el('directorNoteInput');
      if (noteEl && m[2]) noteEl.value = m[2].trim();
      updateToggleBadge();
      _ctx.startTurn && _ctx.startTurn('', cid, 'đạo diễn chỉ định người nói');
      return true;
    }
    if (!SERVER_CMDS.includes(head)) return false;
    if (!_ctx || _ctx.isBusy?.()) return true;
    const sid = _ctx.getSessionId();
    const st0 = _ctx.getState();
    if (!sid || !st0 || st0.simulation_enabled !== true) {
      _toast('Lệnh đạo diễn chỉ chạy trên phiên mô phỏng V3 đã lưu.', true);
      return true;
    }
    if (_ctx.ensureSynced && !await _ctx.ensureSynced()) { _toast('Không đồng bộ được phiên.', true); return true; }
    try {
      const st = _ctx.getState();
      const r = await fetch('/api/group/director', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid, simulation_revision: st.simulation_revision || 0, command: text }),
      });
      const j = await r.json();
      if (!r.ok || j.error) throw new Error(j.error || ('HTTP ' + r.status));
      if (sid !== _ctx.getSessionId()) return true;
      if (j.state) _ctx.applyRemoteUpdate({ state: j.state, history: j.history });
      _toast(j.summary || 'Đã áp dụng');
    } catch (e) {
      _toast(e.message, true);
    }
    return true;
  }

  function init(ctx) {
    _ctx = ctx;
    const toggleBtn = _el('directorToggleBtn');
    const bar = _el('directorBar');
    if (toggleBtn && bar) {
      toggleBtn.onclick = () => {
        bar.classList.toggle('hidden');
        updateToggleBadge();
      };
    }
    const camSel = _el('cameraLocSelect');
    if (camSel) camSel.onchange = updateToggleBadge;
    const noteEl = _el('directorNoteInput');
    if (noteEl) noteEl.oninput = updateToggleBadge;
    const evBtn = _el('directorEventBtn');
    const evInput = _el('directorEventInput');
    if (evBtn && evInput) {
      evBtn.onclick = () => injectEvent(evInput.value);
      evInput.addEventListener('keydown', e => {
        if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); evBtn.click(); }
      });
    }
    refreshCameraOptions();
    updateToggleBadge();
  }

  window.RPLabDirector = {
    init,
    refreshCameraOptions,
    getPayload,
    consumeAfterCommit,
    injectEvent,
    runCommand,
  };
})();

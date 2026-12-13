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
  };
})();

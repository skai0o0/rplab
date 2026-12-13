(() => {
  'use strict';

  const MOODS = [
    ['normal', 'Bình thường'],
    ['cheerful', 'Vui vẻ / Thoải mái'],
    ['shy', 'Ngại ngùng / Thẹn'],
    ['annoyed', 'Cáu / Bực bội'],
    ['tense', 'Căng thẳng / Đề phòng'],
    ['intimate', 'Gần gũi / Thân mật'],
    ['sad', 'Buồn / Chùng xuống'],
  ];

  const GOALS = [
    ['auto', 'Tự động theo tính cách'],
    ['engage', 'Chủ động bắt chuyện'],
    ['deflect', 'Né tránh / Đánh trống lảng'],
    ['observe', 'Quan sát / Nghe ngóng'],
    ['confront', 'Đối chất / Làm rõ'],
    ['comfort', 'An ủi / Làm dịu'],
    ['tease', 'Trêu chọc / Cà khịa'],
  ];

  const PRESENCE = [
    ['present', 'Có mặt'],
    ['at_door', 'Ngoài cửa'],
    ['in_transit', 'Đang di chuyển'],
    ['absent', 'Vắng mặt'],
  ];

  let _ctx = null;
  let _activeTab = 'world';
  let _checkpoints = [];

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function _setStatus(msg, isErr) {
    const el = document.getElementById('gmStatus');
    if (!el) return;
    el.textContent = msg || '';
    el.style.color = isErr ? 'var(--err)' : 'var(--ok)';
  }

  function _actorsList(pack, state) {
    const out = [{ id: 'user', name: ((pack && pack.user && pack.user.name) || 'Người chơi') + ' (Bạn)' }];
    const chars = (pack && pack.characters) || {};
    for (const c of (pack && pack.cast) || []) {
      const cid = c.char_id || c.id;
      if (cid && chars[cid]) {
        out.push({ id: cid, name: (chars[cid].meta && chars[cid].meta.name) || cid });
      }
    }
    if (out.length === 1 && state && state.entities) {
      for (const k of Object.keys(state.entities)) {
        if (k !== 'user') out.push({ id: k, name: k });
      }
    }
    return out;
  }

  async function _callTimeline(action, extra) {
    if (!_ctx) return null;
    const st = _ctx.getState();
    const sid = _ctx.getSessionId();
    if (!sid || !st || st.simulation_enabled !== true) {
      _setStatus('Chỉ hỗ trợ trên phiên mô phỏng V3 đang lưu SQLite.', true);
      return null;
    }
    if (_ctx.isBusy?.() || (_ctx.ensureSynced && !await _ctx.ensureSynced()) || sid !== _ctx.getSessionId()) {
      throw new Error('Không thể đồng bộ phiên. Hãy thử lại khi lượt hiện tại kết thúc.');
    }
    const freshSt = _ctx.getState();
    const body = Object.assign({
      session_id: sid,
      simulation_revision: freshSt.simulation_revision || 0,
      action,
    }, extra || {});
    const r = await fetch('/api/group/timeline', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    const j = await r.json();
    if (!r.ok || j.error) {
      throw new Error(j.error || ('HTTP ' + r.status));
    }
    if (sid !== _ctx.getSessionId()) throw new Error('Phiên đã thay đổi.');
    if (Array.isArray(j.checkpoints)) _checkpoints = j.checkpoints;
    if (j.state) {
      _ctx.applyRemoteUpdate({ state: j.state, history: j.history, pack: j.pack });
    }
    return j;
  }

  function _renderWorldTab(body, pack, state) {
    const clk = state.clock || { day: 17, hour: 14, minute: 0 };
    const lwOn = !!(state.living_world && state.living_world.enabled);
    const caps = state.scene_capsules || [];
    const arcs = state.arc_summaries || [];
    body.innerHTML =
      `<div class="gm-card">`
      + `<h4>⏱ Đồng hồ &amp; Nhịp Thế giới</h4>`
      + `<div class="gm-grid3">`
      + `<div><label>Ngày</label><input id="gmDay" type="number" min="1" max="31" value="${esc(clk.day || 1)}"></div>`
      + `<div><label>Giờ</label><input id="gmHour" type="number" min="0" max="23" value="${esc(clk.hour ?? 12)}"></div>`
      + `<div><label>Phút</label><input id="gmMin" type="number" min="0" max="59" value="${esc(clk.minute ?? 0)}"></div>`
      + `</div>`
      + `<div class="gm-row" style="margin-top:8px;flex-wrap:wrap">`
      + `<button type="button" class="small" data-skip="5">+5 phút</button>`
      + `<button type="button" class="small" data-skip="15">+15 phút</button>`
      + `<button type="button" class="small" data-skip="60">+1 giờ</button>`
      + `<button type="button" class="small" id="gmNextMorningBtn">☀ Sáng hôm sau (07:30)</button>`
      + `<button type="button" class="small primary" id="gmSaveClockBtn" style="margin-left:auto">💾 Áp dụng giờ</button>`
      + `</div>`
      + `<div class="gm-row" style="margin-top:10px">`
      + `<label style="display:flex;align-items:center;gap:6px;margin:0"><input id="gmLwChk" type="checkbox"${lwOn ? ' checked' : ''}><span>Bật Living World (NPC nền tự hoạt động theo thời gian)</span></label>`
      + `<button type="button" class="small" id="gmResetFrameBtn" style="margin-left:auto">🔄 Reset Khung Tương tác</button>`
      + `</div>`
      + `</div>`
      + `<div class="gm-card">`
      + `<h4>🎬 Chốt Cảnh &amp; Nén Ký ức (Scene Consolidation)</h4>`
      + `<p style="font-size:12px;color:var(--muted);margin:0 0 8px">Đã nén tới lượt: <b>#${esc(state.summarized_upto || 0)}</b> · Scene Capsules: <b>${caps.length}</b> · Arc Summaries: <b>${arcs.length}</b>. Chốt cảnh sẽ đóng băng các lượt chưa nén thành Scene Capsule theo đúng người chứng kiến và dọn claim/agenda quá hạn.</p>`
      + `<button type="button" class="small primary" id="gmCloseSceneBtn">✂ Chốt Cảnh Hiện Tại Ngay</button>`
      + `</div>`;

    document.getElementById('gmSaveClockBtn').onclick = async () => {
      try {
        await _callTimeline('apply', {
          changes: {
            day: +document.getElementById('gmDay').value,
            hour: +document.getElementById('gmHour').value,
            minute: +document.getElementById('gmMin').value,
            living_world_enabled: !!document.getElementById('gmLwChk').checked,
          },
        });
        _setStatus('✓ Đã cập nhật đồng hồ & thế giới.');
        renderTab();
      } catch (e) { _setStatus(e.message, true); }
    };
    body.querySelectorAll('[data-skip]').forEach(btn => {
      btn.onclick = async () => {
        try {
          await _callTimeline('apply', { changes: { time_skip_minutes: +btn.dataset.skip } });
          _setStatus(`✓ Đã tua +${btn.dataset.skip} phút.`);
          renderTab();
        } catch (e) { _setStatus(e.message, true); }
      };
    });
    document.getElementById('gmNextMorningBtn').onclick = async () => {
      try {
        await _callTimeline('apply', { changes: { next_morning: true } });
        _setStatus('✓ Đã chuyển sang 07:30 sáng hôm sau.');
        renderTab();
      } catch (e) { _setStatus(e.message, true); }
    };
    document.getElementById('gmLwChk').onchange = async ev => {
      try {
        await _callTimeline('apply', { changes: { living_world_enabled: !!ev.target.checked } });
        _setStatus('✓ Đã lưu trạng thái Living World.');
      } catch (e) { _setStatus(e.message, true); }
    };
    document.getElementById('gmResetFrameBtn').onclick = async () => {
      try {
        await _callTimeline('apply', { changes: { reset_interaction_frame: true } });
        _setStatus('✓ Đã reset khung tương tác về mặc định.');
      } catch (e) { _setStatus(e.message, true); }
    };
    document.getElementById('gmCloseSceneBtn').onclick = async () => {
      try {
        const res = await _callTimeline('close_scene', {});
        const n = (res && res.consolidation && res.consolidation.added_capsules) ? res.consolidation.added_capsules.length : 0;
        _setStatus(`✓ Đã chốt cảnh (${n} Scene Capsule mới, đã dọn bộ nhớ cũ).`);
        renderTab();
      } catch (e) { _setStatus(e.message, true); }
    };
  }

  function _renderActorTab(body, pack, state) {
    const actors = _actorsList(pack, state);
    const locs = state.locations || (pack && pack.locations) || {};
    const selActor = body.dataset.actor || (actors[1] ? actors[1].id : 'user');
    const ent = (state.entities && state.entities[selActor]) || {};
    const phys = ent.physical_state || {};
    const physStr = Object.entries(phys).map(([k, v]) => `${k}: ${v}`).join('; ');

    const targets = actors.filter(a => a.id !== selActor);
    const relTarget = body.dataset.relTarget || (targets[0] ? targets[0].id : 'user');
    const edges = (state.relationships && state.relationships.edges) || {};
    const edge = ((edges[selActor] || {})[relTarget]) || { level: 50, trust: 50, friction: 0 };

    body.innerHTML =
      `<div class="gm-card">`
      + `<h4>🧍 Nhân vật &amp; Trạng thái Vật lý</h4>`
      + `<div class="gm-grid2">`
      + `<div><label>Nhân vật</label><select id="gmActorSel">${actors.map(a => `<option value="${esc(a.id)}"${a.id === selActor ? ' selected' : ''}>${esc(a.name)}</option>`).join('')}</select></div>`
      + `<div><label>Địa điểm</label><select id="gmLocSel">${Object.entries(locs).map(([lid, n]) => `<option value="${esc(lid)}"${lid === ent.location_id ? ' selected' : ''}>${esc((n && n.name) || lid)}</option>`).join('')}</select></div>`
      + `<div><label>Khu vực nhỏ (sub_zone)</label><input id="gmSubZone" value="${esc(ent.sub_zone || 'main_area')}"></div>`
      + `<div><label>Hiện diện</label><select id="gmPresSel">${PRESENCE.map(([k, l]) => `<option value="${k}"${k === ent.presence_mode ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></div>`
      + `<div><label>Tâm trạng</label><select id="gmMoodSel">${MOODS.map(([k, l]) => `<option value="${k}"${k === ent.mood ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></div>`
      + `<div><label>Mục tiêu phản ứng</label><select id="gmGoalSel">${GOALS.map(([k, l]) => `<option value="${k}"${k === ent.reaction_goal ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></div>`
      + `</div>`
      + `<div class="gm-grid2" style="margin-top:6px">`
      + `<div><label>Hoạt động hiện tại</label><input id="gmActivity" value="${esc(ent.activity || '')}" placeholder="vd: đang thu dọn tài liệu"></div>`
      + `<div><label>Trạng thái cơ thể / trang phục (key: val; ...)</label><input id="gmPhysState" value="${esc(physStr)}" placeholder="vd: trang_phuc: áo khoác; the_trang: mệt"></div>`
      + `</div>`
      + `<div style="margin-top:8px;text-align:right"><button type="button" class="small primary" id="gmSaveActorBtn">💾 Áp dụng cho nhân vật</button></div>`
      + `</div>`
      + (selActor !== 'user' || targets.length ? `<div class="gm-card">`
      + `<h4>💫 3 Trục Tâm lý Có Hướng (${esc((actors.find(a => a.id === selActor) || {}).name || selActor)} → đối phương)</h4>`
      + `<div><label>Hướng tới</label><select id="gmRelTargetSel">${targets.map(a => `<option value="${esc(a.id)}"${a.id === relTarget ? ' selected' : ''}>${esc(a.name)}</option>`).join('')}</select></div>`
      + `<div class="gm-grid3" style="margin-top:6px">`
      + `<div><label>Thân thiết (level: <b id="gmLvlVal">${edge.level ?? 50}</b>)</label><input id="gmLvl" type="range" min="0" max="100" value="${edge.level ?? 50}"></div>`
      + `<div><label>Tin tưởng (trust: <b id="gmTrustVal">${edge.trust ?? 50}</b>)</label><input id="gmTrust" type="range" min="0" max="100" value="${edge.trust ?? 50}"></div>`
      + `<div><label>Căng thẳng (friction: <b id="gmFricVal">${edge.friction ?? 0}</b>)</label><input id="gmFric" type="range" min="0" max="100" value="${edge.friction ?? 0}"></div>`
      + `</div>`
      + `<div style="margin-top:8px;text-align:right"><button type="button" class="small primary" id="gmSaveRelBtn">💾 Lưu 3 trục quan hệ</button></div>`
      + `</div>` : '');

    document.getElementById('gmActorSel').onchange = ev => {
      body.dataset.actor = ev.target.value;
      renderTab();
    };
    const relSel = document.getElementById('gmRelTargetSel');
    if (relSel) {
      relSel.onchange = ev => {
        body.dataset.relTarget = ev.target.value;
        renderTab();
      };
    }
    const bindRange = (id, lblId) => {
      const el = document.getElementById(id);
      if (el) el.oninput = () => { const l = document.getElementById(lblId); if (l) l.textContent = el.value; };
    };
    bindRange('gmLvl', 'gmLvlVal');
    bindRange('gmTrust', 'gmTrustVal');
    bindRange('gmFric', 'gmFricVal');

    document.getElementById('gmSaveActorBtn').onclick = async () => {
      try {
        const physObj = {};
        const oldKeys = Object.keys(phys);
        oldKeys.forEach(k => { physObj[k] = ''; });
        const rawPhys = document.getElementById('gmPhysState').value.trim();
        if (rawPhys) {
          for (const seg of rawPhys.split(/[;\n]+/)) {
            const idx = seg.indexOf(':');
            if (idx > 0) {
              const pk = seg.slice(0, idx).trim();
              const pv = seg.slice(idx + 1).trim();
              if (pk) physObj[pk] = pv;
            } else if (seg.trim()) {
              physObj['ghi_chu'] = seg.trim();
            }
          }
        }
        await _callTimeline('apply', {
          changes: {
            actor_id: selActor,
            location_id: document.getElementById('gmLocSel').value,
            sub_zone: document.getElementById('gmSubZone').value.trim() || 'main_area',
            presence_mode: document.getElementById('gmPresSel').value,
            mood: document.getElementById('gmMoodSel').value,
            reaction_goal: document.getElementById('gmGoalSel').value,
            activity: document.getElementById('gmActivity').value,
            physical_state: physObj,
          },
        });
        _setStatus('✓ Đã cập nhật trạng thái nhân vật.');
        renderTab();
      } catch (e) { _setStatus(e.message, true); }
    };

    const saveRel = document.getElementById('gmSaveRelBtn');
    if (saveRel) {
      saveRel.onclick = async () => {
        try {
          await _callTimeline('apply', {
            changes: {
              rel_src: selActor,
              rel_dst: relTarget,
              level: +document.getElementById('gmLvl').value,
              trust: +document.getElementById('gmTrust').value,
              friction: +document.getElementById('gmFric').value,
            },
          });
          _setStatus('✓ Đã lưu 3 trục quan hệ.');
          renderTab();
        } catch (e) { _setStatus(e.message, true); }
      };
    }
  }

  async function _renderMemoryTab(body, pack, state) {
    const actors = _actorsList(pack, state);
    const viewer = body.dataset.viewer || (actors[1] ? actors[1].id : 'user');
    body.innerHTML =
      `<div class="gm-card">`
      + `<h4>🧠 Soi Bộ nhớ &amp; Ranh giới Chứng kiến (Strict Viewer Filter)</h4>`
      + `<div class="gm-row">`
      + `<select id="gmViewerSel" style="flex:0 0 180px">${actors.map(a => `<option value="${esc(a.id)}"${a.id === viewer ? ' selected' : ''}>${esc(a.name)}</option>`).join('')}</select>`
      + `<input id="gmMemQuery" placeholder="Từ khóa tìm ký ức (để trống xem gần nhất)" value="${esc(body.dataset.query || '')}" style="flex:1">`
      + `<button type="button" class="small primary" id="gmInspectBtn">🔍 Soi ký ức</button>`
      + `</div>`
      + `<div id="gmMemResult" style="margin-top:8px;font-size:12px;color:var(--muted)">Đang tải…</div>`
      + `</div>`
      + `<div class="gm-card">`
      + `<h4>📌 Cấy Sự thật / Ký ức Mới (Scoped Fact Injection)</h4>`
      + `<input id="gmFactText" placeholder="vd: Kim Ngân thực ra đã nộp báo cáo từ tối qua.">`
      + `<div style="display:flex;gap:8px;flex-wrap:wrap;margin:6px 0;font-size:12px" id="gmKnownByWrap">`
      + `<label style="display:inline-flex;align-items:center;gap:4px;margin:0"><input type="checkbox" value="all"> <b>Tất cả (all)</b></label>`
      + actors.map(a => `<label style="display:inline-flex;align-items:center;gap:4px;margin:0"><input type="checkbox" value="${esc(a.id)}"${a.id === viewer ? ' checked' : ''}> ${esc(a.name)}</label>`).join('')
      + `</div>`
      + `<div style="text-align:right"><button type="button" class="small primary" id="gmInjectFactBtn">➕ Cấy sự thật</button></div>`
      + `</div>`;

    const runInspect = async () => {
      const box = document.getElementById('gmMemResult');
      if (!box) return;
      box.textContent = 'Đang truy vấn /api/group/memories…';
      try {
        const sid = _ctx.getSessionId();
        const r = await fetch('/api/group/memories', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            session_id: sid,
            viewer: document.getElementById('gmViewerSel').value,
            query: document.getElementById('gmMemQuery').value.trim(),
            options: _ctx.getOptions ? _ctx.getOptions() : {},
          }),
        });
        const j = await r.json();
        if (!r.ok || j.error) throw new Error(j.error || ('HTTP ' + r.status));
        const mems = j.memories || [];
        const bels = j.beliefs || [];
        const ag = j.agenda || [];
        const caps = j.scene_capsules || [];
        const arcs = j.arc_summaries || [];
        box.innerHTML =
          `<div><b>Tóm tắt dài hạn (${arcs.length}):</b></div>`
          + (arcs.length ? `<ul class="gm-list">${arcs.map(a => `<li>${esc(a.summary)}</li>`).join('')}</ul>` : '<div>(chưa có)</div>')
          + `<div><b>Scene Capsules được phép biết (${caps.length}):</b></div>`
          + (caps.length ? `<ul class="gm-list">${caps.map(c => `<li>[${esc(c.time_start)}–${esc(c.time_end)} · ${esc(c.location_name)}] ${esc(c.summary)}</li>`).join('')}</ul>` : '<div>(chưa có)</div>')
          + `<div style="margin-top:6px"><b>Ký ức khớp (${mems.length}):</b></div>`
          + (mems.length ? `<ul class="gm-list">${mems.slice(0, 8).map(m => `<li>[${esc(m.tier)}${m.turn_id ? ' #' + m.turn_id : ''}] ${esc(m.text)}</li>`).join('')}</ul>` : '<div>(không có)</div>')
          + `<div style="margin-top:6px"><b>Niềm tin (${bels.length}) &amp; Lịch hẹn (${ag.length}):</b></div>`
          + ((bels.length || ag.length) ? `<ul class="gm-list">${bels.slice(0, 6).map(b => `<li>[${esc(b.certainty)}] ${esc(b.subject)} ${esc(b.predicate)}: ${esc(b.value)}</li>`).join('')}${ag.map(a => `<li>[lịch hẹn] ${esc(a.text)}</li>`).join('')}</ul>` : '<div>(không có)</div>');
      } catch (e) {
        box.innerHTML = `<span style="color:var(--err)">${esc(e.message)}</span>`;
      }
    };

    document.getElementById('gmViewerSel').onchange = ev => { body.dataset.viewer = ev.target.value; runInspect(); };
    document.getElementById('gmInspectBtn').onclick = () => {
      body.dataset.query = document.getElementById('gmMemQuery').value.trim();
      runInspect();
    };
    document.getElementById('gmInjectFactBtn').onclick = async () => {
      const txt = document.getElementById('gmFactText').value.trim();
      if (!txt) { _setStatus('Hãy nhập nội dung sự thật cần cấy.', true); return; }
      const kb = Array.from(document.querySelectorAll('#gmKnownByWrap input:checked')).map(el => el.value);
      if (!kb.length) { _setStatus('Hãy chọn ít nhất 1 nhân vật được biết (known_by).', true); return; }
      try {
        await _callTimeline('apply', { changes: { fact: txt, known_by: kb } });
        _setStatus('✓ Đã cấy sự thật vào Hard Memory đúng phạm vi known_by.');
        document.getElementById('gmFactText').value = '';
        runInspect();
      } catch (e) { _setStatus(e.message, true); }
    };

    runInspect();
  }

  async function _renderTimelineTab(body) {
    body.innerHTML =
      `<div class="gm-card">`
      + `<h4>🕒 Tạo Checkpoint Mới</h4>`
      + `<div class="gm-row">`
      + `<input id="gmCpLabel" placeholder="Tên checkpoint (vd: Trước khi họp nhóm)" style="flex:1">`
      + `<button type="button" class="small primary" id="gmSaveCpBtn">📌 Lưu Checkpoint</button>`
      + `</div></div>`
      + `<div class="gm-card"><h4>📜 Danh sách Checkpoints</h4><div id="gmCpList">Đang tải…</div></div>`;

    const paintList = () => {
      const box = document.getElementById('gmCpList');
      if (!box) return;
      if (!_checkpoints.length) {
        box.innerHTML = '<div style="font-size:12px;color:var(--muted)">Chưa có checkpoint nào cho phiên này.</div>';
        return;
      }
      box.innerHTML = _checkpoints.slice().reverse().map(cp =>
        `<div class="gm-cp-row"><span><b>${esc(cp.label)}</b> <code style="font-size:11px;color:var(--muted)">${esc((cp.id || '').slice(0, 8))}</code></span>`
        + `<span style="display:flex;gap:6px">`
        + `<button type="button" class="small" data-restore="${esc(cp.id)}">⏪ Khôi phục</button>`
        + `<button type="button" class="small" data-branch="${esc(cp.id)}">🌿 Rẽ nhánh mới</button>`
        + `</span></div>`
      ).join('');
      box.querySelectorAll('[data-restore]').forEach(btn => {
        btn.onclick = async () => {
          if (!confirm('Khôi phục toàn bộ trạng thái & hội thoại về checkpoint này?')) return;
          try {
            await _callTimeline('restore', { checkpoint_id: btn.dataset.restore });
            _setStatus('✓ Đã khôi phục checkpoint.');
            paintList();
          } catch (e) { _setStatus(e.message, true); }
        };
      });
      box.querySelectorAll('[data-branch]').forEach(btn => {
        btn.onclick = async () => {
          const nm = prompt('Tên phiên nhánh mới:', 'Nhánh mới');
          if (nm === null) return;
          try {
            const res = await _callTimeline('branch', { checkpoint_id: btn.dataset.branch, label: nm.trim() || 'Nhánh mới' });
            _setStatus(`✓ Đã tạo nhánh mới (${res.branch_id}).`);
            if (_ctx.refreshSessions) _ctx.refreshSessions();
          } catch (e) { _setStatus(e.message, true); }
        };
      });
    };

    document.getElementById('gmSaveCpBtn').onclick = async () => {
      try {
        const lbl = document.getElementById('gmCpLabel').value.trim() || 'Checkpoint';
        await _callTimeline('checkpoint', { label: lbl });
        document.getElementById('gmCpLabel').value = '';
        _setStatus('✓ Đã tạo checkpoint.');
        paintList();
      } catch (e) { _setStatus(e.message, true); }
    };

    try {
      await _callTimeline('list', {});
      paintList();
    } catch (e) {
      const box = document.getElementById('gmCpList');
      if (box) box.innerHTML = `<span style="color:var(--err)">${esc(e.message)}</span>`;
    }
  }

  function renderTab() {
    if (!_ctx) return;
    const dlg = document.getElementById('godModeDlg');
    const body = document.getElementById('gmBody');
    const pack = _ctx.getPack();
    const state = _ctx.getState();
    if (!dlg || !body || !pack || !state) return;

    dlg.querySelectorAll('#gmTabs .tab-btn').forEach(b => {
      b.classList.toggle('on', b.dataset.tab === _activeTab);
    });
    if (_activeTab === 'world') _renderWorldTab(body, pack, state);
    else if (_activeTab === 'actor') _renderActorTab(body, pack, state);
    else if (_activeTab === 'memory') _renderMemoryTab(body, pack, state);
    else if (_activeTab === 'timeline') _renderTimelineTab(body);
  }

  function open(ctx) {
    _ctx = ctx;
    const pack = ctx.getPack();
    const state = ctx.getState();
    if (!pack || !state) {
      alert('Hãy nạp gói thế giới trước.');
      return;
    }
    if (state.simulation_enabled !== true) {
      alert('God Mode V3 chỉ hoạt động trên phiên mô phỏng V3.');
      return;
    }
    const dlg = document.getElementById('godModeDlg');
    if (!dlg) return;
    _setStatus('', false);
    dlg.querySelectorAll('#gmTabs .tab-btn').forEach(btn => {
      btn.onclick = () => {
        _activeTab = btn.dataset.tab;
        _setStatus('', false);
        renderTab();
      };
    });
    renderTab();
    if (!dlg.open) dlg.showModal();
  }

  function close() {
    const dlg = document.getElementById('godModeDlg');
    if (dlg && dlg.open) dlg.close();
  }

  window.RPLabGodMode = { open, renderTab, close };
})();

/* Turn X-Ray rendering helpers extracted from web/pages/group.html. */

function _fmtVal(v) {
  if (v === null || v === undefined) return '—';
  return typeof v === 'object' ? JSON.stringify(v) : String(v);
}

function renderZonesHtml(zi, isPreview) {
  if (!zi) return '<div style="color:var(--muted)">Chưa có dữ liệu 4 Zone.</div>';
  let cacheHtml = '';
  if (isPreview) {
    cacheHtml = `👁 <b>Xem trước lượt tiếp theo</b> · Zone 1–2: <b>${zi.prefix_tokens ?? 0}</b> tok (hash <code>${esc(zi.prefix_hash || '')}</code>) · Tổng ước lượng: <b>${zi.total_tokens ?? 0}</b> tok`;
  } else {
    const st = zi.cache_status;
    const badge = st === 'hit'
      ? `<span class="meta-pill hit">GIỮ NGUYÊN ✓</span> Prefix Zone 1–2 khớp hoàn toàn với lượt trước`
      : (st === 'miss'
        ? `<span class="meta-pill miss">ĐÃ ĐỔI ⚠</span> Zone 1–2 thay đổi (${esc(zi.prev_prefix_hash || '—')} → ${esc(zi.prefix_hash || '')})`
        : `<span class="meta-pill first">LƯỢT ĐẦU</span> Khởi tạo Prefix Cache`);
    cacheHtml = `${badge} · Zone 1–2: <b>${zi.prefix_tokens ?? 0}</b> tok (<code>${esc(zi.prefix_hash || '')}</code>) · Tổng Prompt: <b>${zi.total_tokens ?? 0}</b> tok`;
  }
  const zones = [
    ['zone-1', zi.z1],
    ['zone-2', zi.z2],
    ['zone-3', zi.z3],
    ['zone-4', zi.z4],
  ];
  return `<div class="cache-bar">${cacheHtml}</div>` + zones.map(([cls, z]) => {
    if (!z) return '';
    return `<details class="zone-box ${cls}" open><summary class="zone-hdr"><span>${esc(z.label || cls)}</span><span>~${z.tokens ?? 0} tokens</span></summary><pre class="zone-pre">${esc(z.text || '(trống)')}</pre></details>`;
  }).join('');
}

function renderDecisionsHtml(traces, isPreview) {
  if (isPreview) return '<div style="color:var(--muted)">Đang ở chế độ Xem trước — Pha 1 / Pha 4 / Pha 5 chưa chạy.</div>';
  if (!traces || !traces.length) return '<div style="color:var(--muted)">Không có Decision/Extractor Trace ở lượt này.</div>';
  return traces.map(dt => {
    const rows = (dt.rows || []).map(r => `<tr><td><code>${esc(r.key)}</code><br><small style="color:var(--muted)">${esc(r.type || '')}</small></td>`
      + `<td>${esc(r.question || '—')}</td>`
      + `<td><b>${esc(_fmtVal(r.answer))}</b></td>`
      + `<td>${r.threshold != null ? esc(String(r.threshold)) : '—'}</td>`
      + `<td>${esc(r.effect || '—')}</td></tr>`).join('');
    const meta = [dt.model, dt.secs != null ? dt.secs + 's' : null, dt.cost != null ? '$' + (+dt.cost).toFixed(5) : null].filter(Boolean).join(' · ');
    const ext = dt.extractor ? `<details style="margin-top:6px"><summary style="cursor:pointer;font-size:12px">Extractor JSON</summary><pre class="state-pre">${esc(JSON.stringify(dt.extractor, null, 2))}</pre></details>` : '';
    const stIn = dt.state != null ? `<details style="margin-top:6px"><summary style="cursor:pointer;font-size:12px">Xem state đầu vào của pha này</summary><pre class="state-pre">${esc(JSON.stringify(dt.state, null, 2))}</pre></details>` : '';
    return `<div class="trace-card"><h4><span>${esc(dt.phase || 'Decision')}</span><small style="color:var(--muted)">${esc(meta)}</small></h4>`
      + (rows ? `<table class="trace-tbl"><thead><tr><th>Biến</th><th>Câu hỏi</th><th>Trả về</th><th>Ngưỡng</th><th>Python thực thi</th></tr></thead><tbody>${rows}</tbody></table>` : '<div style="color:var(--muted);font-size:12px">Không có câu hỏi Decision.</div>')
      + ext + stIn + `</div>`;
  }).join('');
}

function renderDiffHtml(diff, isPreview) {
  if (isPreview) return '<div style="color:var(--muted)">Đang ở chế độ Xem trước — chưa có thay đổi trạng thái.</div>';
  if (!diff || !diff.length) return '<div style="color:var(--muted)">Không có biến trạng thái nào thay đổi ở lượt này.</div>';
  const rows = diff.map(d => `<tr class="diff-row"><td><b>${esc(d.label || d.key)}</b><br><small style="color:var(--muted)"><code>${esc(d.key)}</code></small></td>`
    + `<td class="diff-b"><pre style="margin:0;white-space:pre-wrap;font-size:11.5px">${esc(_fmtVal(d.before))}</pre></td>`
    + `<td class="diff-a"><pre style="margin:0;white-space:pre-wrap;font-size:11.5px">${esc(_fmtVal(d.after))}</pre></td></tr>`).join('');
  return `<table class="trace-tbl"><thead><tr><th>Trường</th><th>Trước lượt</th><th>Sau lượt</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function renderRawHtml(data, isPreview) {
  const reqs = isPreview ? { pass1: data.request_preview || { messages: data.messages } } : (data.requests || {});
  const p1 = reqs.pass1 ? JSON.stringify(reqs.pass1, null, 2) : '';
  const p2 = reqs.pass2 ? JSON.stringify(reqs.pass2, null, 2) : '';
  if (!p1 && !p2) return '<div style="color:var(--muted)">Không có Raw HTTP JSON.</div>';
  let html = '';
  if (p1) html += `<div style="margin-bottom:10px"><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b>${isPreview ? 'Request Body dự kiến' : 'Pass 1 (Writer)'}</b><button type="button" class="small" data-copy="p1">📋 Copy JSON</button></div><pre class="state-pre" style="max-height:460px">${esc(p1)}</pre></div>`;
  if (p2) html += `<div><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px"><b>Pass 2 (Sửa sau Gate)</b><button type="button" class="small" data-copy="p2">📋 Copy JSON</button></div><pre class="state-pre" style="max-height:460px">${esc(p2)}</pre></div>`;
  return html;
}

function renderABBoxHtml(ab) {
  if (!ab) return '';
  if (ab.loading) return `<div class="trace-card" style="border-color:#2563eb;margin-bottom:12px"><b>⏳ Đang chạy thử lại lượt #${ab.turn_id} bằng Prompt hiện tại...</b> <span style="color:var(--muted)">(không làm thay đổi hội thoại thật)</span></div>`;
  if (ab.error) return `<div class="trace-card" style="border-color:#dc2626;margin-bottom:12px"><b>Lỗi A/B Replay:</b> ${esc(ab.error)}</div>`;
  const orig = ab.original || {};
  const rep = ab.replay || {};
  const fmtUsage = u => u ? [u.provider, u.prompt_tokens != null && ('vào ' + u.prompt_tokens), u.completion_tokens != null && ('ra ' + u.completion_tokens), u.reasoning_tokens != null && ('suy nghĩ ' + u.reasoning_tokens), u.cost != null && ('$' + (+u.cost).toFixed(5))].filter(Boolean).join(' · ') : '';
  const fmtJudge = j => !j ? '' : `Gate: ${j.passed ? 'ĐẠT' : 'TRƯỢT'} (${j.secs ?? '?'}s)`;
  const fmtRounds = rs => (rs || []).map(r => `${r.round}: ${r.status === 'ok' ? 'chạy' : r.status === 'skipped' ? 'bỏ qua' : r.status}`
    + (r.reason ? ` (${r.reason})` : '') + (r.ms != null ? ` ${Math.round(r.ms)}ms` : '') + (r.questions ? ` · ${r.questions} câu` : '')).join(' | ');
  const fmtAppraisals = ap => Object.values(ap || {}).map(a => `${a.id}: ${a.stance} · mức ${a.intensity} · ${a.drive_kind}`
    + ` [${a.source}${a.escalated ? ', R3 ' + a.escalated : ''}]`).join('\n');
  const col = (title, obj) => `<div class="ab-col"><h4>${esc(title)}</h4>`
    + (obj.judge ? `<div style="font-size:11.5px;color:var(--muted);margin-bottom:4px">${esc(fmtJudge(obj.judge))}</div>` : '')
    + `<div class="ab-txt">${fmt(obj.final ?? obj.text ?? '')}</div>`
    + (obj.reasoning ? `<details class="meta" style="margin-top:6px"><summary>Suy nghĩ (reasoning)</summary><div style="white-space:pre-wrap">${esc(obj.reasoning)}</div></details>` : '')
    + (obj.usage ? `<div class="meta" style="margin-top:6px">${esc(fmtUsage(obj.usage))}</div>` : '')
    + (obj.decision_rounds && obj.decision_rounds.length ? `<div class="meta" style="margin-top:6px">Vòng decision: ${esc(fmtRounds(obj.decision_rounds))}</div>` : '')
    + (obj.appraisals && Object.keys(obj.appraisals).length ? `<details class="meta" style="margin-top:6px"><summary>Nội tâm từng NPC</summary><div style="white-space:pre-wrap">${esc(fmtAppraisals(obj.appraisals))}</div></details>` : '')
    + `</div>`;
  return `<div class="trace-card" style="border-color:#2563eb;margin-bottom:12px">`
    + `<h4><span>⚡ So sánh A/B (Lượt #${ab.turn_id} · Replay ${rep.secs ?? '?'}s · không đổi state thật)</span><button type="button" class="small" id="closeAbBtn">Ẩn so sánh</button></h4>`
    + `<div class="ab-grid">${col('A · Bản gốc đã lưu', orig)}${col('B · Chạy thử với Prompt & cài đặt hiện tại', rep)}</div>`
    + (rep.zones_info ? `<details style="margin-top:8px"><summary style="cursor:pointer;font-size:12px">Soi 4 Zone & Decision của bản Replay</summary><div style="margin-top:6px">${renderZonesHtml(rep.zones_info, true)}${renderDecisionsHtml(rep.decision_traces, false)}</div></details>` : '')
    + `</div>`;
}

/* Occupied-locations map renderer extracted from web/pages/group.html. */

function buildOccupiedMapHtml({
  pack,
  viewState,
  userLoc,
  coMat,
  readOnly,
  locationPath,
  castList,
  nameOf,
  speakerLabel,
  colorOf,
  esc,
}) {
  const SUBZONE_LABELS = { main_area: '', corner: 'góc phòng', doorway: 'gần cửa', window_balcony: 'ban công/cửa sổ' };
  const locsMap = Object.assign({}, (pack && pack.locations) || {}, (viewState && viewState.locations) || {});
  const entsMap = (viewState && viewState.entities) || {};
  const occBuckets = new Map();
  const ensureBucket = lid => {
    const key = lid || '__unmapped__';
    if (!occBuckets.has(key)) {
      const pathArr = lid ? locationPath(lid, viewState) : ['Ngoài cảnh / Chưa rõ'];
      const node = (lid && locsMap[lid]) || {};
      const uEnt = entsMap.user || {};
      occBuckets.set(key, {
        id: key,
        name: pathArr[pathArr.length - 1] || key,
        breadcrumb: pathArr.join(' > '),
        isHere: !!(lid && lid === userLoc && !uEnt.transit),
        dynamic: !!node.dynamic,
        present: [],
        atDoor: [],
        transit: [],
      });
    }
    return occBuckets.get(key);
  };

  const allActors = [{ id: 'user', isUser: true }, ...castList().map(c => ({ id: c.id, isUser: false }))];
  for (const act of allActors) {
    const ent = entsMap[act.id] || (act.isUser ? { location_id: userLoc } : {});
    const lid = ent.location_id || (act.isUser ? userLoc : (coMat.includes(act.id) ? userLoc : null));
    const tr = ent.transit && typeof ent.transit === 'object' ? ent.transit : null;
    const doorLid = typeof ent.at_door === 'string' ? ent.at_door : (ent.presence_mode === 'at_door' ? lid : null);
    const szLbl = SUBZONE_LABELS[ent.sub_zone] ?? (ent.sub_zone && ent.sub_zone !== 'main_area' ? ent.sub_zone : '');
    if (tr && (tr.to || lid)) {
      const toLid = tr.to || lid;
      const fromName = tr.from ? locationPath(tr.from, viewState).pop() : '';
      ensureBucket(toLid).transit.push({ id: act.id, isUser: act.isUser, fromName, rem: tr.remaining_min });
    } else if (doorLid) {
      ensureBucket(doorLid).atDoor.push({ id: act.id, isUser: act.isUser });
    } else if (lid) {
      ensureBucket(lid).present.push({ id: act.id, isUser: act.isUser, sz: szLbl, activity: ent.activity || '' });
    }
  }

  const activeBuckets = [...occBuckets.values()]
    .filter(b => b.present.length || b.atDoor.length || b.transit.length)
    .sort((a, b) => (b.isHere - a.isHere) || ((b.present.length + b.atDoor.length + b.transit.length) - (a.present.length + a.atDoor.length + a.transit.length)));

  return `<div style="margin-top:3px"><b>Địa điểm đang có người (${activeBuckets.length}):</b>`
    + `<div class="occ-map">${activeBuckets.map(b => {
      const pChips = b.present.map(p => {
        const metaBits = [p.sz, p.activity].filter(Boolean).join(' · ');
        const suffix = metaBits ? ` <span style="opacity:.75;font-weight:400">(${esc(metaBits)})</span>` : '';
        if (p.isUser) {
          return `<span class="chip on" title="Vị trí của bạn">${esc(nameOf('user'))} (Bạn)${suffix}</span>`;
        }
        const canPick = !readOnly && b.isHere;
        return `<span class="chip${canPick ? ' pick' : ''} ${b.isHere ? 'on' : ''}"${canPick ? ` data-cid="${esc(p.id)}" title="Bấm để gọi ${esc(speakerLabel(p.id))} nói lượt tiếp theo"` : ''} style="border-color:${colorOf(p.id)}55"><b style="color:${colorOf(p.id)}">${esc(speakerLabel(p.id))}</b>${suffix}</span>`;
      }).join('');
      const doorHtml = b.atDoor.length ? `<div class="occ-sub">🚪 Ngoài cửa: ${esc(b.atDoor.map(x => nameOf(x.id)).join(', '))}</div>` : '';
      const trHtml = b.transit.length ? `<div class="occ-sub">🚶 Đang tới: ${esc(b.transit.map(x => nameOf(x.id) + (x.fromName ? ' (từ ' + x.fromName + (x.rem != null ? ', còn ' + x.rem + 'p' : '') + ')' : '')).join(', '))}</div>` : '';
      return `<div class="occ-card${b.isHere ? ' here' : ''}">`
        + `<div class="occ-head"><span title="${esc(b.breadcrumb)}">📍 ${esc(b.breadcrumb)}</span>`
        + (b.isHere ? `<span class="occ-tag here">Tại đây</span>` : '')
        + (b.dynamic ? `<span class="occ-tag dyn">mới</span>` : '')
        + `</div>`
        + (pChips ? `<div class="chips" style="margin-top:2px">${pChips}</div>` : '')
        + doorHtml + trHtml
        + `</div>`;
    }).join('')}</div></div>`;
}

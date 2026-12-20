"""Unified engine validator and voice linter for char-v2, world-v2 and rplab-lore-1.

Single source of truth shared by the CLI validator (``.agents/skills/rplab-v4-creator/scripts/validate.py``)
and the FastAPI Creator Studio (``/v4/creator/verify``, ``/v4/creator/quick-fix``).
"""

from __future__ import annotations

import copy
import re
from typing import Any

from rplab.domains.pools import BARRIER_POOL, barrier_id
from rplab.epistemic import lorebook
from rplab.schemas.cards import FormatError, slug, validate_char_v2
from rplab.schemas.world import bootstrap_session, load_world
from rplab.world import laws

ID_RE = re.compile(r"^[a-z0-9_]+$")
CHANNELS = ("in_person", "dm_text", "group_text")
ELLIPSIS = re.compile(r"\.\.\.|…")
SOUND_WORDS = re.compile(r"phát âm|tròn chữ|ngữ điệu|giọng mũi", re.I)
FOREIGN_WORDS = {
    "Nam Bộ": re.compile(r"(?<!\w)(tớ|cậu|nhé|đấy|thế à|chứ lị)(?!\w)", re.I),
    "Bắc Bộ": re.compile(r"(?<!\w)(hông|nè|nha|dữ vậy|tui)(?!\w)", re.I),
}
SCHEDULE_SLOTS = ("morning", "afternoon", "evening", "night")


def _est_tokens(text: str) -> int:
    return int(len(text or "") / 3) + 1 if text else 0


class VerifyCollector:
    """Collect structured errors and warnings without duplicate error strings."""

    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []

    def add(
        self,
        level: str,
        code: str,
        message: str,
        *,
        at: str = "general",
        field: str = "",
        suggestion: str = "",
        fix: dict[str, Any] | None = None,
    ) -> None:
        if level == "err" and any(
            it["level"] == "err" and (message in it["message"] or it["message"] in message)
            for it in self.issues
        ):
            return
        self.issues.append({
            "level": level,
            "code": code,
            "at": at,
            "field": field,
            "message": message,
            "suggestion": suggestion,
            "fix": fix,
        })

    def err(self, code: str, message: str, **kw: Any) -> None:
        self.add("err", code, message, **kw)

    def warn(self, code: str, message: str, **kw: Any) -> None:
        self.add("warn", code, message, **kw)

    def report(self, stats: dict[str, Any] | None = None) -> dict[str, Any]:
        errors = [it["message"] for it in self.issues if it["level"] == "err"]
        warnings = [it["message"] for it in self.issues if it["level"] == "warn"]
        return {
            "ok": not errors,
            "errors": errors,
            "warnings": warnings,
            "issues": self.issues,
            "stats": stats or {},
        }


def _check_voice(voice: dict, col: VerifyCollector, label: str, at: str) -> None:
    if not isinstance(voice, dict):
        return
    modes = voice.get("modes") if isinstance(voice.get("modes"), dict) else {}
    ip = modes.get("in_person") if isinstance(modes.get("in_person"), dict) else {}
    raw_tics = ip.get("tics") if isinstance(ip.get("tics"), list) else []
    for idx, raw_t in enumerate(raw_tics):
        t = str(raw_t).strip().strip('"')
        if ELLIPSIS.search(t[:1] + t[-3:]):
            col.warn(
                "voice_tic_ellipsis",
                f"{label}: tic {t!r} có dấu ba chấm ở đầu/cuối; Writer sẽ chèn \"...\" khắp lời thoại. Viết thành câu trọn vẹn.",
                at=at,
                field="voice.modes.in_person.tics",
                suggestion="Cắt dấu ... ở đầu/cuối câu cửa miệng.",
                fix={"label": "Cắt dấu ... ở câu cửa miệng", "op": "strip_tic_ellipsis", "at": at, "index": idx},
            )
    raw_samples = ip.get("samples") if isinstance(ip.get("samples"), list) else []
    samples = [str(x) for x in raw_samples]
    if sum(len(ELLIPSIS.findall(x)) for x in samples) > 1:
        col.warn(
            "voice_sample_ellipsis_count",
            f"{label}: câu mẫu in_person có nhiều dấu ba chấm; cả bộ chỉ nên có tối đa một chỗ ngập ngừng.",
            at=at,
            field="voice.modes.in_person.samples",
            suggestion="Giữ tối đa 1 dấu ba chấm trong toàn bộ 3 câu mẫu.",
        )
    if any(x.lstrip('"“ ').startswith(("…", "...")) for x in samples):
        col.warn(
            "voice_sample_leading_ellipsis",
            f"{label}: câu mẫu mở đầu bằng dấu ba chấm; giao diện hiểu dòng mở đầu bằng \"… \" là ý nghĩ thầm.",
            at=at,
            field="voice.modes.in_person.samples",
            suggestion="Xóa dấu ba chấm ở đầu câu thoại mẫu.",
        )
    for field_name, text in (("tone", voice.get("tone")), ("modes.in_person.style", ip.get("style"))):
        if text and SOUND_WORDS.search(str(text)):
            col.warn(
                "voice_sound_description",
                f"{label}: voice.{field_name} mô tả phát âm/ngữ điệu, chữ viết không thể hiện được. Đưa từ ngữ thật vào samples.",
                at=at,
                field=f"voice.{field_name}",
                suggestion="Thay bằng mô tả nhịp câu/thái độ và thể hiện giọng bằng từ thật trong câu mẫu.",
            )
    dialect = str(voice.get("dialect") or "")
    clash = FOREIGN_WORDS.get(dialect)
    if clash:
        hits = sorted({
            m.group(1).lower()
            for x in samples + [str(t) for t in raw_tics]
            for m in clash.finditer(x)
        })
        if hits:
            col.warn(
                "dialect_clash",
                f"{label}: dialect {dialect} nhưng câu mẫu dùng {', '.join(hits)}. Sửa câu mẫu, hoặc ghi lý do nói khác vùng vào voice.tone.",
                at=at,
                field="voice.modes.in_person.samples",
                suggestion=f"Đổi các từ {', '.join(hits)} sang từ đúng chất {dialect}.",
            )


def _check_char_into(c: dict, col: VerifyCollector, *, where: str = "", at: str = "char") -> None:
    p = where or str((c.get("id") if isinstance(c, dict) else None) or "?")
    if not isinstance(c, dict):
        col.err("char_not_object", f"{p}: dữ liệu nhân vật phải là object JSON.", at=at)
        return
    try:
        validate_char_v2(c)
    except (FormatError, TypeError, AttributeError) as exc:
        msg = str(exc)
        fix = None
        if "fictional" in msg:
            fix = {"label": "Đặt fictional = true", "op": "set_fictional_true", "at": at}
        elif "id chỉ gồm" in msg:
            fix = {"label": "Chuẩn hóa id", "op": "slugify_char_id", "at": at}
        col.err("char_schema", f"{p}: {msg}", at=at, fix=fix)
        return

    meta = c.get("meta") if isinstance(c.get("meta"), dict) else {}
    core = c.get("core") if isinstance(c.get("core"), dict) else {}
    age = meta.get("age")
    if not isinstance(age, int) or isinstance(age, bool):
        col.warn(
            "char_age_int",
            f"{p}: meta.age nên là số nguyên",
            at=at,
            field="meta.age",
        )
    elif age < 18:
        col.warn(
            "char_under_18",
            f"{p}: dưới 18 tuổi, engine sẽ chặn mọi nội dung lãng mạn/tình dục khi nhân vật có mặt",
            at=at,
            field="meta.age",
        )

    one_liner = str(core.get("one_liner") or "")
    if len(one_liner) > 140:
        col.warn(
            "char_one_liner_len",
            f"{p}: core.one_liner dài {len(one_liner)} ký tự (nên ≤ 140, nằm ở Zone 1 mọi lượt)",
            at=at,
            field="core.one_liner",
            fix={"label": "Cắt gọn xuống 140 ký tự", "op": "trim_one_liner", "at": at},
        )
    if not meta.get("aliases"):
        col.warn(
            "char_missing_aliases",
            f"{p}: chưa có meta.aliases (tên gọi tắt giúp engine nhận ra ai đang được nhắc)",
            at=at,
            field="meta.aliases",
        )

    voice = c.get("voice") if isinstance(c.get("voice"), dict) else {}
    modes = voice.get("modes") if isinstance(voice.get("modes"), dict) else {}
    for mode in ("in_person", "texting"):
        m_obj = modes.get(mode) if isinstance(modes.get(mode), dict) else {}
        s_list = m_obj.get("samples") if isinstance(m_obj.get("samples"), list) else []
        n = len(s_list)
        if n < 3:
            col.warn(
                "voice_samples_count",
                f"{p}: voice.modes.{mode}.samples có {n} câu (nên 3)",
                at=at,
                field=f"voice.modes.{mode}.samples",
            )
    _check_voice(voice, col, p, at)

    mods = c.get("modules") if isinstance(c.get("modules"), list) else []
    if len(mods) > 3:
        col.warn(
            "char_modules_count",
            f"{p}: {len(mods)} module (thường 0–3 là đủ; chỉ giữ những điều cụ thể cần bật đúng lúc)",
            at=at,
            field="modules",
        )
    mids = [m.get("id") for m in mods if isinstance(m, dict)]
    for idx, m in enumerate(mods):
        if not isinstance(m, dict):
            col.err("module_not_object", f"{p}.modules[{idx}]: phải là object", at=at, field="modules")
            continue
        mid = m.get("id") or "?"
        if not ID_RE.match(str(mid)):
            col.err("module_id_invalid", f"{p}.modules[{mid}]: id chỉ gồm a-z, 0-9, _", at=at, field="modules")
        if mids.count(mid) > 1:
            col.err("module_id_dup", f"{p}.modules: trùng id {mid}", at=at, field="modules")
        content = str(m.get("content") or "")
        if len(content) > 300:
            col.warn(
                "module_content_len",
                f"{p}.modules[{mid}]: content dài {len(content)} ký tự (nên ≤ 300, tách thành nhiều module)",
                at=at,
                field="modules",
            )
        if m.get("activation") == "keyword" and not m.get("keywords"):
            col.err(
                "module_missing_keywords",
                f"{p}.modules[{mid}]: activation keyword nhưng không có keywords",
                at=at,
                field="modules",
            )
    crit = sum(1 for m in mods if isinstance(m, dict) and m.get("activation") == "director_critical")
    if crit > 2:
        col.warn(
            "module_director_critical_count",
            f"{p}: {crit} module director_critical (tối đa 2, mỗi cái thêm câu hỏi cho Decision)",
            at=at,
            field="modules",
        )


def verify_char(c: dict) -> dict[str, Any]:
    """Validate and voice-lint a standalone ``char-v2`` character card."""
    col = VerifyCollector()
    cd = c if isinstance(c, dict) else {}
    _check_char_into(c, col, where=str(cd.get("id") or "?"), at="general")
    core = cd.get("core") if isinstance(cd.get("core"), dict) else {}
    voice = cd.get("voice") if isinstance(cd.get("voice"), dict) else {}
    modes = voice.get("modes") if isinstance(voice.get("modes"), dict) else {}
    ip = modes.get("in_person") if isinstance(modes.get("in_person"), dict) else {}
    mods = cd.get("modules") if isinstance(cd.get("modules"), list) else []
    pers = core.get("personality") if isinstance(core.get("personality"), list) else []
    samples = ip.get("samples") if isinstance(ip.get("samples"), list) else []
    profile_text = "\n".join([
        str(core.get("one_liner") or ""),
        "\n".join(str(x) for x in pers),
        str(core.get("values") or ""),
        str(voice.get("tone") or ""),
        "\n".join(str(x) for x in samples),
    ])
    stats = {
        "modules": len(mods),
        "est_profile_tokens": _est_tokens(profile_text),
    }
    return col.report(stats)


def verify_world(w: dict) -> dict[str, Any]:
    """Validate and lint a ``world-v2`` definition (plus all embedded characters)."""
    col = VerifyCollector()
    if not isinstance(w, dict):
        col.err("world_not_object", "Thế giới phải là một object JSON.", at="general")
        return col.report()

    raw_cast = w.get("cast")
    if raw_cast is not None and not isinstance(raw_cast, list):
        col.err("world_cast_type", "cast phải là mảng danh sách nhân vật.", at="chars")
        cast: list[Any] = []
    else:
        cast = raw_cast or []

    raw_chars = w.get("characters")
    if raw_chars is not None and not isinstance(raw_chars, dict):
        col.err("world_characters_type", "characters phải là object map {char_id: char_v2}.", at="chars")
        chars_map: dict[str, Any] = {}
    else:
        chars_map = raw_chars or {}

    raw_locs = w.get("locations")
    if raw_locs is not None and not isinstance(raw_locs, dict):
        col.err("world_locations_type", "locations phải là object map {loc_id: {...}}.", at="places")
        locs: dict[str, Any] = {}
    else:
        locs = raw_locs or {}

    raw_lore = w.get("lore")
    if raw_lore is not None and not isinstance(raw_lore, list):
        col.err("world_lore_type", "lore phải là mảng danh sách mục lore.", at="lore")
        lore_list: list[Any] = []
    else:
        lore_list = raw_lore or []

    cast_index = {c.get("char_id"): i for i, c in enumerate(cast) if isinstance(c, dict) and c.get("char_id")}

    for cid, c in chars_map.items():
        if isinstance(c, dict):
            at = f"char:{cast_index[cid]}" if cid in cast_index else "chars"
            _check_char_into(c, col, where=f"characters.{cid}", at=at)
            if c.get("id") and c["id"] != cid:
                col.err(
                    "char_id_key_mismatch",
                    f"characters.{cid}: id bên trong là {c['id']}, phải trùng khóa",
                    at=at,
                    field="id",
                )
        else:
            col.err("char_not_object", f"characters.{cid}: phải là object JSON.", at="chars")

    try:
        pack, warnings = load_world(w)
    except (FormatError, ValueError, TypeError, KeyError, AttributeError) as exc:
        col.err("world_load_error", str(exc), at="general")
        pack, warnings = None, []
    for x in warnings:
        col.warn("world_load_warning", x, at="general")

    if not ID_RE.match(str(w.get("id") or "")):
        col.err(
            "world_id_invalid",
            "id của world chỉ gồm a-z, 0-9, _",
            at="general",
            field="meta.name",
            fix={"label": "Chuẩn hóa id thế giới", "op": "slugify_world_id", "at": "general"},
        )
    meta = w.get("meta") if isinstance(w.get("meta"), dict) else {}
    if w.get("meta") is not None and not isinstance(w.get("meta"), dict):
        col.err("world_meta_type", "meta phải là object JSON.", at="general")
    if not str(meta.get("name") or "").strip():
        col.err("world_missing_name", "Thế giới chưa có tên.", at="general", field="meta.name")

    rules = w.get("rules") if isinstance(w.get("rules"), dict) else {}
    style_txt = str(rules.get("writing_style") or "")
    if len(style_txt) > 500:
        col.warn(
            "world_writing_style_len",
            "rules.writing_style dài hơn 500 ký tự",
            at="general",
            field="rules.writing_style",
        )

    raw_laws = rules.get("world_laws")
    defined_roles: set[str] = set()
    if raw_laws is not None:
        if not isinstance(raw_laws, dict):
            col.err("world_laws_type", "rules.world_laws phải là object JSON.", at="general", field="rules.world_laws")
        else:
            raw_roles = raw_laws.get("roles")
            if isinstance(raw_roles, dict):
                defined_roles = {str(k).strip().lower() for k in raw_roles if str(k).strip()}
            raw_access = raw_laws.get("access_rules")
            if raw_access is not None and not isinstance(raw_access, list):
                col.err("world_laws_access_type", "rules.world_laws.access_rules phải là danh sách.", at="general", field="rules.world_laws")
            for r_idx, r_item in enumerate(raw_access if isinstance(raw_access, list) else []):
                if not isinstance(r_item, dict):
                    col.err("world_law_not_object", f"world_laws.access_rules[{r_idx}] phải là object.", at="general")
                    continue
                r_lbl = str(r_item.get("label") or r_item.get("id") or f"#{r_idx + 1}")
                kind = r_item.get("kind")
                if kind not in laws.VALID_KINDS:
                    col.err("world_law_kind", f"Luật '{r_lbl}': kind phải là {', '.join(laws.VALID_KINDS)}.", at="general")
                enf = r_item.get("enforcement") or "block"
                if enf not in laws.VALID_ENFORCEMENTS:
                    col.err("world_law_enforcement", f"Luật '{r_lbl}': enforcement phải là block hoặc violation.", at="general")
                hrs = r_item.get("hours")
                if hrs is not None:
                    ok_hrs = (
                        isinstance(hrs, (list, tuple)) and len(hrs) == 2
                        and all(isinstance(h, int) and not isinstance(h, bool) and 0 <= h <= 24 for h in hrs)
                    )
                    if not ok_hrs:
                        col.err("world_law_hours", f"Luật '{r_lbl}': hours phải là [giờ_bắt_đầu, giờ_kết_thúc] (0–24).", at="general")
                r_locs = r_item.get("locations")
                for lid_ref in (r_locs if isinstance(r_locs, list) else []):
                    if not isinstance(lid_ref, str) or lid_ref not in locs:
                        col.err("world_law_loc_missing", f"Luật '{r_lbl}': địa điểm '{lid_ref}' không tồn tại.", at="general")
                if defined_roles:
                    for field_r in ("allow_roles", "deny_roles", "enforcers"):
                        for role_ref in laws.norm_role_list(r_item.get(field_r)):
                            if role_ref not in defined_roles:
                                col.warn("world_law_unknown_role", f"Luật '{r_lbl}' ({field_r}): vai '{role_ref}' chưa khai báo trong world_laws.roles.", at="general")

    if defined_roles:
        user_obj = w.get("user") if isinstance(w.get("user"), dict) else {}
        for u_role in laws.norm_role_list(user_obj.get("social_role")):
            if u_role not in defined_roles:
                col.warn("user_unknown_role", f"user.social_role: vai '{u_role}' chưa khai báo trong world_laws.roles.", at="general")

    if not locs:
        col.err("world_no_locations", "Chưa có địa điểm nào.", at="places")
    if len(locs) > 20:
        col.warn(
            "world_locations_count",
            f"locations có {len(locs)} nơi; 5–15 nơi cảnh thật sự diễn ra là đủ, engine tự tạo nơi mới khi cần",
            at="places",
        )
    if len(lore_list) > 8:
        col.warn("world_lore_count", f"lore có {len(lore_list)} mục; thường 2–6 mục là đủ", at="lore")

    if locs:
        roots = [str(k) for k, v in locs.items() if not (v if isinstance(v, dict) else {}).get("parent")]
        if len(roots) != 1:
            col.err(
                "world_location_roots",
                f"locations phải có đúng 1 node gốc (parent null), đang có {len(roots)}: {', '.join(roots)}",
                at="places",
            )

    lore_ids = {e.get("id") for e in lore_list if isinstance(e, dict)}
    for lid, node in locs.items():
        node = node if isinstance(node, dict) else {}
        if not isinstance(lid, str) or not ID_RE.match(lid):
            col.err("loc_id_invalid", f"locations.{lid}: id chỉ gồm a-z, 0-9, _", at="places")
        par = node.get("parent")
        if par and (not isinstance(par, str) or par not in locs):
            col.err("loc_parent_missing", f"locations.{lid}.parent: {par} không tồn tại", at="places")
        seen, cur = set(), lid
        while isinstance(cur, str) and cur in locs and cur not in seen:
            seen.add(cur)
            cur_node = locs[cur]
            cur = cur_node.get("parent") if isinstance(cur_node, dict) else None
        if cur in seen:
            col.err("loc_parent_cycle", f"locations.{lid}: parent tạo thành vòng lặp", at="places")
        tags = node.get("tags") if isinstance(node.get("tags"), list) else []
        if "public" in tags and "private_possible" in tags:
            col.warn(
                "loc_public_private_clash",
                f"locations.{lid}: vừa public vừa private_possible (public thắng, xưng hô riêng tư không bao giờ bật)",
                at="places",
                suggestion="Gỡ nhãn public nếu muốn cho phép xưng hô riêng tư tại đây.",
                fix={"label": "Gỡ nhãn public", "op": "remove_public_tag", "at": "places", "location_id": lid},
            )
        lore_refs = node.get("lore_ids") if isinstance(node.get("lore_ids"), list) else []
        for x in lore_refs:
            if not isinstance(x, str) or x not in lore_ids:
                col.err("loc_lore_missing", f"locations.{lid}.lore_ids: {x} không có trong lore", at="places")
        for who in node.get("owners") if isinstance(node.get("owners"), list) else []:
            if who != "user" and who not in chars_map:
                col.err("loc_owner_missing", f"locations.{lid}.owners: {who} không phải nhân vật trong thế giới", at="places")
        for kind in ("adjacent", "routes"):
            edges_list = node.get(kind) if isinstance(node.get(kind), list) else []
            for e in edges_list:
                to = e.get("to") if isinstance(e, dict) else e
                if not isinstance(to, str) or to not in locs:
                    col.err("loc_link_missing", f"locations.{lid}.{kind}: {to} không tồn tại", at="places")
                if kind == "adjacent" and isinstance(e, dict) and e.get("barrier") and not barrier_id(e["barrier"]):
                    col.err(
                        "loc_barrier_invalid",
                        f"locations.{lid}.adjacent: barrier {e['barrier']} không hợp lệ ({', '.join(BARRIER_POOL)})",
                        at="places",
                    )

    ids = [e.get("id") for e in lore_list if isinstance(e, dict)]
    for idx_l, e in enumerate(lore_list):
        if not isinstance(e, dict):
            col.err("lore_not_object", f"lore[{idx_l}]: phải là object JSON", at="lore")
            continue
        eid = e.get("id") or "?"
        if ids.count(eid) > 1:
            col.err("lore_id_dup", f"lore: trùng id {eid}", at="lore")
        act = e.get("activation") or ("keyword" if e.get("keys") else "director")
        if act == "keyword" and not e.get("keys"):
            col.err("lore_missing_keys", f"lore[{eid}]: activation keyword nhưng không có keys", at="lore")
        if act == "director" and not str(e.get("when") or "").strip():
            col.warn("lore_missing_when", f"lore[{eid}]: activation director nên có when (câu hỏi Decision dùng để bật)", at="lore")

    if not cast:
        col.err("world_no_cast", "Chưa có nhân vật nào.", at="chars")

    people = set(chars_map) | {c.get("char_id") for c in cast if isinstance(c, dict) and isinstance(c.get("char_id"), str)}
    for idx, c in enumerate(cast):
        if not isinstance(c, dict):
            col.err("cast_not_object", f"cast[{idx}]: phải là object JSON", at="chars")
            continue
        cid = c.get("char_id")
        at = f"char:{idx}"
        sl = c.get("start_location")
        if not sl:
            col.warn("cast_missing_start_loc", f"cast.{cid}: chưa có start_location", at=at, field="start_location")
        elif not isinstance(sl, str) or sl not in locs:
            col.err("cast_invalid_start_loc", f"cast.{cid}.start_location: {sl} không tồn tại", at=at, field="start_location")
        if len(str(c.get("goal") or "").split()) > 25:
            col.warn("cast_goal_len", f"cast.{cid}.goal: nên là 1 câu ngắn (việc nền dễ gác lại)", at=at, field="goal")
        sched = c.get("schedule_hint")
        if sched is not None and not isinstance(sched, dict):
            col.err("cast_schedule_type", f"cast.{cid}.schedule_hint: phải là {{buổi: id địa điểm}}", at=at, field="schedule_hint")
        for slot, loc in (sched.items() if isinstance(sched, dict) else ()):
            if slot not in SCHEDULE_SLOTS:
                col.err("cast_schedule_slot", f"cast.{cid}.schedule_hint.{slot}: buổi chỉ là morning, afternoon, evening, night", at=at, field="schedule_hint")
            elif not isinstance(loc, str) or loc not in locs:
                col.err("cast_schedule_loc", f"cast.{cid}.schedule_hint.{slot}: {loc} không tồn tại", at=at, field="schedule_hint")
        raw_secrets = c.get("secrets")
        if raw_secrets is not None and not isinstance(raw_secrets, list):
            col.err("secret_type_invalid", f"cast.{cid}.secrets: phải là danh sách object", at=at, field="secrets")
            raw_secrets = []
        for s_idx, s in enumerate(raw_secrets or []):
            if not isinstance(s, dict):
                col.err("secret_not_object", f"cast.{cid}.secrets[{s_idx}]: phải là object {{id, text, known_by, reveal_when}}", at=at, field="secrets")
                continue
            if not s.get("known_by"):
                col.err("secret_missing_known_by", f"cast.{cid}.secrets[{s.get('id')}]: thiếu known_by", at=at, field="secrets")
            if not s.get("reveal_when"):
                col.warn("secret_missing_reveal_when", f"cast.{cid}.secrets[{s.get('id')}]: thiếu reveal_when", at=at, field="secrets")
        if defined_roles:
            for c_role in laws.norm_role_list(c.get("social_role")):
                if c_role not in defined_roles:
                    col.warn("cast_unknown_role", f"cast.{cid}.social_role: vai '{c_role}' chưa khai báo trong world_laws.roles.", at=at, field="social_role")

    allowed = people | {"user", "all"}
    rel = w.get("relationships") if isinstance(w.get("relationships"), dict) else {}
    raw_edges = rel.get("edges")
    if raw_edges is not None and not isinstance(raw_edges, dict):
        col.err("rel_edges_type", "relationships.edges phải là object map {<src>: {<dst>: {...}}}.", at="rel")
        edges_map: dict[str, Any] = {}
    else:
        edges_map = raw_edges or {}
    for a, row in edges_map.items():
        if a not in allowed:
            col.err("rel_src_unknown", f"relationships.edges.{a}: không phải nhân vật hay user", at="rel")
        if not isinstance(row, dict):
            col.err("rel_row_not_object", f"relationships.edges.{a}: phải là object map", at="rel")
            continue
        for b, edge in row.items():
            if b not in allowed:
                col.err("rel_dst_unknown", f"relationships.edges.{a}.{b}: không phải nhân vật hay user", at="rel")
            if not isinstance(edge, dict):
                col.err("rel_edge_not_object", f"relationships.edges.{a}.{b}: phải là object JSON", at="rel")
                continue
            tag = str(edge.get("tag") or "")
            if len(tag) > 140:
                col.warn(
                    "rel_tag_len",
                    f"relationships.edges.{a}.{b}.tag dài {len(tag)} ký tự; tag hiện ở mọi lượt hai người có mặt, giữ một câu ngắn",
                    at="rel",
                )
            d_obj = edge.get("default") if isinstance(edge.get("default"), dict) else {}
            if not d_obj.get("ref_3rd"):
                col.warn(
                    "rel_missing_ref3rd",
                    f"relationships.edges.{a}.{b}: thiếu default.ref_3rd",
                    at="rel",
                    fix={"label": "Điền tự động ref_3rd", "op": "fill_ref_3rd", "at": "rel", "src": a, "dst": b},
                )

    facts = w.get("initial_facts") if isinstance(w.get("initial_facts"), list) else []
    for f in facts:
        if not isinstance(f, dict):
            col.err("init_fact_not_object", "initial_facts: mỗi mục phải là object JSON", at="opening")
            continue
        if len(str(f.get("text") or "").split()) >= 25:
            col.warn("init_fact_len", f"initial_facts[{f.get('id')}]: text nên dưới 25 từ", at="opening")
        kb_list = f.get("known_by") if isinstance(f.get("known_by"), list) else []
        for k in kb_list:
            if not isinstance(k, str) or k not in allowed:
                col.err("init_fact_known_by", f"initial_facts[{f.get('id')}].known_by: {k} không tồn tại", at="opening")

    op = w.get("opening") if isinstance(w.get("opening"), dict) else {}
    if op.get("user_start_location") and (not isinstance(op["user_start_location"], str) or op["user_start_location"] not in locs):
        col.err("opening_loc_missing", f"opening.user_start_location: {op['user_start_location']} không tồn tại", at="opening")
    elif not op.get("user_start_location"):
        col.warn("opening_loc_empty", "Chưa chọn vị trí bắt đầu của người chơi.", at="opening")
    if not str(op.get("narration") or "").strip():
        col.warn("opening_narration_empty", "Chưa có lời dẫn mở đầu.", at="opening")
    if op.get("channel_type") and op["channel_type"] not in CHANNELS:
        col.err("opening_channel_invalid", f"opening.channel_type phải là {', '.join(CHANNELS)}", at="opening")

    if pack is not None:
        try:
            bootstrap_session(pack)
        except Exception as exc:  # noqa: BLE001
            col.err("world_bootstrap_error", f"Không tạo được phiên từ world này: {exc}", at="general")

    const_lore_tokens = sum(
        _est_tokens(str(e.get("content") or ""))
        for e in lore_list
        if isinstance(e, dict) and e.get("activation") == "constant"
    )
    stats = {
        "chars": len(cast),
        "locations": len(locs),
        "lore_count": len(lore_list),
        "est_always_lore_tokens": const_lore_tokens,
    }
    return col.report(stats)


def verify_lorebook(obj: dict, world: dict | None = None) -> dict[str, Any]:
    """Validate an ``rplab-lore-1`` book and cross-check IDs against an optional world."""
    col = VerifyCollector()
    book, errors, warnings = lorebook.parse_book(obj)
    for e in errors:
        col.err("lorebook_schema", e, at="lore")
    for x in warnings:
        col.warn("lorebook_warn", x, at="lore")
    if not book:
        return col.report()
    if world:
        chars, locs = set(world.get("characters") or {}), set(world.get("locations") or {})
        for e in book["entries"]:
            for c in e["chars"]:
                if c not in chars:
                    col.warn("lorebook_unknown_char", f"{e['id']}: char:{c} không có trong world {world.get('id')}", at="lore")
            for loc in e["locs"]:
                if loc not in locs:
                    col.warn("lorebook_unknown_loc", f"{e['id']}: loc:{loc} không có trong world {world.get('id')}", at="lore")
            for k in e["known_by"]:
                if k not in chars | {"all", "user"}:
                    col.warn("lorebook_unknown_viewer", f"{e['id']}: known_by {k} không có trong world {world.get('id')}", at="lore")
    total = sum(lorebook.est_tokens(e["content"]) for e in book["entries"] if e["on"] == "always")
    if total > lorebook.DEFAULT_BUDGET // 2:
        col.warn(
            "lorebook_always_budget",
            f"Các mục always tốn ~{total} token mỗi lượt, hơn nửa ngân sách {lorebook.DEFAULT_BUDGET}",
            at="lore",
        )
    return col.report({"entries": len(book["entries"]), "est_always_lore_tokens": total})


def apply_quick_fix(kind: str, data: dict, fix: dict) -> dict:
    """Apply a deterministic mechanical quick-fix descriptor onto a copy of ``data``."""
    out = copy.deepcopy(data if isinstance(data, dict) else {})
    op = (fix or {}).get("op")
    at = str((fix or {}).get("at") or "")

    def _target_char() -> dict | None:
        if kind == "char":
            return out
        if at.startswith("char:"):
            try:
                idx = int(at.split(":", 1)[1])
                cid = (out.get("cast") or [])[idx].get("char_id")
                return (out.get("characters") or {}).get(cid)
            except Exception:
                return None
        return None

    if op == "strip_tic_ellipsis":
        ch = _target_char()
        if ch:
            tics = (((ch.get("voice") or {}).get("modes") or {}).get("in_person") or {}).get("tics")
            idx = int(fix.get("index", -1))
            if isinstance(tics, list) and 0 <= idx < len(tics):
                cleaned = re.sub(r"^(?:\.\.\.|…|\s)+|(?:\.\.\.|…|\s)+$", "", str(tics[idx])).strip()
                if cleaned:
                    tics[idx] = cleaned
                else:
                    tics.pop(idx)
    elif op == "set_fictional_true":
        ch = _target_char()
        if ch:
            ch.setdefault("meta", {})["fictional"] = True
    elif op == "trim_one_liner":
        ch = _target_char()
        if ch and isinstance(ch.get("core"), dict):
            ch["core"]["one_liner"] = str(ch["core"].get("one_liner") or "")[:140].rstrip()
    elif op == "slugify_char_id":
        if kind == "char":
            out["id"] = slug((out.get("meta") or {}).get("name") or out.get("id") or "nv")
    elif op == "slugify_world_id" and kind == "world":
        out["id"] = slug((out.get("meta") or {}).get("name") or out.get("id") or "the_gioi")
    elif op == "remove_public_tag" and kind == "world":
        lid = str(fix.get("location_id") or "")
        node = (out.get("locations") or {}).get(lid)
        if isinstance(node, dict) and isinstance(node.get("tags"), list):
            node["tags"] = [t for t in node["tags"] if t != "public"]
    elif op == "fill_ref_3rd" and kind == "world":
        src, dst = str(fix.get("src") or ""), str(fix.get("dst") or "")
        edge = (((out.get("relationships") or {}).get("edges") or {}).get(src) or {}).get(dst)
        if isinstance(edge, dict):
            if dst == "user":
                ref = str((out.get("user") or {}).get("name") or "Bạn")
            else:
                nm = str((((out.get("characters") or {}).get(dst) or {}).get("meta") or {}).get("name") or dst)
                ref = nm.split()[-1] if nm else dst
            edge.setdefault("default", {})["ref_3rd"] = ref
    return out

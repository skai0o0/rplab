"""Zone 1..4 prompt compiler, character profile builder, and speaker-centric context assembly."""

import copy
import re

from rplab.domains.constants import (
    CHANNEL_TYPES,
    GROUP,
    MAX_Z4_LORE_CHARS,
    MAX_Z4_LORE_ENTRIES,
    MINOR_NPC,
    MODULE_THRESHOLD,
    MOODS,
    NARRATOR,
    RECENT_TURNS,
    SAWTOOTH_MAX,
    SAWTOOTH_MIN,
    SCENE_SPEAKER,
    SCENE_VIBES,
    SCENE_VIBE_DIRECTIVES,
    TENSION,
    TENSION_TO_VIBE,
    _INTIMATE_VIBE_RE,
    _SENSUAL_VIBE_RE,
)
from rplab.domains.pronouns import (
    cast_by_id,
    focus_target,
    name_of,
    rp_history,
    speaker_pronoun_context,
    user_name_of,
)
from rplab.epistemic import lore as lore_engine, lorebook as lore4_engine
from rplab.storage import prompts
from rplab import schemas as rpformat


def resolve_scene_vibe(state, location_id=None):
    """Tra ve (vibe_key, vibe_label, vibe_directive) tu state['scene_vibe'] hoac suy ra tu tension.

    The mood belongs to the place where the director read it (``scene_vibe_loc``): a character
    somewhere else, or the player after moving on, starts from an everyday mood instead.
    """
    st = state or {}
    v = st.get("scene_vibe")
    vibe_loc = st.get("scene_vibe_loc")
    if location_id and vibe_loc and location_id != vibe_loc:
        v = "relaxed"
    if v not in SCENE_VIBES:
        t_idx = min(4, max(0, int(st.get("tension", st.get("do_cang", 1)))))
        v = TENSION_TO_VIBE.get(t_idx, "lively")
    return v, SCENE_VIBES[v], SCENE_VIBE_DIRECTIVES[v]

def match_keywords(keys, text):
    if not keys or not text:
        return None
    fake_entry = {"case_sensitive": False, "whole_words": True}
    for k in keys:
        if k and lore_engine._match(k, text, fake_entry, whole_default=True):
            return k
    return None


def transcript(history, pack, n=12, *, identify=False):
    lines = []
    for m in rp_history(history)[-n:]:
        who = user_name_of(pack) if m["speaker"] == "user" else name_of(pack, m["speaker"])
        if identify:
            who += f" [id: {m['speaker']}]"
        ch = m.get("channel_type")
        tag = " [Nhắn riêng]" if ch == "dm_text" else (" [Nhóm chat]" if ch == "group_text" else "")
        tid = f"#{m['turn_id']} " if m.get("turn_id") is not None else ""
        lines.append(f"{tid}{who}{tag}: {m.get('content', '')}")
    return "\n\n".join(lines)


def state_text(pack, state, *, identify=False):
    user = user_name_of(pack)
    locs = state.get("locations") or pack.get("locations") or {}
    ents = state.get("entities") or {}
    user_ent = ents.get("user") or {}
    user_loc = user_ent.get("location_id") or state.get("dia_diem", "")
    bc = rpformat.location_breadcrumb(locs, user_loc)
    transit = user_ent.get("transit")
    if isinstance(transit, dict) and transit.get("from") and transit.get("to"):
        loc_line = f"Đang trên đường di chuyển từ {rpformat.location_breadcrumb(locs, transit['from'])} tới {bc}"
    else:
        loc_desc = (locs.get(user_loc) or {}).get("desc", "")
        loc_line = bc + (f" ({loc_desc})" if loc_desc else "")
    clk = rpformat.format_clock(state["clock"]) if isinstance(state.get("clock"), dict) else state.get("thoi_gian", "?")
    def label(cid):
        name = name_of(pack, cid)
        return f"{name} [id: {cid}]" if identify else name

    present_ids = rpformat.co_located_npcs(pack, state)
    present = [label(cid) for cid in present_ids]
    at_door_names = [
        label(c["char_id"]) for c in (pack.get("cast") or [])
        if (ents.get(c["char_id"]) or {}).get("at_door") == user_loc and c["char_id"] not in present_ids
    ]
    ch = state.get("active_channel") or {}
    ch_type = ch.get("channel_type", "in_person")
    ch_names = [label(p) for p in ch.get("participants", [])]
    ten = TENSION[min(4, max(0, int(state.get("tension", state.get("do_cang", 1)))))]
    _, vibe_label, _ = resolve_scene_vibe(state)
    co_str = (", " + ", ".join(present) if present else " (chỉ có một mình)") + (
        f" · ngoài cửa: {', '.join(at_door_names)}" if at_door_names else ""
    )
    return (
        f"Thời gian: {clk}\n"
        f"Địa điểm: {loc_line}\n"
        f"Có mặt vật lý: {user}{co_str}\n"
        f"Kênh giao tiếp: {CHANNEL_TYPES.get(ch_type, ch_type)}" + (f" [{', '.join(ch_names)}]" if ch_names else "") + "\n"
        f"Độ căng & Nhịp cảnh: {vibe_label} (mức {ten})"
    )


def ensure_v2_state(pack, state):
    """Dam bao state tu client cu (rplabg) co du cau truc v2."""
    if isinstance(state.get("clock"), dict) and isinstance(state.get("entities"), dict):
        if any(not isinstance(state.get(k), dict) for k in ("locations", "active_channel")):
            boot = rpformat.bootstrap_session(pack)
            state = {**boot, **state}
            for key in ("locations", "active_channel"):
                if not isinstance(state[key], dict):
                    state[key] = boot[key]
        rpformat.restore_authored_pronouns(pack, state)
        return rpformat.sync_legacy_state(pack, state)
    boot = rpformat.bootstrap_session(pack)
    if state.get("dia_diem") and state["dia_diem"] in boot["locations"]:
        boot["entities"]["user"]["location_id"] = state["dia_diem"]
    if isinstance(state.get("co_mat"), list):
        user_location = boot["entities"]["user"]["location_id"]
        for cid in boot["entities"]:
            if cid != "user":
                if cid in state["co_mat"]:
                    boot["entities"][cid]["location_id"] = user_location
                elif boot["entities"][cid]["location_id"] == user_location:
                    boot["entities"][cid]["location_id"] = None
    if isinstance(state.get("thoi_gian"), str) and state["thoi_gian"].strip():
        boot["clock"].update(rpformat._parse_v1_clock(state["thoi_gian"])["start"])
    if "do_cang" in state:
        boot["tension"] = int(state["do_cang"])
    if state.get("tom_tat"):
        boot["story_arc"] = state["tom_tat"]
        boot["summarized_upto"] = int(state.get("tom_tat_upto", 0))
    for key, expected_type in (("relationships", dict), ("active_channel", dict), ("hard_memory", list)):
        if isinstance(state.get(key), expected_type):
            boot[key] = copy.deepcopy(state[key])
    if boot["active_channel"].get("channel_type") == "in_person":
        boot["active_channel"]["participants"] = ["user"] + rpformat.co_located_npcs(pack, boot)
    rpformat.restore_authored_pronouns(pack, boot)
    return rpformat.sync_legacy_state(pack, boot)



def _is_init_bg_fact(pack, fact):
    if fact.get("status") == "secret":
        return False
    init_ids = {f.get("id") for f in ((pack or {}).get("initial_facts") or []) if isinstance(f, dict) and f.get("id")}
    fid = str(fact.get("id") or "")
    ftime = str(fact.get("time") or "").strip().lower()
    return bool(
        (fid and fid in init_ids)
        or fid.startswith(("init_", "fact_init_"))
        or ftime in ("trước mở đầu", "lúc mở đầu", "mở đầu")
    )


def _actor_name_tokens(pack):
    tokens = set()
    user_obj = (pack or {}).get("user") or {}
    for raw in [user_obj.get("name"), *(user_obj.get("aliases") or [])]:
        for tok in re.findall(r"[^\W_]+", str(raw or "").lower(), re.U):
            tokens.add(tok)
    for c in ((pack or {}).get("characters") or {}).values():
        meta = (c or {}).get("meta") or {}
        for raw in [meta.get("name"), *(meta.get("aliases") or [])]:
            for tok in re.findall(r"[^\W_]+", str(raw or "").lower(), re.U):
                tokens.add(tok)
    return tokens


_SECRET_STOPWORDS = frozenset({
    "khi", "nếu", "hoặc", "nhân", "vật", "trong", "cùng", "được", "nhau", "với",
    "còn", "chỉ", "người", "riêng", "nhắc", "hỏi", "nói", "làm", "không", "gian",
    "một", "mình", "chuyện", "nhóm", "phòng", "lớp", "bắt", "gặp", "mất", "bản",
    "tập", "trước", "ngay", "đang", "này", "rằng", "thật",
})


def _filter_hard_memory(pack, state, speaker, scan_text, ch_participants, turn_count=0, vibe_key="lively"):
    co_ids = ["user"] + rpformat.co_located_npcs(pack, state)
    vis_ids = list(dict.fromkeys(co_ids + [p for p in (ch_participants or []) if p]))
    actor_tokens = _actor_name_tokens(pack)
    out = []
    for fact in state.get("hard_memory") or []:
        status = fact.get("status", "active")
        if status in ("superseded", "expired"):
            continue
        kb = fact.get("known_by") or []
        if "all" not in kb:
            if speaker in (NARRATOR, SCENE_SPEAKER):
                if not any(e in kb for e in vis_ids):
                    continue
            elif speaker not in kb:
                continue
        raw_kws = list(fact.get("keywords") or [])
        if status == "secret":
            domain_kws = [
                k for k in raw_kws
                if any(t not in actor_tokens for t in re.findall(r"[^\W_]+", str(k).lower(), re.U))
            ]
            kw_hit = match_keywords(domain_kws, scan_text) if domain_kws else False
        else:
            kw_hit = match_keywords(raw_kws, scan_text)
        if _is_init_bg_fact(pack, fact) and turn_count > 2 and not kw_hit and not fact.get("permanent"):
            continue
        if status == "resolved" and not kw_hit:
            continue
        # Secrets stay in view of the people who hold them (V2 behaviour): they are the character's
        # motives, and the tag "chỉ lộ khi …" already tells the writer when they may come out.
        ent_hit = any(e in ch_participants for e in (fact.get("entities") or []))
        score = (3 if kw_hit else 0) + (2 if ent_hit else 0) + (1 if status == "secret" else 0)
        out.append((score, status == "secret", fact))
    out.sort(key=lambda x: -x[0])
    return [fact for _, _, fact in out[:8]]


_TEXTING_LORE_RE = re.compile(r"(?i)\b(?:texting\s+(?:style|mode)|chế\s+độ\s+nhắn\s+tin|phong\s+cách\s+nhắn\s+tin|burst-messaging)\b")
_SPOKEN_LORE_RE = re.compile(r"(?i)\b(?:spoken\s+(?:style|mode)|chế\s+độ\s+nói\s+chuyện\s+trực\s+tiếp|phong\s+cách\s+nói)\b")
_CHAR_SHEET_LORE_RE = re.compile(r"(?i)(?:nhân\s+vật\s+chính\s*:|core\s+persona|mode\s+[12]\s*:|phong\s+cách\s+(?:nói|nhắn\s+tin)|chế\s+độ\s+(?:nói|nhắn\s+tin)|hồ\s+sơ\s+nhân\s+vật)")
_SITUATIONAL_FETISH_RE = re.compile(
    r"(?i)\b(?:bdsm|bondage|impact\s+play|pain\s+play|humiliation|làm\s+nhục|verbal\s+degradation|orgasm\s+control|"
    r"safeword|aftercare|ntr|netorare|cuckold|cheating|ngoại\s+tình|anal\s+sex|đụ\s+lỗ\s+đít|missionary|"
    r"tư\s+thế\s+truyền\s+thống|doggy|cowgirl|cưỡi\s+ngựa|tư\s+thế\s+đứng|handjob|sục\s+cặc|blowjob|oral\s+sex|"
    r"bú\s+cặc|group\s*/\s*shared|gangbang|double\s+penetration|public\s+sex|exhibitionism|"
    r"dưới\s+gầm\s+bàn|nhà\s+vệ\s+sinh\s+trường|phòng\s+giáo\s+viên)\b"
)
_GENERAL_NSFW_GLOSSARY_RE = re.compile(r"(?i)\b(?:thuật\s+ngữ\s+làm\s+tình|quy\s+chuẩn\s+bộ\s+phận\s+sinh\s+dục)\b")
_CLOTHING_STATE_LORE_RE = re.compile(
    r"(?i)\b(?:quy\s+cách\s+mặc\s+đồ|hở\s+eo|midriff|hở\s+nửa\s+dưới\s+ngực|underboob|"
    r"hở\s+nửa\s+trên\s+mông|trạng\s+thái\s+lộ\s+nội\s+y|váy\s+liền\s+thân)\b"
)
_CLOTHING_TRIGGER_WORDS = [
    "váy", "đầm", "áo", "quần", "nội y", "áo ngực", "quần lót", "bra", "panty",
    "cởi", "kéo", "lộ", "hở", "tụt", "bung cúc", "xộc xệch", "ngực", "vú", "eo", "mông", "tắm", "khăn",
]
_VIBE_MODULE_RE = re.compile(r"(?i)(?:sexual|intimate|nsfw|secret|bí\s*mật|thỏa\s*thuận|nhục\s*cảm|thân\s*mật)")


def sanitize_z4_text(txt):
    return str(txt or "").replace("TUYỆT ĐỐI", "Tuyệt đối")


def is_mode_mismatched_lore(title, content, mode_key):
    head = f"{title or ''}\n{(content or '')[:220]}"
    if mode_key == "in_person" and _TEXTING_LORE_RE.search(head) and not _SPOKEN_LORE_RE.search(title or ""):
        return True
    if mode_key == "texting" and _SPOKEN_LORE_RE.search(head) and not _TEXTING_LORE_RE.search(title or ""):
        return True
    return False


def classify_char_lore_owner(title, content, sp, cast, active_cids=None):
    first_line = next((l.strip() for l in (content or "").splitlines() if l.strip()), "")
    header_txt = f"{title or ''}\n{first_line}"
    head = f"{title or ''}\n{(content or '')[:260]}"
    if not (_CHAR_SHEET_LORE_RE.search(head) or re.search(r"\[[^\]]{3,80}\]", head)):
        return "world"

    def _matched_in(txt):
        hits = []
        allow_short = bool(re.search(r"(?i)(?:nhân\s+vật\s+chính|mode\s+[12]|phong\s+cách|chế\s+độ|hồ\s+sơ|\[)", txt))
        for cid, c in cast.items():
            terms = [c["name"]] + [a for a in (c.get("aliases") or []) if len(str(a).strip()) >= 3]
            if allow_short:
                last_tok = (c["name"] or "").split()[-1]
                if len(last_tok) >= 2:
                    terms.append(last_tok)
            if match_keywords(terms, txt):
                hits.append(cid)
        return hits

    matched = _matched_in(header_txt) or _matched_in(head)
    if sp in cast and sp in matched and len(matched) == 1:
        return "speaker"
    if active_cids:
        act_set = set(active_cids)
        if matched:
            return "speaker" if any(c in act_set for c in matched) else "foreign"
        return "world"
    if matched and sp not in matched:
        return "foreign"
    return "world"


def _is_redundant_with_profile(lore_txt, profile_txt):
    if not lore_txt or not profile_txt:
        return False
    prof_low = re.sub(r"\s+", " ", profile_txt).strip().lower()
    norm_lore = re.sub(r"\s+", " ", lore_txt).strip().lower()
    if len(norm_lore) >= 40 and norm_lore[:120] in prof_low:
        return True
    long_lines = [
        re.sub(r"\s+", " ", l).strip(" -*\t").lower()
        for l in lore_txt.splitlines()
        if len(l.strip(" -*\t")) >= 25
    ]
    if not long_lines:
        return False
    matched = sum(1 for l in long_lines if l in prof_low)
    return (matched / len(long_lines)) >= 0.65


def _build_char_profile(cid, pack, state, history, dec, chars, user, mode_key, scan_text, vibe_key, active_mod_ids=None, compact=False):
    """Xay dung khoi ho so Zone 4 cho 1 nhan vat (tai su dung cho ca che do 1-nguoi va Toan canh)."""
    c_v2 = chars[cid]
    cname = c_v2["meta"]["name"]
    c_cast = next((x for x in (pack.get("cast") or []) if x["char_id"] == cid), {})
    sp_ent = (state.get("entities") or {}).get(cid) or {}
    pers = ", ".join(c_v2["core"]["personality"]) if isinstance(c_v2["core"]["personality"], list) else str(c_v2["core"]["personality"])
    pers = rpformat.fill_placeholders(pers, user, cname)
    voice = c_v2.get("voice") or {}
    mode_obj = (voice.get("modes") or {}).get(mode_key) or (voice.get("modes") or {}).get("in_person") or {}
    sample_lim = 2 if compact else 5
    sp_samples = [rpformat.fill_placeholders(s, user, cname) for s in (mode_obj.get("samples") or [])[:sample_lim] if str(s).strip()]

    prof_lines = [
        f"- Nhân vật: {cname} ({c_v2['meta'].get('age', '?')} tuổi, {c_v2['meta'].get('gender', '')})",
        f"- Vai trò trong thế giới: {rpformat.fill_placeholders(c_cast.get('role_in_world', ''), user, cname)}",
    ]
    if (c_cast.get("goal") or "").strip():
        goal_hdr = "- Việc nền lúc rảnh: " if compact else (
            "- Việc nền / mối bận tâm lúc rảnh (chỉ nhắc tới khi câu chuyện đang xoay quanh chủ đề này; "
            "phải lập tức gác lại khi có biến cố hoặc tương tác trực tiếp ngay trước mắt): "
        )
        prof_lines.append(goal_hdr + rpformat.fill_placeholders(c_cast.get("goal", ""), user, cname))
    prof_lines.append(f"- Tính cách: {pers}")
    if c_v2["core"].get("character_sheet"):
        sheet_lim = 850 if compact else 3000
        sheet = rpformat.fill_placeholders(c_v2["core"]["character_sheet"], user, cname)[:sheet_lim]
        prof_lines.append(f"- Hồ sơ chi tiết nhân vật:\n{sanitize_z4_text(sheet)}")
    if c_v2["core"].get("values"):
        prof_lines.append(f"- Giá trị sống: {rpformat.fill_placeholders(c_v2['core']['values'], user, cname)}")
    prof_lines.append(f"- Tâm trạng hiện tại: {MOODS.get(sp_ent.get('mood', 'normal'), 'Bình thường')}")
    tone_txt = rpformat.fill_placeholders(voice.get("tone", ""), user, cname)
    tone_txt = re.sub(
        r"(?i)\b(?:xưng\s+hô(?:\s+với\s+[^.:;]+)?|xưng)\s*:?\s*(?:tôi|tui|tao|em|anh|chị|mình|tớ)\s*[-–/]\s*(?:cậu|bạn|ông|bà|mày|em|anh|chị)[^.;]*[.;]?",
        "",
        tone_txt,
    )
    tone_txt = re.sub(r"\s{2,}", " ", tone_txt).strip()
    prof_lines.append(f"- Giọng & Phương ngữ ({voice.get('dialect', '')}): {tone_txt}")
    prof_lines.append(f"- Chế độ [{mode_key}]: {mode_obj.get('style', '')}")
    if mode_obj.get("tics"):
        prof_lines.append("- Câu cửa miệng (dùng thỉnh thoảng): " + " / ".join(mode_obj["tics"]))
    if sp_samples:
        prof_lines.append(
            prompts.get_text("writer.samples_header") + "\n"
            + "\n".join(f"  {s}" for s in sp_samples)
        )
    if c_v2["core"].get("boundaries"):
        prof_lines.append("- Giới hạn cứng: " + "; ".join(sanitize_z4_text(rpformat.fill_placeholders(b, user, cname)) for b in c_v2["core"]["boundaries"]))

    app = c_v2.get("appearance") or {}
    seen_phys = set(dec.get("seen_physical") or [])
    newly_entered = (len(history) - int(sp_ent.get("entered_turn", 0))) <= 2 or dec.get("entering") or (cid in seen_phys)
    app_hit = match_keywords(["mặc", "áo", "tóc", "mặt", "ngoại hình", "đồ"], scan_text)
    if app.get("summary") and (newly_entered or app_hit or len(history) < 2):
        outfit_key = sp_ent.get("outfit", "default")
        outfit_desc = (app.get("outfits") or {}).get(outfit_key, "")
        app_txt = rpformat.fill_placeholders(app["summary"], user, cname)
        prof_lines.append(f"- Ngoại hình & Trang phục: {app_txt}" + (f"\n- Đang mặc: {outfit_desc}" if outfit_desc else ""))

    mod_ids = set(active_mod_ids if active_mod_ids is not None else (dec.get("active_modules") or []))
    for mod in c_v2.get("modules") or []:
        vibe_mod_hit = (
            vibe_key in ("sensual", "intimate", "dramatic")
            and bool(_VIBE_MODULE_RE.search(f"{mod.get('id', '')} {mod.get('type', '')} {mod.get('when', '')} {' '.join(mod.get('keywords') or [])}"))
        )
        if mod["id"] in mod_ids or match_keywords(mod.get("keywords") or [], scan_text) or vibe_mod_hit:
            m_txt = rpformat.fill_placeholders(mod["content"], user, cname)
            prof_lines.append(f"- [{mod.get('type', 'module').upper()}]: {sanitize_z4_text(m_txt)}")
    return cname, prof_lines


V3_WINDOW_MIN = 6
V3_WINDOW_MAX = 14


def v3_window_start(n: int) -> int:
    """Dau cua so hoi thoai nguyen van (V3/V4), kieu rang cua: giu 6..13 tin gan nhat.

    Cua so truot [-10:] lam dau Zone 3 doi o MOI luot, nen nha cung cap khong cache duoc gi sau Zone 1.
    Rang cua chi day diem dau moi 8 tin; giua hai lan day, prompt chi noi them o cuoi -> prefix cu duoc cache.
    """
    step = V3_WINDOW_MAX - V3_WINDOW_MIN
    if n <= V3_WINDOW_MAX:
        return 0
    return ((n - V3_WINDOW_MIN) // step) * step


_REACTION_TEXT = {1: "rất không hài lòng", 2: "không hài lòng", 3: "bình thường", 4: "hài lòng", 5: "rất hài lòng"}


def _player_signals(pack, history, speaker, user):
    """Zone 4: the message the player is quoting, and how they rated recent messages (V4 chat only)."""
    parts = []
    last = history[-1] if history else {}
    rt = last.get("reply_to") if last.get("speaker") == "user" else None
    seen = {m.get("turn_id") for m in history if m.get("turn_id") is not None}
    # Quote text only when this speaker wrote it or witnessed it (history here is already their view).
    if isinstance(rt, dict) and rt.get("speaker") and (rt["speaker"] == speaker or rt.get("turn_id") in seen):
        whose = "của bạn" if rt["speaker"] == speaker else f"của {name_of(pack, rt['speaker'])}"
        parts.append(
            f"[{user} ĐANG TRẢ LỜI TRÍCH DẪN]\nTin mới nhất của {user} là câu trả lời trực tiếp cho tin {whose}: "
            f"\"{rt.get('excerpt') or ''}\". Đáp đúng vào chỗ đó."
        )
    rated = [
        m for m in history[-12:]
        if m.get("speaker") not in (None, "user") and m.get("reaction") in _REACTION_TEXT and m.get("reaction") != 3
    ][-4:]
    if rated:
        lines = []
        for m in rated:
            text = " ".join(str(m.get("content") or "").split())
            lines.append(f"- {name_of(pack, m['speaker'])}: \"{text[:120]}{'…' if len(text) > 120 else ''}\" → {_REACTION_TEXT[m['reaction']]}")
        parts.append(
            f"[PHẢN HỒI CỦA {user.upper()}]\n" + "\n".join(lines) + "\n"
            "Tin bị chê: đổi hướng, đổi giọng hoặc đổi hành động, không lặp lại cái đã bị chê. "
            "Tin được khen: giữ chất đó nhưng không lặp nguyên văn."
        )
    return "\n\n".join(parts)


def _present_outfits(pack, state, speaker, v3_pack, user):
    """Zone 4 (engine, $0): what everyone in the scene is wearing, from the world state.

    The player's message may get someone's clothes wrong; the writer otherwise takes the premise as fact.
    """
    ents = state.get("entities") or {}
    loc = ((ents.get(speaker) or {}).get("location_id")) or ((ents.get("user") or {}).get("location_id"))
    others = (v3_pack or {}).get("local_others") or []
    ids = [speaker] + [c for c in (pack.get("characters") or {}) if c != speaker and (c in others or (loc and (ents.get(c) or {}).get("location_id") == loc))]
    lines = []
    for cid in dict.fromkeys(ids):
        c = (pack.get("characters") or {}).get(cid) or {}
        outfits = (c.get("appearance") or {}).get("outfits") or {}
        desc = outfits.get((ents.get(cid) or {}).get("outfit") or "default") or outfits.get("default")
        if desc:
            lines.append(f"- {name_of(pack, cid)}: {rpformat.fill_placeholders(desc, user, name_of(pack, cid))}")
    if not lines:
        return ""
    return (
        "[TRANG PHỤC ĐANG MẶC — sự thật của thế giới]\n" + "\n".join(lines) + "\n"
        f"Lời {user} về quần áo của ai đó có thể sai; tả và phản ứng theo trang phục thật ở trên, trừ khi cảnh đã thay hoặc cởi đồ rõ ràng."
    )


_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
# Syllables that pair with anything; a repeated bigram made of them is not a tic.
_FILLER = set(
    "một cái rồi lên ra vào cho với của và là thì mà này đó nè hả ba vậy đi không hông tao mày tui ông bà tôi "
    "em anh chị cô cậu nó mình các những được đang đã sẽ có như theo lại còn cũng thôi luôn quá rất hơn".split()
)


def _first_clause(text, max_words):
    words = re.split(r"[,.;:!?…\n]", text.strip(), maxsplit=1)[0].split()
    return " ".join(words[:max_words]).strip(" *\"“”")


def _said_lines(text, limit):
    """The spoken sentences of a message (3+ words), short."""
    out = []
    for quote in re.findall(r"[\"“]([^\"”]+)[\"”]", text):
        for sent in re.split(r"(?<=[.!?…])\s+", quote.strip()):
            words = sent.split()
            if len(words) >= 3:
                out.append(" ".join(words[:12]) + ("…" if len(words) > 12 else ""))
    return out[:limit]


def _repetition_guard(history, speaker, speaker_name, look=4, names=(), prev_name=None):
    """Zone 4 (engine, $0): the openings, gestures and lines this speaker keeps reusing, so the writer varies them.

    Gemma copies its own last few messages; the card's signature gesture then opens every reply, and a
    closing line comes back word for word. Openings = first clause of each action/dialogue; tics = word
    pairs found in the *action* parts of 2+ of the last messages (dialogue and narration repeat topic words
    like 'đồ án' on purpose), never a person's name; lines = what was said in the last two messages.
    In a chain (``prev_name`` spoke just before), what that character just said is listed too: the
    second speaker of a chain otherwise says it again in its own voice.
    """
    own = [str(m.get("content") or "") for m in history if m.get("speaker") == speaker and m.get("content")][-look:]
    openers, seen = [], set()
    for text in own if len(own) >= 2 else []:
        for part in re.findall(r"\*([^*]+)\*", text)[:1] + re.findall(r"[\"“]([^\"”]+)[\"”]", text)[:1]:
            o = _first_clause(part, 6)
            if o and o.lower() not in seen:
                seen.add(o.lower())
                openers.append(o)
    counts = {}
    skip = _FILLER | {w.lower() for n in names for w in _WORD.findall(str(n or ""))}
    for text in own if len(own) >= 2 else []:
        words = [w.lower() for w in _WORD.findall(" ".join(re.findall(r"\*([^*]+)\*", text)))]
        pairs = {(a, b) for a, b in zip(words, words[1:]) if a not in skip and b not in skip}
        for p in pairs:
            counts[p] = counts.get(p, 0) + 1
    tics = [f"{a} {b}" for (a, b), n in sorted(counts.items(), key=lambda kv: -kv[1]) if n >= 2][:8]
    said = [line for text in own[-2:] for line in _said_lines(text, 3)][:5]
    prev_said = []
    if prev_name and history and history[-1].get("speaker") != speaker:
        prev_said = _said_lines(str(history[-1].get("content") or ""), 3)
    if not tics and len(openers) < 2 and not said and not prev_said:
        return ""
    lines = [f"[TRÁNH LẶP — {speaker_name} đã dùng ở các lượt gần đây]"]
    if len(openers) >= 2 or tics:
        if openers:
            lines.append("- Câu mở đầu: " + " / ".join(openers[:8]))
        if tics:
            lines.append("- Cử chỉ, từ lặp lại: " + ", ".join(tics))
    if said:
        lines.append(f"- Câu {speaker_name} đã nói: " + " / ".join(f"\"{x}\"" for x in said))
    if prev_said:
        lines.append(f"- {prev_name} vừa nói: " + " / ".join(f"\"{x}\"" for x in prev_said) + f" (ý của {prev_name}, {speaker_name} không nói lại)")
    lines.append("Lượt này mở đầu khác, chọn cử chỉ và cách nói khác; giữ giọng nhân vật nhưng đừng dùng lại những thứ trên.")
    return "\n".join(lines)


def compile_context_4zones(pack, state, history, dec, active_lore=None, v3_pack=None, lore4=None):
    """Pha 2 (0ms, $0): Bien dich Context Window 4 Zone toi uu KV Cache & Recency Bias."""
    history = rp_history(history)
    state = ensure_v2_state(pack, state)
    # v4: the V4 engine supplied the facts (channel, location, witness-filtered history).
    # v4_style: the V4-only prompt layout. Off by default: the writer gets the V2 prompt (the one that
    # roleplayed best), with only the V4 facts and the markers the chat UI needs on top.
    v4 = isinstance(v3_pack, dict)
    v4_style = v4 and str(v3_pack.get("writer_layout") or "v2") == "v4"
    # Văn phong chosen in the World tab: concise / neutral (the V2 shape) / detailed.
    writer_style = str(v3_pack.get("writer_style") or "neutral") if v4 else "neutral"
    in_person_shape = False
    chars = pack.get("characters") or {}
    cast = cast_by_id(pack)
    user = user_name_of(pack)
    sp = dec["speaker"]
    ch = state.get("active_channel") or {}
    ch_type = ch.get("channel_type", "in_person")
    ch_participants = ch.get("participants") or (["user"] + rpformat.co_located_npcs(pack, state))
    locs = state.get("locations") or pack.get("locations") or {}
    user_loc = ((state.get("entities") or {}).get("user") or {}).get("location_id") or state.get("dia_diem")
    anchor_loc = (
        (v3_pack.get("speaker_location_id") if isinstance(v3_pack, dict) else None)
        or ((((state.get("entities") or {}).get(sp) or {}).get("location_id")) if (isinstance(v3_pack, dict) and sp in chars and ch_type == "in_person") else None)
        or user_loc
    )

    # ---------------- ZONE 1 — TINH 100% (System Core + World Rules + User + Cast Roster 1 dong + Constant Lore)
    rules = pack.get("rules") or {}
    world_rules = "\n".join(f"- {r}" for r in (rules.get("world_rules") or []))
    roster_lines = []
    for c_entry in pack.get("cast") or []:
        cid = c_entry["char_id"]
        c_v2 = chars.get(cid)
        if not c_v2:
            continue
        cname = c_v2["meta"]["name"]
        aliases = ", ".join(c_v2["meta"].get("aliases") or [])
        one_l = rpformat.fill_placeholders(c_v2["core"]["one_liner"], user, cname)
        role_w = rpformat.fill_placeholders(c_entry.get("role_in_world", ""), user, cname)
        roster_lines.append(
            f"- {cid} | {cname} (gọi: {aliases}): {one_l} [Vai trò: {role_w}]"
        )
    const_lore = [
        f"- {e['title']}: {e['content']}"
        for e in (pack.get("lore") or []) if e.get("activation") == "constant"
    ]
    z1_parts = [
        "[QUY TẮC CỐT LÕI]\n" + prompts.render("writer.core_rules", world_name=pack["meta"].get("name", "Thế giới")),
        f"[VĂN PHONG & LUẬT THẾ GIỚI]\n{rules.get('writing_style', '')}" + (f"\n{world_rules}" if world_rules else ""),
        f"[NGƯỜI CHƠI]\n{user}: {(pack.get('user') or {}).get('persona', '')}",
        "[DÀN NHÂN VẬT (ROSTER 1 DÒNG — không lẫn tính cách)]\n" + ("\n".join(roster_lines) or "(chưa có)"),
    ]
    if v4_style:
        # V4 layout: creative, character-driven, never servile. Static text, so it stays in the cached prefix.
        z1_parts.insert(1, "[CÁCH VIẾT]\n" + prompts.get_text("writer.v4_voice"))
    if v4:
        # The chat UI draws these markers as blocks; static, so the V2 prefix before it stays cached.
        z1_parts.append("[KÝ HIỆU HIỂN THỊ]\n" + prompts.get_text("writer.v4_markers"))
    if const_lore:
        z1_parts.append("[LORE THẾ GIỚI CỐ ĐỊNH]\n" + "\n".join(const_lore))
    # Lorebook V4: muc luon bat + khong dieu kien o Zone 1 (tinh, giu prefix cache); con lai o Zone 4
    lore4 = list(lore4 or [])
    core4 = [
        f"- {e['title']}: {rpformat.fill_placeholders(e['content'], user, '')}"
        for e in lore4 if lore4_engine.is_core(e)
    ]
    if core4:
        z1_parts.append("[LOREBOOK — LUÔN ÁP DỤNG]\n" + "\n".join(core4))
    zone1 = "\n\n".join(p for p in z1_parts if p.strip())

    # ---------------- ZONE 2 — BAN TINH + ZONE 3 — SAWTOOTH WORKING MEMORY (8 -> 16 luot)
    upto = int(state.get("summarized_upto", 0))
    # V3 history is already witness-filtered, so a global scene cursor cannot index it.
    if isinstance(v3_pack, dict):
        win_start = v3_window_start(len(history))
        working = history[win_start:]
    else:
        working = history[upto:]
        win_start = upto
    z2_parts = []
    if isinstance(v3_pack, dict):
        arcs = [a for a in (state.get("arc_summaries") or []) if isinstance(a, dict) and (a.get("summary") or "").strip()]
        if arcs:
            z2_parts.append(
                "[ĐẠI CƯƠNG CỐT TRUYỆN ĐÃ CHỨNG KIẾN]\n"
                + "\n".join(f"- {a['summary'].strip()}" for a in arcs)
            )
        capsules = [c for c in (state.get("scene_capsules") or []) if isinstance(c, dict) and (c.get("summary") or "").strip()][-4:]
        if capsules:
            cap_lines = []
            for idx_c, cap in enumerate(capsules, 1):
                t_span = f"Lượt #{cap.get('start_turn')}–#{cap.get('end_turn')}" if cap.get("start_turn") else ""
                c_span = f"{cap.get('time_start') or '?'}–{cap.get('time_end') or '?'}" if (cap.get("time_start") or cap.get("time_end")) else ""
                loc_nm = cap.get("location_name") or ""
                hdr = " · ".join(x for x in (f"Cảnh {idx_c}", t_span, c_span, loc_nm) if x)
                cap_lines.append(f"- [{hdr}] {cap['summary'].strip()}")
            z2_parts.append("[TÓM TẮT CÁC CẢNH ĐÃ CHỨNG KIẾN]\n" + "\n".join(cap_lines))
    else:
        if (state.get("story_arc") or "").strip():
            z2_parts.append(f"[ĐẠI CƯƠNG CỐT TRUYỆN XA]\n{state['story_arc'].strip()}")
        if state.get("recent_scenes"):
            sc_txt = "\n\n".join(sc if isinstance(sc, str) else sc.get("text", "") for sc in state["recent_scenes"])
            z2_parts.append(f"[TÓM TẮT CÁC CẢNH GẦN ĐÂY]\n{sc_txt}")

    z3_lines = []
    opening_nar = (pack.get("opening") or {}).get("narration", "")
    if win_start == 0 and opening_nar and not (isinstance(v3_pack, dict) and upto):
        z3_lines.append(f"[MỞ ĐẦU]\n{opening_nar}")
    for idx, m in enumerate(working):
        tid = m.get("turn_id", win_start + idx + 1)
        who = user if m["speaker"] == "user" else name_of(pack, m["speaker"])
        mch = m.get("channel_type")
        ch_badge = " [Nhắn riêng]" if mch == "dm_text" else (" [Nhóm chat]" if mch == "group_text" else "")
        content = m.get("content", "")
        if m.get("visible_parts"):
            from rplab.epistemic.scenes import delivery_label
            content = " ".join(
                f"[{delivery_label(ds)}] {txt}" if delivery_label(ds) else txt
                for ds, txt in m["visible_parts"]
            )
        z3_lines.append(f"[Lượt #{tid}{ch_badge}] {who}: {content}")

    zone2_3 = "\n\n".join(
        ([p for p in z2_parts if p])
        + ["[DIỄN BIẾN HỘI THOẠI NGUYÊN VĂN — WORKING MEMORY]\n" + ("\n\n".join(z3_lines) or "(Chưa có hội thoại)")]
    )

    # ---------------- ZONE 4 — DONG MOI LUOT (Recency Bias toi da)
    # 1. World State Snapshot (V3 uses unified Speaker-Centric world awareness; V2 keeps legacy state_text)
    if v4 and v3_pack.get("world_awareness") and (v4_style or not v3_pack.get("user_co_located", True)):
        z4_state = v3_pack["world_awareness"]
    else:
        z4_state = f"[TRẠNG THÁI THẾ GIỚI HIỆN TẠI]\n{state_text(pack, state)}"

    if isinstance(v3_pack, dict) and v3_pack.get("effective_mode_key"):
        ch_type = v3_pack.get("effective_channel_type") or ch.get("channel_type", "in_person")
        comm_medium = v3_pack.get("effective_medium") or ("texting" if ch_type in ("dm_text", "group_text") else "spoken")
        mode_key = v3_pack["effective_mode_key"]
        eff_state_id = v3_pack.get("effective_state_id") or "public_room"
    else:
        comm_medium = ch.get("medium") or ("spoken" if ch_type == "in_person" else "texting")
        mode_key = "in_person" if (ch_type == "in_person" or comm_medium == "spoken") else "texting"
        eff_state_id = ((state.get("interaction_frame") or {}).get("state_id")) or "public_room"
    vibe_key, vibe_label, vibe_directive = resolve_scene_vibe(state, anchor_loc)
    scan_text = "\n".join(m.get("content", "") for m in working[-4:])
    hot_text = "\n".join(m.get("content", "") for m in working[-2:])
    sp_name = name_of(pack, sp)
    is_scene_all = (sp == SCENE_SPEAKER)
    scene_cids = []
    if is_scene_all:
        scene_cids = [c for c in ch_participants if c in chars]
        if not scene_cids and ch_type == "in_person":
            scene_cids = [c for c in rpformat.co_located_npcs(pack, state) if c in chars]
    requested = [cid for cid in (dec.get("requested_replies") or []) if cid in scene_cids]
    scene_cids = requested + [cid for cid in scene_cids if cid not in requested][:max(0, 6 - len(requested))]
    scene_names = ", ".join(name_of(pack, c) for c in scene_cids)
    if is_scene_all and scene_names:
        sp_name = scene_names

    # 2. Active Speaker Profile (xay truoc de loai lore trung lap va gan bo sung lore rieng cua speaker)
    if sp in chars:
        cname, prof_lines = _build_char_profile(
            sp, pack, state, history, dec, chars, user, mode_key, scan_text, vibe_key,
            active_mod_ids=set(dec.get("active_modules") or []), compact=v4_style,
        )
        z4_speaker = f"[HỒ SƠ NHÂN VẬT LÊN TIẾNG — {cname.upper()}]\n" + "\n".join(prof_lines)
    elif is_scene_all and scene_cids:
        sc_mods_map = dec.get("scene_modules") or {}
        flat_mods = set(dec.get("active_modules") or [])
        blocks = []
        compact_flag = len(scene_cids) >= 3
        for cid in scene_cids:
            m_ids = set(sc_mods_map.get(cid) or []) | flat_mods
            cname, prof_lines = _build_char_profile(
                cid, pack, state, history, dec, chars, user, mode_key, scan_text, vibe_key,
                active_mod_ids=m_ids, compact=compact_flag,
            )
            blocks.append(f"### {cname}\n" + "\n".join(prof_lines))
        z4_speaker = f"[HỒ SƠ CÁC NHÂN VẬT THAM GIA CẢNH ({len(scene_cids)})]\n" + "\n\n".join(blocks)
    else:
        present_ids = rpformat.co_located_npcs(pack, state)
        speech_notes = [
            rpformat.speech_line({"id": cid, "v2": chars[cid]}, present_ids, user, state=state, pack=pack)
            for cid in present_ids if cid in chars
        ]
        n_lines = [prompts.get_text("writer.narrator_role")]
        if speech_notes:
            n_lines.append("Tóm tắt giọng/xưng hô các NPC đang có mặt (nếu xuất hiện thoáng qua):\n" + "\n".join(speech_notes))
        z4_speaker = "[HỒ SƠ NGƯỜI DẪN TRUYỆN]\n" + "\n".join(n_lines)

    # Smart Lore Filtering & Ranking (chong phinh Zone 4 & loai nhieu nhan vat/che do khac)
    loc_lore_ids = set(rpformat.inherited_lore_ids(locs, anchor_loc))
    dir_lore_ids = set(dec.get("lore_used") or [])
    cand_entries = []
    for e in pack.get("lore") or []:
        if e.get("activation") == "constant":
            continue
        hit = (
            (e["id"] in loc_lore_ids)
            or (e["id"] in dir_lore_ids)
            or (e.get("activation") == "keyword" and match_keywords(e.get("keys") or [], scan_text))
        )
        if hit:
            cand_entries.append({
                "id": e.get("id", ""),
                "title": e.get("title") or "Lore",
                "keys": e.get("keys") or [],
                "content": e.get("content") or "",
            })
    if active_lore:
        for e in active_lore:
            cand_entries.append({
                "id": e.get("uid", e.get("id", "")),
                "title": e.get("comment") or e.get("title") or "Lore",
                "keys": e.get("keys") or [],
                "content": e.get("content") or "",
            })

    seen_lore_contents = set()
    speaker_extra_lines = []
    speaker_extra_chars = 0
    world_candidates = []
    for entry in cand_entries:
        c_txt = rpformat.fill_placeholders(entry["content"], user, sp_name).strip()
        if not c_txt or c_txt in seen_lore_contents:
            continue
        seen_lore_contents.add(c_txt)
        title = entry["title"]
        keys = entry["keys"]
        eid = entry["id"]

        if is_mode_mismatched_lore(title, c_txt, mode_key):
            continue
        owner = classify_char_lore_owner(title, c_txt, sp, cast, active_cids=(scene_cids if is_scene_all else None))
        if owner == "foreign" and (sp in chars or (is_scene_all and scene_cids)):
            continue
        if _is_redundant_with_profile(c_txt, z4_speaker):
            continue
        if owner == "speaker" and (sp in chars or (is_scene_all and scene_cids)):
            extra_lim = 900 if v4_style else 2500
            extra_line = sanitize_z4_text(f"- [Bổ sung hồ sơ] {title}: {c_txt}" if is_scene_all else f"- [Bổ sung hồ sơ {sp_name}] {title}: {c_txt}")
            if speaker_extra_chars == 0 or speaker_extra_chars + len(extra_line) <= extra_lim:
                clipped = extra_line if len(extra_line) <= extra_lim else extra_line[: extra_lim - 3] + "..."
                speaker_extra_lines.append(clipped)
                speaker_extra_chars += len(clipped)
            continue

        head = f"{title}\n{c_txt[:180]}"
        is_clothing = False
        if _SITUATIONAL_FETISH_RE.search(head):
            fetish_terms = _SITUATIONAL_FETISH_RE.findall(head) + [
                s.strip() for s in re.split(r"[:,/\-()&]+", title) if len(s.strip()) >= 4
            ]
            if not (match_keywords(keys, scan_text) or match_keywords(fetish_terms, scan_text)):
                continue
        elif _GENERAL_NSFW_GLOSSARY_RE.search(head):
            if not (vibe_key in ("sensual", "intimate") or _INTIMATE_VIBE_RE.search(scan_text) or _SENSUAL_VIBE_RE.search(scan_text) or match_keywords(keys, scan_text)):
                continue
        elif _CLOTHING_STATE_LORE_RE.search(head):
            if not (vibe_key in ("sensual", "intimate") or match_keywords(keys or _CLOTHING_TRIGGER_WORDS, scan_text)):
                continue
            is_clothing = True

        score = 100 if (eid in loc_lore_ids or eid in dir_lore_ids) else 0
        t_segs = [s.strip() for s in re.split(r"[:,/\-()&]+", title) if len(s.strip()) >= 4]
        if match_keywords(keys, hot_text) or match_keywords(t_segs, hot_text):
            score += 60
        elif match_keywords(keys, scan_text):
            score += 35
        else:
            score += 10
        world_candidates.append((score, is_clothing, sanitize_z4_text(f"- {title}: {c_txt}")))

    if speaker_extra_lines:
        z4_speaker += "\n" + "\n".join(speaker_extra_lines)

    world_candidates.sort(key=lambda item: -item[0])
    dyn_lore_lines = []
    lore_chars = 0
    clothing_count = 0
    for _, is_clothing, line in world_candidates:
        if is_clothing and clothing_count >= 2:
            continue
        if len(dyn_lore_lines) >= MAX_Z4_LORE_ENTRIES:
            break
        if lore_chars + len(line) > MAX_Z4_LORE_CHARS and dyn_lore_lines:
            continue
        dyn_lore_lines.append(line)
        lore_chars += len(line)
        if is_clothing:
            clothing_count += 1

    scene4 = [e for e in lore4 if not lore4_engine.is_core(e)]
    if scene4:
        lines4 = [f"- {e['title']}: {rpformat.fill_placeholders(e['content'], user, sp_name)}" for e in scene4]
        dyn_lore_lines = lines4 + [l for l in dyn_lore_lines if l not in lines4]
    z4_lore = ""
    if dyn_lore_lines:
        z4_lore = (
            "[BỐI CẢNH & LOREBOOK THẾ GIỚI]\n"
            + prompts.render("writer.lore_note", speaker_name=sp_name) + "\n"
            + "\n".join(dyn_lore_lines)
        )

    # 3. Filtered Hard Memory (known_by + context-gated secrets)
    hm = _filter_hard_memory(pack, state, sp, scan_text, ch_participants, turn_count=len(history), vibe_key=vibe_key)
    if hm:
        hm_lines = []
        for f in hm:
            if f.get("status") == "secret":
                kb_hint = ""
                if is_scene_all:
                    holders = [name_of(pack, k) for k in (f.get("known_by") or []) if k in chars]
                    if holders:
                        kb_hint = f" · chỉ {', '.join(holders)} biết"
                tag = f"[BÍ MẬT CHƯA LỘ{kb_hint}" + (f" — chỉ lộ khi: {f.get('reveal_when')}" if f.get("reveal_when") else "") + "]"
            elif _is_init_bg_fact(pack, f):
                tag = "[VIỆC NỀN LÚC MỞ ĐẦU — tạm gác lại nếu đang có tương tác khác]"
            else:
                tag = "[SỰ THẬT]"
            hm_lines.append(f"- {tag} {rpformat.fill_placeholders(f['text'], user, sp_name)}")
        z4_mem = "[TRÍ NHỚ CỨNG & BÍ MẬT ĐƯỢC PHÉP BIẾT]\n" + "\n".join(hm_lines)
    else:
        z4_mem = ""

    # 4. Pronouns & Relationships
    if sp in chars:
        eff_parts, eff_focus = speaker_pronoun_context(pack, state, history, sp, ch_participants, dec=dec)
        pr = rpformat.resolve_pronouns(pack, state, sp, eff_parts, focus_id=eff_focus)
        pr_lines = pr["lines"]
        if v4_style and pr_lines:
            compact_pr = []
            for pline in pr_lines:
                if "[ĐANG NÓI CHUYỆN TRỰC TIẾP]" in pline:
                    compact_pr.append(pline)
                else:
                    compact_pr.append(re.sub(r"\s*\([^)]*chế độ \[[^\]]+\]\):", ":", pline))
            pr_lines = compact_pr
        z4_pronouns = "[XƯNG HÔ LƯỢT NÀY]\n" + ("\n".join(pr_lines) or "- Dùng xưng hô tự nhiên theo vai.")
    elif is_scene_all and scene_cids:
        sc_pr_lines = []
        for cid in scene_cids:
            pr_c = rpformat.resolve_pronouns(pack, state, cid, ch_participants, focus_id=focus_target(history, cid))
            c_lines = pr_c.get("lines") or []
            if c_lines:
                sc_pr_lines.append(f"* {name_of(pack, cid)}:")
                sc_pr_lines.extend(f"  {l}" for l in c_lines)
        z4_pronouns = "[XƯNG HÔ LƯỢT NÀY]\n" + ("\n".join(sc_pr_lines) or "- Mỗi nhân vật dùng xưng hô tự nhiên theo vai.")
    else:
        pr = {"summary_text": "", "tier": "default"}
        z4_pronouns = "[XƯNG HÔ LƯỢT NÀY]\n- Ngôi thứ ba khách quan của người dẫn truyện."

    # 5. Stage Directions & Witnesses Anti-Metagaming Boundary
    dir_lines = [f"Loại lượt: {dec.get('turn_type_label', '')}."]
    ch_label = "nhắn riêng 1-1" if ch_type == "dm_text" else ("nhóm chat" if ch_type == "group_text" else "trực tiếp")
    if mode_key == "texting" or (ch_type in ("dm_text", "group_text") and comm_medium != "spoken"):
        dir_lines.append(prompts.render("writer.channel_texting", ch_type=ch_label))
        if isinstance(v3_pack, dict):
            dir_lines.append(
                "Viết phần tin nhắn điện thoại như chat thật (1–4 dòng ngắn tự nhiên, không bọc tin nhắn trong dấu ngoặc kép \"...\" và không tự viết nhãn kỹ thuật). "
                "Nếu vừa nhắn tin riêng vừa hành động/nói ra tiếng công khai với người trong phòng trong cùng một lượt, hãy tách bằng một dòng trống: "
                "dùng định dạng trích dẫn `> nội dung tin nhắn` cho từng dòng tin gửi qua điện thoại, còn lời nói miệng với người trong phòng viết bình thường bằng `*...*` và \"...\"."
            )
    elif eff_state_id in ("voice_call", "video_call", "speakerphone_call") or (ch_type in ("dm_text", "group_text") and comm_medium == "spoken"):
        dir_lines.append(prompts.render("writer.channel_voice_call", ch_type=ch_label))
        if isinstance(v3_pack, dict):
            dir_lines.append("Mở đầu phần cuộc gọi bằng một dòng riêng `[Cuộc gọi: đang gọi]`, `[Cuộc gọi: đã nghe]` hoặc `[Cuộc gọi: gọi nhỡ]` cho đúng tình huống; nếu cuộc gọi kết thúc giữa chừng thì thêm dòng `[Hết cuộc gọi]`.")
        if eff_state_id == "video_call":
            dir_lines.append("Đang gọi VIDEO bật camera: người bên kia thấy hình ảnh/ánh sáng xung quanh bạn; có thể tả ngắn biểu cảm hoặc khung hình trước camera.")
        elif eff_state_id == "speakerphone_call":
            dir_lines.append("Cuộc gọi đang BẬT LOA NGOÀI: mọi người có mặt cùng phòng đều nghe rõ cả hai đầu dây.")
    else:
        # V4 has its own shape (action then dialogue, short, 2 messages for 2 people); legacy keeps its prompt.
        dir_lines.append(prompts.get_text("writer.v4_shape_in_person" if v4_style else "writer.channel_in_person"))
        in_person_shape = True
        if isinstance(v3_pack, dict):
            dir_lines.append(
                "Nếu nhân vật đồng thời rút điện thoại nhắn riêng cho ai đó ngay trong lúc đang ở chung phòng, hãy tách phần tin nhắn sau một dòng trống (nêu rõ ngắn gọn đang nhắn cho ai rồi đặt từng dòng tin nhắn dưới dạng `> nội dung tin nhắn`, không ghi nhãn kỹ thuật)."
            )
        if isinstance(v3_pack, dict):
            if eff_state_id == "private_whisper":
                dir_lines.append("CHẾ ĐỘ THÌ THẦM 1-1: Nói rất nhỏ sát tai/góc riêng chỉ để người đối diện nghe; người khác cùng phòng không nghe được nội dung. Bọc lời thì thầm trong dấu ngã, ví dụ ~\"...\"~.")
            elif eff_state_id == "subgroup_aside":
                dir_lines.append("CHẾ ĐỘ NHÓM NHỎ TÁCH GÓC: Chỉ trao đổi riêng trong nhóm nhỏ ở góc tách biệt, giữ kín với người ngoài góc.")
            elif eff_state_id == "written_note":
                dir_lines.append("CHẾ ĐỘ MẨU GIẤY / GHI CHÚ KÍN: Nhân vật vừa nhận/đọc chữ viết kín đáo — đáp lại bằng mẩu giấy, cái gật/liếc nhẹ hoặc giữ vẻ mặt tự nhiên với xung quanh.")
            elif eff_state_id == "nonverbal_signal":
                dir_lines.append("CHẾ ĐỘ RA HIỆU KHÔNG LỜI: Phản ứng chủ yếu bằng ánh mắt, biểu cảm kín hoặc cử chỉ nhẹ đáp lại tín hiệu vừa nhận; không nói toẹt ra giữa phòng.")
            elif eff_state_id == "screen_share":
                dir_lines.append("CHẾ ĐỘ XEM CHUNG MÀN HÌNH: Nhân vật vừa nhìn trực tiếp nội dung trên màn hình được đưa xem — phản hồi bám sát nội dung trên màn hình đó.")
            elif eff_state_id == "door_barrier":
                dir_lines.append("CHẾ ĐỘ QUA CÁNH CỬA: Giao tiếp bị ngăn bởi cánh cửa (đứng ngoài hoặc vọng qua cửa); chỉ mô tả âm thanh/tầm nhìn hợp lý qua khe cửa.")
            elif eff_state_id == "intimate_secluded":
                dir_lines.append("CHẾ ĐỘ RIÊNG TƯ KÍN ĐÁO: Không gian đã khép kín/khuất tầm nhìn — phản ứng tự nhiên theo mức độ thân mật hiện tại.")

    if sp in chars:
        if isinstance(v3_pack, dict):
            other_main = [name_of(pack, c) for c in (v3_pack.get("local_others") or []) if c != sp]
        else:
            other_main = [name_of(pack, c) for c in ch_participants if c not in ("user", sp)]
        other_suffix = f" ({', '.join(other_main)})" if other_main else ""
        dir_lines.append(prompts.render("writer.stay_in_character", speaker_name=sp_name, other_main_suffix=other_suffix))
        if dec.get("entering"):
            dir_lines.append(f"{sp_name} vừa mới bước vào cảnh ở lượt này: mở đầu tự nhiên bằng sự xuất hiện đó.")
        # Case #19: Khi co nguoi thu 3 vua vao giua canh rieng tu (private -> public dot ngot)
        co_npcs_now = rpformat.co_located_npcs(pack, state, anchor_loc) if isinstance(v3_pack, dict) else rpformat.co_located_npcs(pack, state)
        if ch_type == "in_person" and len(co_npcs_now) >= 2:
            just_entered_other = any(
                other_c != sp and (
                    other_c in (dec.get("seen_physical") or [])
                    or (len(history) - int(((state.get("entities") or {}).get(other_c) or {}).get("entered_turn", -99))) <= 1
                )
                for other_c in co_npcs_now
            )
            sp_u_edge = (((state.get("relationships") or {}).get("edges") or {}).get(sp) or {}).get("user") or {}
            ov_priv = (sp_u_edge.get("overrides") or {}).get("private") or {}
            dflt_pair = sp_u_edge.get("default") or {}
            ov_pub = (sp_u_edge.get("overrides") or {}).get("public_formal") or dflt_pair
            if just_entered_other and ov_priv and (ov_priv.get("self"), ov_priv.get("call")) != (ov_pub.get("self"), ov_pub.get("call")):
                dir_lines.append("(Lưu ý diễn xuất: Có người khác vừa bước vào nên không còn ở riêng tư nữa — hãy chuyển sang xưng hô công khai một cách tự nhiên, khéo giữ ý.)")
        # Case #21: Khi User co tinh be xung ho da khoa
        if dec.get("pronoun_break"):
            dir_lines.append(f"(Lưu ý diễn xuất: Bình thường {user} dùng cách xưng hô đã khóa, nhưng ở tin vừa rồi {user} bất ngờ đổi sang kiểu '{dec['pronoun_break']}' — {sp_name} hãy phản ứng tự nhiên trước sự đổi tông giọng này.)")
    elif is_scene_all and scene_cids:
        absent_names = [name_of(pack, c["char_id"]) for c in (pack.get("cast") or []) if c["char_id"] not in scene_cids]
        absent_suffix = f" ({', '.join(absent_names)})" if absent_names else ""
        dir_lines.append(prompts.render("writer.stay_in_scene", scene_names=scene_names, absent_suffix=absent_suffix))
        seen_now = [name_of(pack, c) for c in (dec.get("seen_physical") or []) if c in scene_cids]
        if seen_now and ch_type == "in_person":
            dir_lines.append(f"{', '.join(seen_now)} vừa mới xuất hiện/bước vào cảnh ở lượt này: hãy tả sự xuất hiện đó một cách tự nhiên.")
        if dec.get("pronoun_break") and dec.get("addressee") in scene_cids:
            t_nm = name_of(pack, dec["addressee"])
            dir_lines.append(f"(Lưu ý diễn xuất: {user} vừa bất ngờ đổi xưng hô sang '{dec['pronoun_break']}' với {t_nm} — hãy để {t_nm} phản ứng tự nhiên.)")
    else:
        absent_names = [name_of(pack, c["char_id"]) for c in (pack.get("cast") or []) if c["char_id"] not in rpformat.co_located_npcs(pack, state)]
        dir_lines.append(
            "Chỉ tả cảnh/nhân vật phụ hoặc đưa nhân vật chính vắng mặt vào cảnh nếu hợp lý ("
            + (", ".join(absent_names) or "không còn ai")
            + "); nhân vật vừa vào chỉ nói tối đa 1–2 câu ngắn để chào."
        )

    # Case #9: Nguoi dung o ngoai cua (at_door) chua nhin thay trong phong
    for cid in ch_participants:
        if cid != "user" and ((state.get("entities") or {}).get(cid) or {}).get("at_door") == anchor_loc:
            dir_lines.append(f"{name_of(pack, cid)} hiện đang đứng Ở NGOÀI CỬA (chỉ nghe thấy tiếng vọng qua cửa, chưa nhìn thấy cảnh bên trong phòng cho tới khi cửa được mở).")

    if sp in chars:
        blind_turns = [
            f"#{m.get('turn_id', win_start + idx + 1)}"
            for idx, m in enumerate(working)
            if isinstance(m.get("witnesses"), list) and sp not in m["witnesses"] and m["speaker"] != sp
        ]
        if blind_turns:
            dir_lines.append(prompts.render("writer.witness_boundary", speaker_name=sp_name, blind_turns=", ".join(blind_turns)))
    elif is_scene_all and scene_cids:
        for cid in scene_cids:
            c_blind = [
                f"#{m.get('turn_id', win_start + idx + 1)}"
                for idx, m in enumerate(working)
                if isinstance(m.get("witnesses"), list) and cid not in m["witnesses"] and m["speaker"] != cid
            ]
            if c_blind:
                dir_lines.append(prompts.render("writer.witness_boundary", speaker_name=name_of(pack, cid), blind_turns=", ".join(c_blind)))

    minors = rpformat.minors_present(pack, state)
    if minors:
        dir_lines.append(prompts.render("writer.minor_boundary", minors=", ".join(minors)))

    is_continue = not history or history[-1]["speaker"] != "user"
    offscreen_director = (
        isinstance(v3_pack, dict)
        and sp in chars
        and ch_type == "in_person"
        and not v3_pack.get("user_co_located", True)
    )
    if offscreen_director:
        loc_lbl = v3_pack.get("speaker_location_name") or "vị trí hiện tại"
        tw_lbl = v3_pack.get("toward_name") or "người đối diện"
        dir_lines.append(
            f"Bám theo tình huống vừa dẫn tại {loc_lbl}; phản hồi tự nhiên với người đang đối diện cùng chỗ ({tw_lbl}), không tự nhảy sang nơi khác."
        )
    elif is_continue:
        dir_lines.append(prompts.render("writer.flow_continue", user=user))
    elif v4_style and sp in chars:
        # V4: the reply starts from where the character stands in the scene; the player is part of it, not all of it.
        dir_lines.append(
            f"Đáp lại điều {user} vừa nói hoặc làm từ chỗ đứng của {sp_name} trong cảnh (đang làm gì, muốn gì, để ý thấy gì). "
            f"Không tự ý nhảy thời gian hay đổi địa điểm."
        )
    else:
        dir_lines.append(prompts.render("writer.flow_reply", user=user))

    dir_lines.append(f"Nhịp kịch tính hiện tại [{vibe_label}]: {vibe_directive}")

    z4_dir = "[LƯU Ý DIỄN XUẤT]\n" + "\n".join(f"- {x}" for x in dir_lines)

    # 6. Dat nhip hoi thoai sat day de Writer bat dung giong van tu nhien
    tail_parts = []
    if history:
        last_m = history[-1]
        last_who = user if last_m["speaker"] == "user" else name_of(pack, last_m["speaker"])
        if v4_style:
            if last_m["speaker"] != "user":
                last_u = next((m for m in reversed(history[:-1]) if m.get("speaker") == "user"), None)
                tail_parts.append(
                    f"Diễn tiếp ngay sau phản ứng của {last_who}"
                    + (f" (trong tình huống của {user})" if (last_u and not offscreen_director) else "")
                    + "."
                )
            else:
                tail_parts.append(
                    "Bối cảnh vừa dẫn tại hiện trường cần diễn tiếp."
                    if offscreen_director
                    else f"Lượt này đáp lại tin vừa rồi của {last_who}, từ góc của {sp_name}."
                )
        elif last_m["speaker"] != "user":
            last_u = next((m for m in reversed(history[:-1]) if m.get("speaker") == "user"), None)
            if last_u:
                u_prefix = (
                    "Bối cảnh/tình huống vừa được dẫn trước đó:"
                    if offscreen_director
                    else f"Tình huống gốc do {user} vừa khởi xướng:"
                )
                tail_parts.append(
                    f"{u_prefix}\n{user}: {last_u.get('content', '')}\n\n"
                    f"Phản ứng vừa rồi của {last_who} ngay trước lượt của bạn:\n{last_who}: {last_m.get('content', '')}"
                )
            else:
                tail_parts.append(f"Tin vừa rồi cần đáp lại:\n{last_who}: {last_m.get('content', '')}")
        else:
            if offscreen_director:
                tail_parts.append(f"Bối cảnh vừa dẫn tại hiện trường cần diễn tiếp:\n{last_m.get('content', '')}")
            else:
                tail_parts.append(f"Tin vừa rồi cần đáp lại:\n{last_who}: {last_m.get('content', '')}")
    if sp in chars:
        if v4_style:
            tail_parts.append(
                f"[NHỊP DIỄN XUẤT & KIỂM CHỨNG — {sp_name}]\n"
                f"Xuất vai {sp_name}: (1) Đứng trong cảnh mà phản ứng đúng cường độ hiện trường (việc đang làm, điều đang muốn, "
                f"người và vật quanh mình); bỏ việc vặt khi có biến cố; "
                f"(2) Chỉ dùng dữ kiện đã chứng kiến & đúng vị trí/thời gian; "
                f"(3) Tạo 1 bước mới cho cảnh, không lặp đạo cụ, cử chỉ, câu mở đầu của các lượt gần đây; "
                f"(4) Khóa đúng xưng hô ở trên; (5) Đúng HÌNH DẠNG TIN của kênh (gọn như tin nhắn: hành động rồi thoại), "
                f"không kết bằng câu hỏi trợ lý."
            )
        else:
            tail_parts.append(prompts.render("writer.tail_character", speaker_name=sp_name))
    elif is_scene_all and scene_cids:
        tail_parts.append(prompts.render("writer.tail_scene", scene_names=scene_names, user=user))
        if requested:
            names = ", ".join(f"{name_of(pack, cid)} [id: {cid}]" for cid in requested)
            tail_parts.append(f"Người chơi đang giao lời cho từng người sau: {names}. Cho mỗi người một phản hồi riêng.")
    else:
        tail_parts.append(prompts.get_text("writer.tail_narrator"))
    if v4 and not v4_style and in_person_shape and sp in chars:
        # Last words before the reply: they override the length in the checklist above.
        style_key = {"concise": "writer.style_concise", "detailed": "writer.style_detailed"}.get(writer_style)
        if style_key:
            tail_parts.append(prompts.get_text(style_key))
        tail_parts.append(prompts.get_text("writer.split_two_people"))
    z4_tail = "\n\n".join(tail_parts)

    # Long-term memory (beliefs, witnessed events) is a fact source, so both layouts keep it.
    z4_rag = v3_pack.get("rag_block", "") if v4 else ""
    z4_threads = v3_pack.get("threads_block", "") if v4 else ""
    z4_psych = v3_pack.get("psychology_block", "") if v4_style else ""
    z4_director = v3_pack.get("director_block", "") if isinstance(v3_pack, dict) else ""
    z4_speaker_block = "\n\n".join(p for p in [z4_speaker, z4_psych] if p)
    z4_player = _player_signals(pack, history, sp, user) if isinstance(v3_pack, dict) else ""
    z4_repeat = (
        _repetition_guard(
            history, sp, sp_name, names=[user] + [name_of(pack, c) for c in chars],
            prev_name=(name_of(pack, history[-1]["speaker"]) if history and history[-1]["speaker"] in chars else None),
        )
        if isinstance(v3_pack, dict) and sp in chars
        else ""
    )
    z4_outfits = _present_outfits(pack, state, sp, v3_pack, user) if v4 and sp in chars else ""
    z4_pov = v3_pack.get("pov_block", "") if v4 and sp in chars else ""
    if v4 and sp in chars and v3_pack.get("ambient_block"):
        z4_pov = "\n".join(p for p in (z4_pov, v3_pack["ambient_block"]) if p)
    zone4 = "\n\n".join(
        p for p in [z4_state, z4_lore, z4_mem, z4_rag, z4_threads, z4_dir, z4_speaker_block, z4_outfits, z4_pov, z4_pronouns, z4_director, z4_player, z4_repeat, z4_tail]
        if p
    )

    return [
        {"role": "system", "content": zone1},
        {"role": "user", "content": zone2_3},
        {"role": "user", "content": zone4},
    ]


def writer_messages(pack, state, history, dec, active_lore=None):
    """Alias tuong thich ten cu -> goi compile_context_4zones."""
    return compile_context_4zones(pack, state, history, dec, active_lore=active_lore)

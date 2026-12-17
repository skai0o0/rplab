"""Vietnamese pronoun rules, directional edge resolution, and speaker focus helpers."""

import copy
import re

from .constants import NARRATOR, SCENE_SPEAKER
from .spatial import location_tags

DEFAULT_PRONOUN_DEFAULTS = {
    "close_peer": {"self": "tui", "call": "ông/bà"},
    "acquaintance": {"self": "mình", "call": "bạn"},
    "elder_formal": {"self": "em", "call": "anh/chị"},
    "angry": {"self": "tôi", "call": "ông/bà"},
}

_MALE_CALLS = ("ông", "anh", "thầy", "chú", "bác")
_FEMALE_CALLS = ("bà", "chị", "cô", "dì")
_TO_FEMALE = {"ông": "bà", "anh": "chị", "thầy": "cô"}
_TO_MALE = {"bà": "ông", "chị": "anh"}


def norm_gender(g):
    s = str(g or "").strip().lower()
    if s in ("nam", "male", "m", "trai", "con trai"):
        return "nam"
    if s in ("nữ", "nu", "female", "f", "gái", "con gái"):
        return "nu"
    return ""


def gender_of(pack, tid):
    if tid == "user":
        return norm_gender((pack.get("user") or {}).get("gender"))
    return norm_gender((((pack.get("characters") or {}).get(tid) or {}).get("meta") or {}).get("gender"))


def adapt_call(call, gender, fallback_name=""):
    """Tách 'ông/bà', 'thầy/cô/anh/chị'... theo giới tính target; đổi ông<->bà, anh<->chị nếu sai giới."""
    c = str(call or "").strip()
    if "/" in c:
        opts = [o.strip() for o in c.split("/") if o.strip()]
        pool = _MALE_CALLS if gender == "nam" else _FEMALE_CALLS if gender == "nu" else ()
        pick = next((o for o in opts if o.split()[0].lower() in pool), None) if pool else None
        if pick is None:
            pick = next((o for o in opts if o.split()[0].lower() not in _MALE_CALLS + _FEMALE_CALLS), None) or fallback_name or (opts[0] if opts else "")
        c = pick
    if not c:
        return c
    head, sep, rest = c.partition(" ")
    hl = head.lower()
    rep = _TO_FEMALE.get(hl) if gender == "nu" else _TO_MALE.get(hl) if gender == "nam" else None
    if rep:
        head = rep.capitalize() if head[:1].isupper() else rep
    return head + (sep + rest if rest else "")


USER_PRONOUN_PAIRS = {
    "tui_ong_ba": "Xưng tui và/hoặc gọi đối phương là ông, bà (kể cả câu ngắn chỉ gọi 'bà' hoặc 'ông', vd 'ăn chưa vậy bà?')",
    "tao_may": "Xưng tao và/hoặc gọi đối phương là mày",
    "minh_cau": "Xưng mình hoặc tớ, gọi đối phương là cậu",
    "anh_chi_em": "Xưng anh hoặc chị, gọi đối phương là em",
    "em_anh_chi": "Xưng em, gọi đối phương là anh hoặc chị",
    "toi_cau_ban": "Xưng tôi, gọi đối phương là cậu / bạn / anh / chị / cô (lịch sự, giữ khoảng cách)",
    "unclear": "Chưa rõ xưng hô (không có đại từ xưng hô trực tiếp nào trong câu, ví dụ 'Đi ăn không?')",
}


def infer_reciprocal(pair, ug, cg):
    """Suy diễn cặp xưng hô đối xứng (edge_user_to_char, edge_char_to_user) từ pair và giới tính."""
    u_is_f = (norm_gender(ug) == "nu")
    c_is_f = (norm_gender(cg) == "nu")
    table = {
        "tui_ong_ba": (
            {"self": "tui", "call": "bà" if c_is_f else "ông"},
            {"self": "tui", "call": "bà" if u_is_f else "ông"},
        ),
        "tao_may": (
            {"self": "tao", "call": "mày"},
            {"self": "tao", "call": "mày"},
        ),
        "minh_cau": (
            {"self": "mình", "call": "cậu"},
            {"self": "mình", "call": "cậu"},
        ),
        "anh_chi_em": (
            {"self": "chị" if u_is_f else "anh", "call": "em"},
            {"self": "em", "call": "chị" if u_is_f else "anh"},
        ),
        "em_anh_chi": (
            {"self": "em", "call": "chị" if c_is_f else "anh"},
            {"self": "chị" if c_is_f else "anh", "call": "em"},
        ),
        "toi_cau_ban": (
            {"self": "tôi", "call": "cậu"},
            {"self": "tôi", "call": "cậu"},
        ),
    }
    return copy.deepcopy(table.get(pair))


# Nouns that contain a pronoun-looking syllable but never address anyone ("đàn bà", "tú bà", "anh trai").
_COMPOUND_NON_SECOND = (
    "đàn ông", "đàn bà", "ông trời", "ông bà", "ông già", "bà già", "ông chủ", "bà chủ",
    "ông nội", "bà nội", "ông ngoại", "bà ngoại", "ông thầy", "bà cô",
    "ông chú", "ông bác", "ông bảo vệ", "bà bán", "ông bán", "cậu ấm", "cậu chủ", "cô cậu",
    "tú bà", "bà con", "bà xã", "ông xã", "bà cụ", "ông cụ", "bà mẹ", "ông bố", "bà hoàng", "ông hoàng",
    "ông trùm", "ông tướng", "bà la sát", "ông kẹ", "bà đỡ", "bà mối", "cậu bé", "cậu bạn", "cậu nhóc",
    "anh em", "chị em", "đàn anh", "đàn chị", "anh trai", "chị gái", "anh chàng", "anh hùng", "mặt mày",
)
KIN_TERMS = ("ông", "bà", "anh", "chị", "em", "cậu", "cô", "chú", "bác", "thầy", "dì", "mợ")
_KIN_RE = "|".join(KIN_TERMS)
# "bà ấy", "cậu ta", "cái ông này" — talking ABOUT someone, not to them.
_THIRD_PERSON_RE = re.compile(rf"(?:\b(?:cái|thằng|con|lão|mụ)\s+)?\b(?:{_KIN_RE})\s+(?:ấy|ta|kia|nọ|này|đó)\b", re.I)
# "hai bà ông", "mấy bà", "các anh chị" — a group address; one plural word cannot be checked per listener.
_GROUP_ADDRESS_RE = re.compile(rf"\b(?:hai|ba|mấy|các|tụi|bọn|cả)\s+(?:{_KIN_RE})(?:\s+(?:{_KIN_RE}))*\b", re.I)
_KIN_NAME_RE = re.compile(rf"\b({_KIN_RE})\s+([^\W\d_]+)", re.I)
# Words quoted inside dialogue ('tú bà', 'vả') are cited, not spoken to anyone.
_CITED_RE = re.compile(r"(?<!\w)['‘][^'’\n]{1,40}['’](?!\w)")


def strip_non_address(text, names=()):
    """Drop every pronoun-looking word in a line of dialogue that does not address the listener.

    What is left can be checked for the speaker's own xưng/gọi words: compound nouns, cited words,
    group address, talk about someone ("bà ấy", "cậu ta") and kin term + name ("bà Ngân") are removed.
    """
    s = _CITED_RE.sub(" ", str(text or ""))
    for phrase in sorted(_COMPOUND_NON_SECOND, key=len, reverse=True):
        s = re.sub(rf"\b{re.escape(phrase)}\b", " ", s, flags=re.I)
    s = _THIRD_PERSON_RE.sub(" ", s)
    s = _GROUP_ADDRESS_RE.sub(" ", s)
    for nm in sorted({str(n).strip() for n in names if str(n or "").strip()}, key=len, reverse=True):
        s = re.sub(rf"\b(?:{_KIN_RE})\s+{re.escape(nm)}(?!\w)", " ", s, flags=re.I)
    # kin term + any other proper name ("bà Tư", "ông Hai"): a name, even of someone not in the cast.
    return _KIN_NAME_RE.sub(lambda m: " " if m.group(2)[:1].isupper() else m.group(0), s)


def detect_user_pronoun_pair(text, pack=None, target_cid=None):
    """Nhan dien cap xưng hô user dung trong loi thoai truc tiep (0ms Python)."""
    raw = str(text or "").strip()
    if not raw:
        return None
    quotes = re.findall(r'["“]([^"”]+)["”]', raw)
    cleaned = " ".join(quotes) if quotes else re.sub(r"\*[^*]+\*", " ", raw)

    other_names = set()
    if pack:
        for cid, c in (pack.get("characters") or {}).items():
            if cid == target_cid:
                continue
            meta = c.get("meta") or {}
            if meta.get("name"):
                other_names.add(meta["name"])
                other_names.add(meta["name"].split()[-1])
            other_names.update(a for a in (meta.get("aliases") or []) if a)
    cleaned = strip_non_address(cleaned, other_names)

    s = cleaned.lower()
    if re.search(r"\b(tao|mày)\b", s):
        return "tao_may"
    if re.search(r"\b(tui|ông|bà)\b", s):
        return "tui_ong_ba"
    if re.search(r"\btớ\b", s) or (re.search(r"\bmình\b", s) and re.search(r"\bcậu\b", s)):
        return "minh_cau"
    if re.search(r"\btôi\b", s) and re.search(r"\b(cậu|bạn)\b", s):
        return "toi_cau_ban"
    if (re.search(r"\banh\b", s) or re.search(r"\bchị\b", s)) and re.search(r"\bem\b", s):
        if re.search(r"\bem\s+(?:ơi|à|ạ|nha|nhé|hả|nè)\b", s) or re.search(r"\b(?:ơi|vậy|nha|nhé|hả|nè|đi)\s+em\b", s):
            return "anh_chi_em"
        if re.search(r"\b(?:anh|chị)\s+(?:ơi|à|ạ|nha|nhé|hả|nè)\b", s) or re.search(r"\b(?:ơi|vậy|nha|nhé|hả|nè|đi|ạ)\s+(?:anh|chị)\b", s):
            return "em_anh_chi"
    return None


def forbidden_pronouns(self_p, call_p, target_gender=""):
    """Sinh tối đa 6 đại từ cấm ngược chiều để chặn LLM trượt xưng hô."""
    s_low = str(self_p or "").strip().lower()
    c_low = str(call_p or "").strip().lower()
    c_head = c_low.split()[0] if c_low else ""
    allowed = {s_low, c_low, c_head} - {""}
    g = norm_gender(target_gender)
    if g == "nu":
        candidates = ["ông", "anh", "cậu", "tớ", "bạn", "tôi", "mình", "em", "tao", "mày"]
    elif g == "nam":
        candidates = ["cậu", "tớ", "bạn", "bà", "em", "tôi", "chị", "mình", "tao", "mày"]
    else:
        candidates = ["bà", "cậu", "tớ", "bạn", "tôi", "anh", "chị", "ông", "tao", "mày"]
    return [w for w in candidates if w not in allowed][:6]


def _infer_pronouns_from_text(text):
    """Tu nhan dien cap xung ho tieng Viet dac trung tu mo ta / vi du hoi thoai cua card."""
    s = (text or "").lower()
    if not s.strip():
        return None
    # Uu tien mau khai bao tuong minh truoc (vd: "xưng tui - gọi ông", "xưng tôi, gọi cậu")
    explicit = re.search(
        r"xưng\s+[\"']?(tui|tôi|tao|em|anh|chị|tớ|mình)[\"']?\s*[-–,/và\s]+(?:gọi\s+)?[\"']?(ông/bà|ông|bà|mày|cậu|anh/chị|anh|chị|em|cưng|bạn)[\"']?",
        s,
    )
    if explicit:
        return {"self": explicit.group(1), "call": explicit.group(2)}
    # Nhan dien theo dau hieu khau ngu & hoi thoai thuc te
    if re.search(r"\btao\b", s) and re.search(r"\bmày\b", s):
        return {"self": "tao", "call": "mày"}
    if re.search(r"\btui\b", s) and re.search(r"\b(ông|bà)\b", s):
        has_ong = bool(re.search(r"\bông\b", s))
        has_ba = bool(re.search(r"\bbà\b", s))
        call = "ông" if (has_ong and not has_ba) else ("bà" if (has_ba and not has_ong) else "ông/bà")
        return {"self": "tui", "call": call}
    if re.search(r"\btôi\b", s) and re.search(r"\bcậu\b", s):
        return {"self": "tôi", "call": "cậu"}
    if re.search(r"\btớ\b", s) and re.search(r"\bcậu\b", s):
        return {"self": "tớ", "call": "cậu"}
    if re.search(r"\bchị\b", s) and re.search(r"\b(em|cưng)\b", s):
        return {"self": "chị", "call": "em"}
    if re.search(r"\banh\b", s) and re.search(r"\bem\b", s):
        return {"self": "anh", "call": "em"}
    if re.search(r"\bem\b", s) and re.search(r"\b(anh|chị)\b", s):
        has_anh = bool(re.search(r"\banh\b", s))
        has_chi = bool(re.search(r"\bchị\b", s))
        call = "anh" if (has_anh and not has_chi) else ("chị" if (has_chi and not has_anh) else "anh/chị")
        return {"self": "em", "call": call}
    if re.search(r"\btui\b", s):
        return {"self": "tui", "call": "ông/bà"}
    return None


def _parse_pronoun_pair(raw):
    if isinstance(raw, dict):
        return {"self": str(raw.get("self", "tui")).strip(), "call": str(raw.get("call", "ông/bà")).strip()}
    s = str(raw or "").strip()
    if "-" in s:
        a, b = s.split("-", 1)
        return {"self": a.strip(), "call": b.strip()}
    if "–" in s:
        a, b = s.split("–", 1)
        return {"self": a.strip(), "call": b.strip()}
    return {"self": s or "tui", "call": "ông/bà"}


def _infer_dialect(tone):
    t = (tone or "").lower()
    if "nam" in t:
        return "Nam Bộ"
    if "bắc" in t:
        return "Bắc Bộ"
    if "trung" in t:
        return "Trung Bộ"
    return "Trung tính"



def has_authored_pronouns(pack, src_id, dst_id):
    """Return True when the world/card pack explicitly defines pronouns for `src_id -> dst_id`."""
    world_edge = (((pack or {}).get("relationships") or {}).get("edges") or {}).get(src_id, {}).get(dst_id)
    if not isinstance(world_edge, dict) or world_edge.get("is_fallback"):
        return False
    dflt = world_edge.get("default")
    return isinstance(dflt, dict) and bool(str(dflt.get("self") or "").strip()) and bool(str(dflt.get("call") or "").strip())


def restore_authored_pronouns(pack, state):
    """Restore authored `default` & `overrides` pronouns clobbered by `lock='observed'`, keeping dynamic scores."""
    raw_edges = ((pack or {}).get("relationships") or {}).get("edges") or {}
    edges = ((state or {}).get("relationships") or {}).get("edges")
    if not isinstance(edges, dict):
        return 0
    restored = 0
    for src_id, row in edges.items():
        if not isinstance(row, dict):
            continue
        for dst_id, edge in row.items():
            if not isinstance(edge, dict) or edge.get("lock") != "observed":
                continue
            if not has_authored_pronouns(pack, src_id, dst_id):
                continue
            authored = raw_edges[src_id][dst_id]
            edge["default"] = copy.deepcopy(authored["default"])
            edge["overrides"] = copy.deepcopy(authored.get("overrides") or {})
            if authored.get("lock"):
                edge["lock"] = authored["lock"]
            else:
                edge.pop("lock", None)
            edge["is_fallback"] = bool(authored.get("is_fallback", False))
            restored += 1
    return restored


def _resolve_sparse_edge(pack, edges, src_id, tgt_id):
    """Tra ve canh da khai bao, hoac fallback khong ep cung 'minh - ban' (is_fallback=True)."""
    if src_id in edges and tgt_id in edges[src_id]:
        edge = copy.deepcopy(edges[src_id][tgt_id])
        edge.setdefault("is_fallback", False)
        edge.setdefault("lock", edge.get("lock"))
        return edge
    target_name = pack["user"]["name"] if tgt_id == "user" else pack["characters"][tgt_id]["meta"]["name"].split()[-1]
    if src_id == "user":
        return {
            "tag": "quen biết",
            "level": 50,
            "is_fallback": True,
            "lock": None,
            "default": {"self": "tôi", "call": target_name, "ref_3rd": target_name},
            "overrides": {},
        }
    char_v2 = pack["characters"].get(src_id) or {}
    core = char_v2.get("core") or {}
    voice = char_v2.get("voice") or {}
    ip_samples = " ".join(((voice.get("modes") or {}).get("in_person") or {}).get("samples") or [])
    inferred = _infer_pronouns_from_text(
        "\n".join([core.get("character_sheet", ""), core.get("one_liner", ""), voice.get("tone", ""), ip_samples])
    )
    pd = voice.get("pronoun_defaults") or DEFAULT_PRONOUN_DEFAULTS
    base_pair = dict(inferred or pd.get("close_peer") or pd.get("acquaintance") or {"self": "tui", "call": "ông/bà"})
    src_age = (char_v2.get("meta") or {}).get("age")
    tgt_age = None if tgt_id == "user" else (((pack.get("characters") or {}).get(tgt_id) or {}).get("meta") or {}).get("age")
    target_is_elder = isinstance(src_age, int) and isinstance(tgt_age, int) and tgt_age - src_age >= 3
    formal_src = pd.get("elder_formal") if target_is_elder else (pd.get("acquaintance") or base_pair)
    formal = dict(formal_src or base_pair)
    angry = dict(pd.get("angry") or {"self": "tôi", "call": base_pair.get("call", "ông/bà")})
    tgt_gender = gender_of(pack, tgt_id)
    for pair in (base_pair, formal, angry):
        pair["call"] = adapt_call(pair.get("call", "ông/bà"), tgt_gender, target_name)
    return {
        "tag": "quen biết",
        "level": 50,
        "is_fallback": True,
        "lock": None,
        "default": {"self": base_pair["self"], "call": base_pair["call"], "ref_3rd": target_name},
        "overrides": {
            "private": dict(base_pair),
            "public_formal": dict(formal),
            "tense": dict(angry),
        },
    }



def co_located_npcs(pack, state, location_id=None):
    """Cast members at ``location_id`` (default: the player's place). No known place, no one is there."""
    entities = state.get("entities") or {}
    target_loc = location_id if location_id is not None else (entities.get("user") or {}).get("location_id")
    if not target_loc:
        return []
    return [c["char_id"] for c in (pack.get("cast") or []) if (entities.get(c["char_id"]) or {}).get("location_id") == target_loc]


_PRIVATE_FRAMES = ("private_whisper", "intimate_secluded")


def _earshot(pack, state, speaker_id, loc_id):
    """Who hears the speaker right now: the private frame's members, or everyone present at the place."""
    frame = state.get("interaction_frame") or {}
    if frame.get("state_id") in _PRIVATE_FRAMES and speaker_id in (frame.get("participants") or []):
        return set(frame.get("participants") or [])
    from .presence import present_entities_at  # local import: presence imports this module's helpers
    return set(present_entities_at(pack, state, loc_id)) | {speaker_id}


def resolve_pronouns(pack, state, speaker_id, channel_participants, focus_id=None):
    """Chon cap xung ho cho tung nguoi nghe.

    Thu tu: tense (speaker tuc gian hoac xung dot cang) > public_formal > private > default.
    "Cong khai" nghia la co NGUOI THU BA nghe duoc khi noi truc tiep, khong phai vi noi do gan nhan
    `public`: hai nguoi ban than dung giua rap van xung ho nhu cu; nhan tin thi khong ai khac nghe.
    "Rieng tu" la khong co nguoi thu ba va (dang nhan rieng hoac noi do khong phai noi dong nguoi).
    """
    if speaker_id not in (pack.get("characters") or {}):
        return {"tier": "default", "pairs": [], "ref_3rd": [], "lines": [], "summary_text": "", "strict_rule_text": "", "focus_rule_text": "", "focus_pair": None}
    entities = state.get("entities") or {}
    sp_ent = entities.get(speaker_id) or {}
    loc_id = sp_ent.get("location_id") or (entities.get("user") or {}).get("location_id")
    tags = set(location_tags(state.get("locations") or pack.get("locations") or {}, loc_id))
    ch_type = (state.get("active_channel") or {}).get("channel_type", "in_person")
    tension = int(state.get("tension", 1))
    sp_angry = (sp_ent.get("mood") == "angry")
    in_person = ch_type == "in_person"
    if in_person:
        hearers = _earshot(pack, state, speaker_id, loc_id)
    else:  # texting / calls: only the people in this channel read or hear it
        hearers = set(channel_participants) | {speaker_id}
    crowded_place = "public" in tags

    def _third_parties(tid):
        return hearers - {speaker_id, tid}

    listeners = hearers - {speaker_id}
    is_public = in_person and len(listeners) >= 2
    is_private = len(listeners) <= 1 and (not in_person or not crowded_place)

    edges = ((state.get("relationships") or {}).get("edges") or {}).get(speaker_id) or {}
    user_name = pack["user"]["name"]
    chars = pack.get("characters") or {}
    target_name = lambda tid: user_name if tid == "user" else (chars.get(tid, {}).get("meta", {}).get("name") or tid)

    raw_world_edges = (pack.get("relationships") or {}).get("edges") or {}
    pairs = []
    tiers_used = []
    for tid in channel_participants:
        if tid == speaker_id:
            continue
        edge = edges.get(tid) or _resolve_sparse_edge(pack, raw_world_edges, speaker_id, tid)
        is_stale_fb = (
            edge.get("tag") == "quen biết"
            and int(edge.get("level", 50)) == 50
            and (edge.get("default") or {}).get("self") == "mình"
            and (edge.get("default") or {}).get("call") == "bạn"
            and tid not in (raw_world_edges.get(speaker_id) or {})
        )
        if is_stale_fb:
            edge = _resolve_sparse_edge(pack, raw_world_edges, speaker_id, tid)
        is_fb = bool(edge.get("is_fallback", False)) or is_stale_fb
        lvl = int(edge.get("level", 50))
        ov = edge.get("overrides") or {}
        dflt = edge.get("default") or {"self": "tui", "call": "ông/bà"}
        tier = "default"
        pair = dflt
        # Chi kich hoat tense khi CHINH speaker dang buc boi (angry) hoac dung nhip xung dot (conflict)
        use_tense = sp_angry or (state.get("scene_vibe") in (None, "", "conflict") and tension >= 4 and lvl < 70)
        if use_tense:
            tier = "tense"
            pair = ov.get("tense") or dflt
        else:
            others = _third_parties(tid)
            if in_person and others and ov.get("public_formal"):
                tier = "public_formal"
                pair = ov["public_formal"]
            elif not others and (not in_person or not crowded_place) and ov.get("private"):
                tier = "private"
                pair = ov["private"]
        tiers_used.append(tier)
        tname = target_name(tid)
        short_name = user_name if tid == "user" else (chars.get(tid, {}).get("meta", {}).get("name") or tid).split()[-1]
        g = gender_of(pack, tid)
        self_val = pair.get("self", dflt.get("self", "tui"))
        call = adapt_call(pair.get("call", dflt.get("call", "ông/bà")), g, short_name)
        forb = forbidden_pronouns(self_val, call, g)
        pairs.append({
            "target_id": tid,
            "target_name": tname,
            "gender": g,
            "tier": tier,
            "is_fallback": is_fb,
            "lock": edge.get("lock"),
            "self": self_val,
            "call": call,
            "forbidden": forb,
            "tag": edge.get("tag", ""),
            "level": lvl,
        })

    if focus_id and any(p["target_id"] == focus_id for p in pairs):
        pairs.sort(key=lambda p: 0 if p["target_id"] == focus_id else 1)

    ref_3rd = []
    for c in pack.get("cast") or []:
        cid = c["char_id"]
        if cid == speaker_id or cid in channel_participants:
            continue
        edge = edges.get(cid) or {}
        r3 = (edge.get("default") or {}).get("ref_3rd") or chars[cid]["meta"]["name"].split()[-1]
        ref_3rd.append({"id": cid, "name": chars[cid]["meta"]["name"], "ref_3rd": r3})

    lines = []
    for p in pairs:
        g_label = "nam" if p["gender"] == "nam" else ("nữ" if p["gender"] == "nu" else "")
        g_prefix = f"{g_label}; " if g_label else ""
        focus_prefix = "[ĐANG NÓI CHUYỆN TRỰC TIẾP] " if (focus_id and p["target_id"] == focus_id) else ""
        forb_txt = f" (không dùng: {', '.join(p['forbidden'])})" if p.get("forbidden") else ""
        if p["is_fallback"]:
            lines.append(
                f"- {focus_prefix}Với {p['target_name']} ({g_prefix}{p['tag']}, chưa khóa cứng quan hệ): dùng đúng giọng và cách xưng hô tự nhiên trong hồ sơ nhân vật "
                f"(tham khảo gợi ý: \"{p['self']} - {p['call']}\"){forb_txt}"
            )
        else:
            lines.append(
                f"- {focus_prefix}Với {p['target_name']} ({g_prefix}{p['tag']}, thân thiết {p['level']}/100, chế độ [{p['tier']}]): xưng \"{p['self']}\", gọi \"{p['call']}\"{forb_txt}"
            )
    if ref_3rd:
        lines.append("- Khi nhắc ngôi thứ 3 về người vắng mặt: " + "; ".join(f"{r['name']} → gọi là \"{r['ref_3rd']}\"" for r in ref_3rd))

    strict_pairs = [p for p in pairs if (not p["is_fallback"]) or (p.get("lock") in ("manual", "observed"))]
    summary_text = "; ".join(f"với {p['target_name']}: xưng '{p['self']}' - gọi '{p['call']}'" for p in pairs)
    strict_rule_text = "; ".join(f"với {p['target_name']}: xưng '{p['self']}' - gọi '{p['call']}'" for p in strict_pairs)
    focus_strict = next((p for p in strict_pairs if p["target_id"] == focus_id), None) if focus_id else None
    focus_pair = next((p for p in pairs if p["target_id"] == focus_id), None) if focus_id else None
    focus_rule_text = (
        f"với {focus_strict['target_name']}: xưng '{focus_strict['self']}' - gọi '{focus_strict['call']}'"
        if focus_strict else ""
    )
    dominant_tier = tiers_used[0] if tiers_used else ("tense" if sp_angry else "public_formal" if is_public else "private" if is_private else "default")
    return {
        "tier": dominant_tier,
        "pairs": pairs,
        "ref_3rd": ref_3rd,
        "lines": lines,
        "summary_text": summary_text,
        "strict_rule_text": strict_rule_text,
        "focus_rule_text": focus_rule_text,
        "focus_pair": focus_pair,
    }



def speech_line(char, present_ids, user_name, names=None, state=None, pack=None):
    """1 dong cach noi + xưng hô cho luot nguoi dan truyen."""
    v2 = char.get("v2") or (pack and (pack.get("characters") or {}).get(char["id"]))
    if not v2:
        return f"- {char['name']}: {char.get('fields', {}).get('cach_noi', '')[:200]}"
    tone = (v2.get("voice") or {}).get("tone", "")
    if pack and state:
        pr = resolve_pronouns(pack, state, v2["id"], ["user"] + list(present_ids))
        xh_str = pr["summary_text"] or ""
        return f"- {v2['meta']['name']}: {xh_str}. {tone}"
    return f"- {v2['meta']['name']}: {tone}"



def cast_by_id(pack):
    """Map char_id -> dict tom tat thong nhat (tuong thich ca code cu)."""
    chars = pack.get("characters") or {}
    cast_map = {c["char_id"]: c for c in (pack.get("cast") or [])}
    out = {}
    for cid, v2 in chars.items():
        c_entry = cast_map.get(cid) or {}
        out[cid] = {
            "id": cid,
            "name": v2["meta"]["name"],
            "short": v2["core"]["one_liner"],
            "aliases": v2["meta"].get("aliases") or [v2["meta"]["name"].split()[-1]],
            "age": v2["meta"].get("age"),
            "role_in_world": c_entry.get("role_in_world", ""),
            "goal": c_entry.get("goal", ""),
            "v2": v2,
        }
    return out


def user_name_of(pack):
    u = pack.get("user")
    return u["name"] if isinstance(u, dict) else (u or "User")


def name_of(pack, cid):
    if cid == NARRATOR:
        return "Người dẫn truyện"
    if cid == SCENE_SPEAKER:
        return "Cả cảnh"
    if cid == "user":
        return user_name_of(pack)
    c = (pack.get("characters") or {}).get(cid)
    return c["meta"]["name"] if c else cid


def rp_history(history):
    """Chỉ giữ các lượt hội thoại RP thật, loại bỏ hoàn toàn tin nhắn lệnh ngoài băng (in_context=False / speaker='command')."""
    return [m for m in (history or []) if m.get("in_context", True) and m.get("speaker") != "command"]


def focus_target(history, speaker):
    """Người mà speaker đang đáp lời lượt này (tin gần nhất không phải của chính speaker/người dẫn truyện)."""
    for m in reversed(rp_history(history)):
        s = m.get("speaker")
        if s and s not in (speaker, NARRATOR, SCENE_SPEAKER):
            return s
    return "user"


def speaker_pronoun_context(pack, state, history, speaker_id, ch_participants=None, dec=None):
    """Resolve local participants & primary addressee for `speaker_id` so off-screen dyads don't bleed `user` pronouns."""
    chars = pack.get("characters") or {}
    base_parts = list(ch_participants or [])
    if speaker_id not in chars:
        return base_parts, focus_target(history, speaker_id)

    ch = state.get("active_channel") or {}
    ch_type = ch.get("channel_type", "in_person")
    entities = state.get("entities") or {}
    sp_loc = (entities.get(speaker_id) or {}).get("location_id")
    user_loc = (entities.get("user") or {}).get("location_id")
    toward = (dec or {}).get("reaction_toward")
    if toward == speaker_id or (toward != "user" and toward not in chars):
        toward = None

    if ch_type == "in_person" and sp_loc:
        local_parts = (["user"] if user_loc == sp_loc else []) + [
            c.get("char_id")
            for c in (pack.get("cast") or [])
            if c.get("char_id")
            and c.get("char_id") != speaker_id
            and (entities.get(c["char_id"]) or {}).get("location_id") == sp_loc
        ]
        if toward and toward not in local_parts and (toward != "user" or user_loc == sp_loc or not local_parts):
            local_parts.append(toward)
        eff_parts = local_parts if local_parts else base_parts
    else:
        eff_parts = list(base_parts)
        if toward and toward not in eff_parts:
            eff_parts.append(toward)

    hist_focus = focus_target(history, speaker_id)
    if toward and toward in eff_parts:
        eff_focus = toward
    elif hist_focus in eff_parts:
        eff_focus = hist_focus
    elif eff_parts:
        eff_focus = eff_parts[0]
    else:
        eff_focus = hist_focus
    return eff_parts, eff_focus


def is_pronoun_locked(state, char_id):
    edges = ((state.get("relationships") or {}).get("edges") or {})
    c2u = (edges.get(char_id) or {}).get("user") or {}
    u2c = (edges.get("user") or {}).get(char_id) or {}
    return bool(c2u.get("lock") in ("manual", "observed") or u2c.get("lock") in ("manual", "observed"))


def should_reciprocate(pack, state, char_id):
    for edges_src in (((state.get("relationships") or {}).get("edges") or {}), ((pack.get("relationships") or {}).get("edges") or {})):
        e = (edges_src.get(char_id) or {}).get("user") or {}
        if e.get("reciprocate") is False:
            return False
    cast_entry = next((x for x in (pack.get("cast") or []) if x.get("char_id") == char_id), {})
    if cast_entry.get("reciprocate") is False:
        return False
    c_v2 = (pack.get("characters") or {}).get(char_id) or {}
    if c_v2.get("reciprocate") is False or (c_v2.get("voice") or {}).get("reciprocate") is False:
        return False
    return True

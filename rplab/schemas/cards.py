"""Character Card (CCv2/CCv3/rplab-char-1/char-v2) validation, upgrading, and formatting."""

import copy
import re
import unicodedata

from rplab.domains.pronouns import (
    DEFAULT_PRONOUN_DEFAULTS,
    _infer_dialect,
    _infer_pronouns_from_text,
    _parse_pronoun_pair,
)

REQUIRED_V1 = ("id", "ten", "tuoi", "hu_cau", "mot_dong", "tinh_cach")
SELECT_LABELS = {"ngoai_hinh": "ngoại hình", "qua_khu": "quá khứ"}

_STOPWORDS = {
    "và", "hoặc", "nhưng", "mà", "nếu", "thì", "là", "của", "cho", "với", "trong", "ngoài",
    "trên", "dưới", "khi", "lúc", "từ", "đến", "tới", "về", "ở", "tại", "đang", "đã", "sẽ",
    "rất", "hơi", "quá", "lắm", "không", "chưa", "chẳng", "đừng", "hãy", "nên", "cần", "phải",
    "cái", "chiếc", "người", "bạn", "mình", "tôi", "tui", "nó", "họ", "anh", "chị", "em",
    "ông", "bà", "cô", "chú", "thầy", "một", "hai", "ba", "nhiều", "ít", "vài", "này", "kia",
    "đó", "đây", "nào", "gì", "sao", "như", "để", "vì", "bởi", "theo", "hay", "luôn", "thường",
}


class FormatError(ValueError):
    pass


def slug(text):
    plain = "".join(
        ch for ch in unicodedata.normalize("NFD", str(text or "").lower().replace("đ", "d"))
        if unicodedata.category(ch) != "Mn"
    )
    return re.sub(r"[^a-z0-9]+", "_", plain).strip("_") or "nv"


def _auto_keywords(*texts, limit=6):
    """Rut tu khoa don gian cho cac muc upgrade tu v1 -> v2."""
    seen, out = set(), []
    for txt in texts:
        if not txt:
            continue
        for w in re.findall(r"[A-Za-zÀ-ỹ0-9_]{3,}", str(txt)):
            wl = w.lower()
            if wl in _STOPWORDS or wl in seen or wl.isdigit():
                continue
            seen.add(wl)
            out.append(w)
            if len(out) >= limit:
                return out
    return out


def _split_list(val):
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        parts = [p.strip(" -•\t") for p in re.split(r"[;\n]+", val) if p.strip(" -•\t")]
        return parts
    return []


# ----------------------------------------------------------------------------- Character Card (v1 & v2)
def validate_char_v2(c):
    if c.get("format") != "char-v2":
        raise FormatError("không phải char-v2")
    cid = c.get("id") or ""
    if not re.fullmatch(r"[a-z0-9_]+", cid):
        raise FormatError(f"{cid or '?'}: id chỉ gồm a-z, 0-9, _")
    meta = c.get("meta") or {}
    if not (meta.get("name") or "").strip():
        raise FormatError(f"{cid}: thiếu meta.name")
    if meta.get("fictional") is not True:
        raise FormatError(f"{meta['name']}: meta.fictional phải là true (chỉ nạp nhân vật hư cấu).")
    core = c.get("core") or {}
    if not (core.get("one_liner") or "").strip():
        raise FormatError(f"{meta['name']}: thiếu core.one_liner")
    pers = core.get("personality")
    if not pers or (isinstance(pers, list) and not any(str(x).strip() for x in pers)):
        raise FormatError(f"{meta['name']}: thiếu core.personality")


def validate_char(c):
    """Xac thuc ca rplab-char-1 va char-v2."""
    fmt = c.get("format")
    if fmt == "char-v2":
        return validate_char_v2(c)
    if fmt != "rplab-char-1":
        raise FormatError("không phải rplab-char-1 hoặc char-v2")
    miss = [k for k in REQUIRED_V1 if k not in c]
    if miss:
        raise FormatError(f"{c.get('ten', '?')}: thiếu trường {', '.join(miss)}")
    if c["hu_cau"] is not True:
        raise FormatError(f"{c['ten']}: hu_cau phải là true. RP Lab chỉ nạp nhân vật hư cấu, không dựng nhân vật dựa trên người thật.")
    if not re.fullmatch(r"[a-z0-9_]+", c["id"]):
        raise FormatError(f"{c['ten']}: id chỉ gồm a-z, 0-9, _")


def fill_placeholders(text, user_name="User", char_name=""):
    """Thay the {{user}}, <USER>, {{char}}, <BOT> bang ten that."""
    s = str(text or "")
    if user_name:
        s = re.sub(r"\{\{user\}\}|<USER>", user_name, s, flags=re.I)
    if char_name:
        s = re.sub(r"\{\{char\}\}|<BOT>", char_name, s, flags=re.I)
    return s


def upgrade_char_v1_to_v2(c):
    """Chuyen rplab-char-1 (hoac char-v2 giu nguyen) sang char-v2 doc lap boi canh, giu nguyen ho so."""
    if c.get("format") == "char-v2":
        validate_char_v2(c)
        return copy.deepcopy(c)
    validate_char(c)
    noi = c.get("noi") or {}
    xh = noi.get("xung_ho") or {}
    them = c.get("them") or {}
    tone = (noi.get("giong") or "").strip()
    samples = list(noi.get("vi_du") or [])[:5]
    raw_sheet_parts = []
    if them.get("ho_so_day_du"):
        raw_sheet_parts.append(str(them["ho_so_day_du"]).strip())
    else:
        if them.get("mo_ta"):
            raw_sheet_parts.append(str(them["mo_ta"]).strip())
        if them.get("huong_dan_cu"):
            raw_sheet_parts.append(str(them["huong_dan_cu"]).strip())
    character_sheet = "\n\n".join(p for p in raw_sheet_parts if p)[:3000]

    inferred = _infer_pronouns_from_text(
        "\n".join([str(c.get("tinh_cach") or ""), tone, character_sheet, " ".join(samples)])
    )
    if xh.get("mac_dinh"):
        mac_dinh = _parse_pronoun_pair(xh["mac_dinh"])
    elif inferred:
        mac_dinh = inferred
    else:
        mac_dinh = {"self": "tui", "call": "ông/bà"}

    pers = _split_list(c.get("tinh_cach"))
    modules = []
    if (c.get("qua_khu") or "").strip():
        qk = c["qua_khu"].strip()
        modules.append({
            "id": "mod_qua_khu",
            "type": "backstory",
            "activation": "keyword",
            "when": "Khi nhắc tới quá khứ hoặc chuyện cũ của nhân vật.",
            "keywords": _auto_keywords(qk, "quá khứ", "ngày xưa", "năm nhất", "cấp ba"),
            "content": qk[:300],
        })
    for k, v in them.items():
        if k in ("mo_ta", "huong_dan_cu", "ho_so_day_du") or not str(v or "").strip():
            continue
        txt = str(v).strip()
        mtype = "habit" if k in ("so_thich", "thoi_quen", "do_vat") else "backstory"
        modules.append({
            "id": f"mod_{slug(k)}",
            "type": mtype,
            "activation": "keyword",
            "when": f"Khi nhắc tới {k.replace('_', ' ')}.",
            "keywords": _auto_keywords(k.replace("_", " "), txt),
            "content": txt[:300],
        })
    tics = list(noi.get("cau_cua_mieng") or [])
    texting_samples = []
    if samples:
        s0 = samples[0].strip().strip('"“”')
        texting_samples = [s0.lower()] if s0 else []
    core_obj = {
        "one_liner": (c.get("mot_dong") or "").strip()[:140],
        "personality": pers or [str(c.get("tinh_cach") or "").strip()],
        "values": (c.get("gia_tri") or c.get("muc_tieu") or "").strip(),
        "boundaries": list(c.get("gioi_han") or []),
    }
    if character_sheet:
        core_obj["character_sheet"] = character_sheet
    return {
        "format": "char-v2",
        "id": c["id"],
        "meta": {
            "name": c["ten"].strip(),
            "aliases": list(c.get("goi") or [c["ten"].split()[-1]]),
            "age": c.get("tuoi"),
            "gender": c.get("gioi_tinh") or "không rõ",
            "fictional": True,
        },
        "core": core_obj,
        "voice": {
            "dialect": _infer_dialect(tone),
            "tone": tone,
            "pronoun_defaults": {
                "close_peer": mac_dinh,
                "acquaintance": dict(mac_dinh),
                "elder_formal": dict(DEFAULT_PRONOUN_DEFAULTS["elder_formal"]),
                "angry": {"self": "tôi", "call": mac_dinh["call"]},
            },
            "modes": {
                "in_person": {
                    "style": "Văn nói trực tiếp, lồng cử chỉ vào văn xuôi.",
                    "tics": tics,
                    "samples": samples,
                },
                "texting": {
                    "style": "Tin nhắn ngắn tách dòng, giữ đúng chất giọng đời thường.",
                    "samples": texting_samples,
                },
            },
        },
        "appearance": {
            "summary": (c.get("ngoai_hinh") or "").strip(),
            "outfits": {"default": "Trang phục thường ngày"},
        },
        "modules": modules,
    }


def extract_v1_char_world_data(c):
    """Tach phan gan voi the gioi (goal, secrets, xung_ho, quan_he) tu card rplab-char-1."""
    if c.get("format") == "char-v2":
        return {"goal": "", "secrets": [], "xung_ho": {}, "quan_he": {}}
    cid = c["id"]
    noi = c.get("noi") or {}
    xh = noi.get("xung_ho") or {}
    qh = c.get("quan_he") or {}
    secrets = []
    for idx, b in enumerate(c.get("bi_mat") or []):
        txt = (b.get("noi_dung") or "").strip()
        if not txt:
            continue
        lo = (b.get("lo_khi") or "").strip()
        secrets.append({
            "id": f"sec_{cid}_{idx + 1:02d}",
            "text": txt,
            "known_by": [cid],
            "reveal_when": lo,
            "keywords": _auto_keywords(txt, lo),
        })
    return {
        "goal": (c.get("muc_tieu") or "").strip(),
        "secrets": secrets,
        "xung_ho": dict(xh),
        "quan_he": dict(qh),
    }


def char_to_internal(c):
    """Chuan hoa 1 nhan vat (v1 hoac v2) -> dict noi bo thong nhat."""
    v2 = upgrade_char_v1_to_v2(c)
    meta = v2["meta"]
    core = v2["core"]
    fields = {}
    if v2.get("appearance", {}).get("summary"):
        fields["ngoai_hinh"] = v2["appearance"]["summary"]
    for mod in v2.get("modules") or []:
        fields[mod["id"]] = mod["content"]
    return {
        "id": v2["id"],
        "name": meta["name"],
        "short": core["one_liner"],
        "aliases": meta.get("aliases") or [meta["name"].split()[-1]],
        "age": meta.get("age"),
        "v2": v2,
        "src": c if c.get("format") == "rplab-char-1" else None,
        "fields": fields,
    }


def field_label(key):
    if key.startswith("bi_mat__"):
        return "bí mật"
    if key.startswith("them__"):
        return key[6:].replace("_", " ")
    if key.startswith("mod_"):
        return key[4:].replace("_", " ")
    return SELECT_LABELS.get(key, key.replace("_", " "))



def profile(char, selected, present_ids, user_name, names=None):
    """Ho so rut gon cho truong hop goi truc tiep tu ma cu."""
    v2 = char.get("v2") or upgrade_char_v1_to_v2(char["src"] if char.get("src") else char)
    meta, core, voice = v2["meta"], v2["core"], v2["voice"]
    pers = ", ".join(core["personality"]) if isinstance(core["personality"], list) else str(core["personality"])
    lines = [f"- Tóm tắt: {core['one_liner']}", f"- Tính cách: {pers}"]
    if meta.get("age") is not None:
        lines.append(f"- Tuổi: {meta['age']}")
    if core.get("values"):
        lines.append(f"- Giá trị / mục tiêu: {core['values']}")
    if voice.get("tone"):
        lines.append(f"- Giọng nói: {voice['tone']}")
    ip = (voice.get("modes") or {}).get("in_person") or {}
    if ip.get("tics"):
        lines.append("- Câu cửa miệng: " + " / ".join(ip["tics"]))
    if ip.get("samples"):
        lines.append("- Câu mẫu: " + " ".join(ip["samples"][:2]))
    for k in selected:
        if k in (char.get("fields") or {}):
            lines.append(f"- {field_label(k).capitalize()}: {char['fields'][k]}")
    if core.get("boundaries"):
        lines.append("- Giới hạn (bắt buộc): " + "; ".join(core["boundaries"]))
    return "\n".join(lines)


def ccv3_to_char(card, existing_ids=(), user_name=""):
    d = card.get("data") or card
    name = (d.get("name") or "Nhân vật").strip()
    cid, i = slug(name), 2
    base = cid
    while cid in existing_ids:
        cid, i = f"{base}_{i}", i + 1
    desc = fill_placeholders((d.get("description") or "").strip(), user_name=user_name, char_name=name)
    pers = fill_placeholders((d.get("personality") or "").strip(), user_name=user_name, char_name=name)
    sys_p = fill_placeholders((d.get("system_prompt") or "").strip(), user_name=user_name, char_name=name)
    mes_ex = fill_placeholders((d.get("mes_example") or "").strip(), user_name=user_name, char_name=name)

    first = re.split(r"(?<=[.!?])\s|\n", desc or pers or name)[0][:140]
    m = re.search(r"(\d{1,2})\s*tuổi", desc + " " + pers)
    them = {}
    tinh_cach = pers or desc[:500]
    sheet_parts = []
    if desc:
        them["mo_ta"] = desc[:3000]
        sheet_parts.append(desc)
    if sys_p:
        them["huong_dan_cu"] = sys_p[:1500]
        sheet_parts.append(sys_p)
    if sheet_parts:
        them["ho_so_day_du"] = "\n\n".join(sheet_parts)[:3000]

    vi_du, block = [], None
    for line in mes_ex.splitlines() + ["<START>"]:
        t = line.strip()
        if t.startswith(f"{name}:") or t.startswith("{{char}}:"):
            prefix = f"{name}:" if t.startswith(f"{name}:") else "{{char}}:"
            block = [t[len(prefix):].strip()]
        elif t.startswith("{{user}}:") or (user_name and t.startswith(f"{user_name}:")) or t.startswith("<START>"):
            if block:
                txt = " ".join(block)
                quote = re.search(r"[\"“]([^\"”]{6,})[\"”]", txt)
                vi_du.append(f"\"{quote.group(1).strip()[:240]}\"" if quote else txt[:260])
            block = None
        elif block is not None and t:
            block.append(t)

    for j, e in enumerate((d.get("character_book") or {}).get("entries", [])):
        if e.get("enabled", True) and e.get("content"):
            key = slug(e.get("comment") or "_".join(e.get("keys", [])[:2]) or f"lore_{j}")[:40]
            them[key] = fill_placeholders(e["content"], user_name=user_name, char_name=name)[:1200]

    inferred = _infer_pronouns_from_text("\n".join([desc, pers, sys_p, mes_ex, " ".join(vi_du)]))
    xh = {"mac_dinh": f"{inferred['self']} - {inferred['call']}"} if inferred else {}
    char = {
        "format": "rplab-char-1", "id": cid, "ten": name, "goi": [name.split()[-1]],
        "tuoi": int(m.group(1)) if m else None, "hu_cau": True, "mot_dong": first,
        "tinh_cach": tinh_cach,
        "noi": {"xung_ho": xh, "giong": sys_p[:240] if sys_p else "", "cau_cua_mieng": [], "vi_du": vi_du[:5]},
        "quan_he": {}, "bi_mat": [], "them": them,
    }
    mo_dau = None
    if d.get("scenario") or d.get("first_mes"):
        mo_dau = {
            "boi_canh": fill_placeholders(d.get("scenario") or "", user_name=user_name, char_name=name),
            "loi_dan": fill_placeholders(d.get("first_mes") or "", user_name=user_name, char_name=name),
        }
    return char, mo_dau

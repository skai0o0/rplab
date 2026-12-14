"""Lorebook rieng cua RP Lab V4: dinh dang ``rplab-lore-1`` (xem docs/LORE_SCHEMA.md).

Khac World Info cua SillyTavern o 3 diem chinh:
  - Moi muc gan voi thuc the (``about``: char:<id>, loc:<id>) va dieu kien canh (``require``: kenh, nhip canh),
    nen engine khong phai doan bang regex muc nay cua ai, dung luc nao.
  - Ai biet (``known_by``) la truong bat buoc, mac dinh ["all"]: muc bi mat chi den Writer khi nguoi dang noi biet.
  - Khong co de quy. Chi quet LOI THOAI gan day, khong bao gio quet noi dung lore. Muon keo muc khac theo
    thi khai bao ``links`` (dung 1 buoc, muc duoc keo khong keo tiep). Them ngan sach token va so muc toi da,
    nen mot luot khong the phinh input vi lore.
"""
from __future__ import annotations

import hashlib
import re

FORMAT = "rplab-lore-1"
KINDS = ("fact", "place", "character", "rule", "style", "situational")
ACTIVATIONS = ("always", "mention", "scene")
CHANNELS = ("in_person", "texting")
VIBES = ("relaxed", "lively", "awkward", "sensual", "dramatic", "conflict", "intimate", "shock")
ENTITY_PREFIXES = ("char", "loc")

DEFAULT_SCAN_DEPTH = 2     # so tin gan nhat duoc quet tu khoa
DEFAULT_BUDGET = 1500      # token / luot cho toan bo lore
DEFAULT_MAX_ENTRIES = 8
MAX_STICKY = 10
MAX_CONTENT_CHARS = 4000
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{0,63}$")


def est_tokens(text: str) -> int:
    """Uoc luong token cho tieng Viet (~3 ky tu / token)."""
    return int(len(text or "") / 3) + 1


def slug(text: str) -> str:
    import unicodedata
    s = str(text or "").lower().replace("đ", "d")
    s = unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "_", s).strip("_")
    return s[:48] or "muc"


def _str_list(val, path, errors):
    if val is None:
        return []
    if isinstance(val, str):
        val = [val]
    if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
        errors.append(f"{path}: phải là danh sách chuỗi")
        return []
    return [x.strip() for x in val if x.strip()]


def _check_key(key, path, errors):
    if len(key) > 2 and key.startswith("/") and key.rfind("/") > 0:
        try:
            re.compile(key[1:key.rfind("/")])
        except re.error as exc:
            errors.append(f"{path}: regex lỗi ({exc})")


def parse_book(obj) -> tuple[dict | None, list[str], list[str]]:
    """Kiem tra va chuan hoa mot file rplab-lore-1. Tra ve (book, errors, warnings); co loi thi book = None."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(obj, dict):
        return None, ["File phải là một object JSON."], []
    if obj.get("format") != FORMAT:
        hint = ""
        if isinstance(obj.get("entries"), dict) or obj.get("character_book") or obj.get("spec"):
            hint = " File này giống World Info của SillyTavern, V4 không nhận định dạng đó."
        return None, [f"Thiếu \"format\": \"{FORMAT}\".{hint}"], []
    name = str(obj.get("name") or "").strip()
    if not name:
        errors.append("name: bắt buộc")
    raw = obj.get("entries")
    if not isinstance(raw, list) or not raw:
        errors.append("entries: phải là danh sách có ít nhất 1 mục")
        raw = []

    entries, seen = [], set()
    for i, e in enumerate(raw):
        p = f"entries[{i}]"
        if not isinstance(e, dict):
            errors.append(f"{p}: phải là object")
            continue
        title = str(e.get("title") or "").strip()
        content = str(e.get("content") or "").strip()
        eid = str(e.get("id") or "").strip()
        if not eid:
            eid = slug(title or f"muc_{i + 1}")
            n = 2
            while eid in seen:
                eid, n = f"{slug(title or 'muc')}_{n}", n + 1
        elif not _ID_RE.match(eid):
            errors.append(f"{p}.id: chỉ dùng a-z, 0-9, _ và - (tối đa 64 ký tự)")
        if eid in seen:
            errors.append(f"{p}.id: trùng \"{eid}\"")
        seen.add(eid)
        p = f"entries[{i}] ({eid})"
        if not title:
            errors.append(f"{p}.title: bắt buộc")
        if not content:
            errors.append(f"{p}.content: bắt buộc")
        elif len(content) > MAX_CONTENT_CHARS:
            warnings.append(f"{p}: nội dung dài {len(content)} ký tự, nên chia nhỏ để tiết kiệm token")
        kind = e.get("kind") or "fact"
        if kind not in KINDS:
            errors.append(f"{p}.kind: phải là một trong {', '.join(KINDS)}")

        act = e.get("activate") if isinstance(e.get("activate"), dict) else {}
        if e.get("activate") is not None and not isinstance(e.get("activate"), dict):
            errors.append(f"{p}.activate: phải là object")
        on = act.get("on") or "mention"
        if on not in ACTIVATIONS:
            errors.append(f"{p}.activate.on: phải là một trong {', '.join(ACTIVATIONS)}")
        keys = _str_list(act.get("keys"), f"{p}.activate.keys", errors)
        for k in keys:
            _check_key(k, f"{p}.activate.keys", errors)
        if on == "mention" and not keys:
            errors.append(f"{p}.activate.keys: kiểu \"mention\" cần ít nhất 1 từ khóa")
        req = act.get("require") if isinstance(act.get("require"), dict) else {}
        channel = req.get("channel") or ""
        if channel and channel not in CHANNELS:
            errors.append(f"{p}.activate.require.channel: phải là {' hoặc '.join(CHANNELS)}")
        vibe = _str_list(req.get("vibe"), f"{p}.activate.require.vibe", errors)
        bad_vibe = [v for v in vibe if v not in VIBES]
        if bad_vibe:
            errors.append(f"{p}.activate.require.vibe: không hiểu {', '.join(bad_vibe)} (dùng {', '.join(VIBES)})")

        chars, locs = [], []
        for ref in _str_list(e.get("about"), f"{p}.about", errors):
            pre, _, ident = ref.partition(":")
            if pre not in ENTITY_PREFIXES or not ident:
                errors.append(f"{p}.about: \"{ref}\" phải có dạng char:<id> hoặc loc:<id>")
            elif pre == "char":
                chars.append(ident)
            else:
                locs.append(ident)
        known_by = _str_list(e.get("known_by"), f"{p}.known_by", errors) if "known_by" in e else ["all"]
        if not known_by:
            errors.append(f"{p}.known_by: không được rỗng (dùng [\"all\"] nếu ai cũng biết)")
        try:
            priority = max(0, min(100, int(e.get("priority", 50))))
            sticky = max(0, min(MAX_STICKY, int(e.get("sticky", 0))))
        except (TypeError, ValueError):
            errors.append(f"{p}: priority và sticky phải là số nguyên")
            priority, sticky = 50, 0
        if on == "always" and (chars or locs or channel or vibe):
            warnings.append(f"{p}: kiểu \"always\" vẫn chỉ bật khi thỏa about/require")
        entries.append({
            "id": eid, "title": title, "kind": kind, "content": content,
            "on": on, "keys": keys, "channel": channel, "vibe": vibe,
            "chars": chars, "locs": locs, "known_by": known_by,
            "priority": priority, "sticky": sticky,
            "links": _str_list(e.get("links"), f"{p}.links", errors),
            "enabled": e.get("enabled", True) is not False,
        })

    ids = {e["id"] for e in entries}
    for e in entries:
        missing = [lid for lid in e["links"] if lid not in ids or lid == e["id"]]
        if missing:
            warnings.append(f"entries ({e['id']}).links: bỏ qua {', '.join(missing)} (không có trong lorebook)")
            e["links"] = [lid for lid in e["links"] if lid not in missing]
    if errors:
        return None, errors, warnings
    book_id = "lb_" + hashlib.sha1(name.lower().encode("utf-8")).hexdigest()[:10]
    return {
        "format": FORMAT, "id": book_id, "name": name,
        "description": str(obj.get("description") or "").strip(),
        "enabled": True, "entries": entries,
    }, [], warnings


def export_book(book: dict) -> dict:
    """Chuyen ve dang file rplab-lore-1 (nguoc lai parse_book)."""
    out = []
    for e in book.get("entries") or []:
        act = {"on": e["on"]}
        if e.get("keys"):
            act["keys"] = e["keys"]
        req = {k: v for k, v in (("channel", e.get("channel")), ("vibe", e.get("vibe"))) if v}
        if req:
            act["require"] = req
        item = {"id": e["id"], "title": e["title"], "kind": e["kind"], "content": e["content"], "activate": act}
        about = [f"char:{c}" for c in e.get("chars") or []] + [f"loc:{l}" for l in e.get("locs") or []]
        if about:
            item["about"] = about
        item["known_by"] = e.get("known_by") or ["all"]
        for k, default in (("priority", 50), ("sticky", 0)):
            if e.get(k, default) != default:
                item[k] = e[k]
        if e.get("links"):
            item["links"] = e["links"]
        if not e.get("enabled", True):
            item["enabled"] = False
        out.append(item)
    return {"format": FORMAT, "name": book.get("name", ""), "description": book.get("description", ""), "entries": out}


def _match(key: str, text: str) -> bool:
    if len(key) > 2 and key.startswith("/") and key.rfind("/") > 0:
        body, flags = key[1:key.rfind("/")], key[key.rfind("/") + 1:]
        try:
            return re.search(body, text, re.I if "i" in flags else 0) is not None
        except re.error:
            return False
    return re.search(r"(?<!\w)" + re.escape(key.lower()) + r"(?!\w)", text.lower()) is not None


def _visible(entry: dict, viewers) -> bool:
    known = entry.get("known_by") or ["all"]
    return "all" in known or bool(viewers and set(viewers).issubset(set(known)))


def is_core(entry: dict) -> bool:
    """Muc luon bat, khong dieu kien, ai cung biet: dat trong Zone 1 (tinh) de giu prefix cache."""
    return (entry["on"] == "always" and "all" in entry["known_by"]
            and not (entry["chars"] or entry["locs"] or entry["channel"] or entry["vibe"]))


def activate(books, history, *, viewers=(), present=(), locations=(), channel="in_person", vibe="lively",
             scan_depth=DEFAULT_SCAN_DEPTH, budget=DEFAULT_BUDGET, max_entries=DEFAULT_MAX_ENTRIES):
    """Chon cac muc lore cho luot nay.

    history: tin RP (dict co content), cu -> moi. present: id nhan vat dang co mat. locations: dia diem hien tai
    va cac cap cha. Tra ve (picked, log, tokens); picked giu thu tu on dinh (sach -> muc) de prompt it doi.
    """
    present, locations = set(present or ()), set(locations or ())
    msgs = [m for m in (history or []) if m.get("in_context", True) and m.get("speaker") != "command"]
    texts = [str(m.get("content") or "") for m in msgs]
    order, by_id, cands = {}, {}, []
    for bi, book in enumerate(books or []):
        if book.get("format") != FORMAT or not book.get("enabled", True):
            continue
        for ei, e in enumerate(book.get("entries") or []):
            if not e.get("enabled", True):
                continue
            key = (book.get("id"), e["id"])
            order[key] = (bi, ei)
            by_id[key] = (book, e)
            cands.append(key)

    def gate(e):
        if not _visible(e, viewers):
            return "không thuộc hiểu biết của người đang nói"
        if e["chars"] and not set(e["chars"]).issubset(present):
            return "nhân vật liên quan không có mặt"
        if e["locs"] and not (set(e["locs"]) & locations):
            return "không ở đúng địa điểm"
        if e["channel"] and e["channel"] != channel:
            return "sai kênh"
        if e["vibe"] and vibe not in e["vibe"]:
            return "sai nhịp cảnh"
        return None

    hits = {}  # key -> (tier, ly do)
    for key in cands:
        book, e = by_id[key]
        if gate(e):
            continue
        if e["on"] == "always":
            hits[key] = (0, "luôn bật")
        elif e["on"] == "scene":
            hits[key] = (3, "đúng điều kiện cảnh")
        else:
            window = texts[-(scan_depth + e["sticky"]):] if scan_depth > 0 else []
            for age, text in enumerate(reversed(window)):
                k = next((k for k in e["keys"] if _match(k, text)), None)
                if k:
                    tier = 1 if age < scan_depth else 2
                    hits[key] = (tier, f"từ khóa “{k}”" + ("" if tier == 1 else " (còn giữ do sticky)"))
                    break
    # links: dung 1 buoc, khong quet noi dung lore, muc duoc keo khong keo tiep
    for key in [k for k in hits]:
        book, e = by_id[key]
        for lid in e["links"]:
            lk = (book.get("id"), lid)
            if lk in by_id and lk not in hits and not gate(by_id[lk][1]):
                hits[lk] = (4, f"đi kèm “{e['title']}”")

    ranked = sorted(hits, key=lambda k: (hits[k][0], -by_id[k][1]["priority"], order[k]))
    picked, log, used = [], [], 0
    for key in ranked:
        book, e = by_id[key]
        cost = est_tokens(e["content"])
        row = {"entry": e["title"], "book": book.get("name", ""), "tokens": cost}
        if len(picked) >= max_entries:
            log.append({**row, "status": f"bỏ qua (quá {max_entries} mục)"})
            continue
        if budget and used + cost > budget:
            log.append({**row, "status": f"bỏ qua (vượt ngân sách {budget} token)"})
            continue
        used += cost
        picked.append(key)
        log.append({**row, "status": hits[key][1], "position": "core" if is_core(e) else "scene"})
    picked.sort(key=lambda k: order[k])
    return [{**by_id[k][1], "book": by_id[k][0].get("name", "")} for k in picked], log, used


def location_chain(locations: dict, loc_id) -> list[str]:
    """Dia diem hien tai va cac cap cha (theo truong parent)."""
    out, cur = [], loc_id
    while cur and cur not in out:
        out.append(cur)
        cur = ((locations or {}).get(cur) or {}).get("parent") if isinstance((locations or {}).get(cur), dict) else None
    return out

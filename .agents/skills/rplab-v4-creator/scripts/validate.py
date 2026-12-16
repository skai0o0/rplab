"""Kiem tra file char-v2, world-v2 va rplab-lore-1 bang chinh bo nap cua RP Lab.

Chay tu bat ky dau trong repo:
    python .agents/skills/rplab-v4-creator/scripts/validate.py <file.json> [file2.json ...]
    python .agents/skills/rplab-v4-creator/scripts/validate.py lorebook.json --world world.json

--world: doi chieu id trong lorebook (about char:/loc:, known_by) voi mot world-v2.
Thoat voi ma 1 neu co LOI. CANH BAO khong chan, nhung nen sua.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from rplab.domains.pools import BARRIER_POOL  # noqa: E402
from rplab.epistemic import lorebook  # noqa: E402
from rplab.schemas.cards import FormatError, validate_char_v2  # noqa: E402
from rplab.schemas.world import bootstrap_session, load_world  # noqa: E402

ID = re.compile(r"^[a-z0-9_]+$")
CHANNELS = ("in_person", "dm_text", "group_text")
ELLIPSIS = re.compile(r"\.\.\.|…")
SOUND_WORDS = re.compile(r"phát âm|tròn chữ|ngữ điệu|giọng mũi", re.I)
# Words that give away another region's speech; a dialect label with these samples sends mixed signals.
FOREIGN_WORDS = {
    "Nam Bộ": re.compile(r"(?<!\w)(tớ|cậu|nhé|đấy|thế à|chứ lị)(?!\w)", re.I),
    "Bắc Bộ": re.compile(r"(?<!\w)(hông|nè|nha|dữ vậy|tui)(?!\w)", re.I),
}


class Report:
    def __init__(self, name):
        self.name, self.errors, self.warnings = name, [], []

    def err(self, msg):
        if not any(msg in e or e in msg for e in self.errors):
            self.errors.append(msg)

    def warn(self, msg):
        self.warnings.append(msg)


def check_char(c: dict, r: Report, where="") -> None:
    p = where or c.get("id", "?")
    try:
        validate_char_v2(c)
    except FormatError as exc:
        r.err(f"{p}: {exc}")
        return
    meta, core = c.get("meta") or {}, c.get("core") or {}
    if not isinstance(meta.get("age"), int):
        r.warn(f"{p}: meta.age nên là số nguyên")
    elif meta["age"] < 18:
        r.warn(f"{p}: dưới 18 tuổi, engine sẽ chặn mọi nội dung lãng mạn/tình dục khi nhân vật có mặt")
    if len(core.get("one_liner") or "") > 140:
        r.warn(f"{p}: core.one_liner dài {len(core['one_liner'])} ký tự (nên ≤ 140, nằm ở Zone 1 mọi lượt)")
    if not meta.get("aliases"):
        r.warn(f"{p}: chưa có meta.aliases (tên gọi tắt giúp engine nhận ra ai đang được nhắc)")
    modes = ((c.get("voice") or {}).get("modes") or {})
    for mode in ("in_person", "texting"):
        n = len((modes.get(mode) or {}).get("samples") or [])
        if n < 3:
            r.warn(f"{p}: voice.modes.{mode}.samples có {n} câu (nên 3)")
    check_voice(c.get("voice") or {}, r, p)
    mods = c.get("modules") or []
    if len(mods) > 3:
        r.warn(f"{p}: {len(mods)} module (thường 0–3 là đủ; chỉ giữ những điều cụ thể cần bật đúng lúc)")
    mids = [m.get("id") for m in mods]
    for m in mods:
        mid = m.get("id") or "?"
        if not ID.match(str(mid)):
            r.err(f"{p}.modules[{mid}]: id chỉ gồm a-z, 0-9, _")
        if mids.count(mid) > 1:
            r.err(f"{p}.modules: trùng id {mid}")
        if len(m.get("content") or "") > 300:
            r.warn(f"{p}.modules[{mid}]: content dài {len(m['content'])} ký tự (nên ≤ 300, tách thành nhiều module)")
        if m.get("activation") == "keyword" and not m.get("keywords"):
            r.err(f"{p}.modules[{mid}]: activation keyword nhưng không có keywords")
    crit = sum(1 for m in mods if m.get("activation") == "director_critical")
    if crit > 2:
        r.warn(f"{p}: {crit} module director_critical (tối đa 2, mỗi cái thêm câu hỏi cho Decision)")


def check_voice(voice: dict, r: Report, p: str) -> None:
    """The writer copies voice fields literally: flag what it would copy badly."""
    ip = ((voice.get("modes") or {}).get("in_person") or {})
    for t in ip.get("tics") or []:
        t = str(t).strip().strip('"')
        if ELLIPSIS.search(t[:1] + t[-3:]):
            r.warn(f"{p}: tic {t!r} có dấu ba chấm ở đầu/cuối; Writer sẽ chèn \"...\" khắp lời thoại. Viết thành câu trọn vẹn.")
    samples = [str(x) for x in ip.get("samples") or []]
    if sum(len(ELLIPSIS.findall(x)) for x in samples) > 1:
        r.warn(f"{p}: câu mẫu in_person có nhiều dấu ba chấm; cả bộ chỉ nên có tối đa một chỗ ngập ngừng.")
    if any(x.lstrip('"“ ').startswith(("…", "...")) for x in samples):
        r.warn(f"{p}: câu mẫu mở đầu bằng dấu ba chấm; giao diện hiểu dòng mở đầu bằng \"… \" là ý nghĩ thầm.")
    for field, text in (("tone", voice.get("tone")), ("modes.in_person.style", ip.get("style"))):
        if text and SOUND_WORDS.search(str(text)):
            r.warn(f"{p}: voice.{field} mô tả phát âm/ngữ điệu, chữ viết không thể hiện được. Đưa từ ngữ thật vào samples.")
    clash = FOREIGN_WORDS.get(str(voice.get("dialect") or ""))
    if clash:
        hits = sorted({m.group(1).lower() for x in samples + [str(t) for t in ip.get("tics") or []] for m in clash.finditer(x)})
        if hits:
            r.warn(f"{p}: dialect {voice['dialect']} nhưng câu mẫu dùng {', '.join(hits)}. Sửa câu mẫu, hoặc ghi lý do nói khác vùng vào voice.tone.")


def check_world(w: dict, r: Report) -> dict | None:
    for cid, c in (w.get("characters") or {}).items():
        if isinstance(c, dict):
            check_char(c, r, f"characters.{cid}")
            if c.get("id") and c["id"] != cid:
                r.err(f"characters.{cid}: id bên trong là {c['id']}, phải trùng khóa")
    try:
        pack, warnings = load_world(w)
    except FormatError as exc:
        r.err(str(exc))
        pack, warnings = None, []
    for x in warnings:
        r.warn(x)
    if not ID.match(str(w.get("id") or "")):
        r.err("id của world chỉ gồm a-z, 0-9, _")
    if len((w.get("rules") or {}).get("writing_style") or "") > 500:
        r.warn("rules.writing_style dài hơn 500 ký tự")

    locs = w.get("locations") or {}
    if len(locs) > 20:
        r.warn(f"locations có {len(locs)} nơi; 5–15 nơi cảnh thật sự diễn ra là đủ, engine tự tạo nơi mới khi cần")
    if len(w.get("lore") or []) > 8:
        r.warn(f"lore có {len(w['lore'])} mục; thường 2–6 mục là đủ")
    roots = [k for k, v in locs.items() if not (v or {}).get("parent")]
    if len(roots) != 1:
        r.err(f"locations phải có đúng 1 node gốc (parent null), đang có {len(roots)}: {', '.join(roots)}")
    lore_ids = {e.get("id") for e in (w.get("lore") or [])}
    for lid, node in locs.items():
        node = node if isinstance(node, dict) else {}
        if not ID.match(lid):
            r.err(f"locations.{lid}: id chỉ gồm a-z, 0-9, _")
        par = node.get("parent")
        if par and par not in locs:
            r.err(f"locations.{lid}.parent: {par} không tồn tại")
        seen, cur = set(), lid
        while cur and cur in locs and cur not in seen:
            seen.add(cur)
            cur = (locs[cur] or {}).get("parent")
        if cur in seen:
            r.err(f"locations.{lid}: parent tạo thành vòng lặp")
        tags = node.get("tags") or []
        if "public" in tags and "private_possible" in tags:
            r.warn(f"locations.{lid}: vừa public vừa private_possible (public thắng, xưng hô riêng tư không bao giờ bật)")
        for x in node.get("lore_ids") or []:
            if x not in lore_ids:
                r.err(f"locations.{lid}.lore_ids: {x} không có trong lore")
        for kind in ("adjacent", "routes"):
            for e in node.get(kind) or []:
                to = e.get("to") if isinstance(e, dict) else e
                if to not in locs:
                    r.err(f"locations.{lid}.{kind}: {to} không tồn tại")
                if kind == "adjacent" and isinstance(e, dict) and e.get("barrier") and e["barrier"] not in BARRIER_POOL:
                    r.err(f"locations.{lid}.adjacent: barrier {e['barrier']} không hợp lệ ({', '.join(BARRIER_POOL)})")

    ids = [e.get("id") for e in (w.get("lore") or [])]
    for e in w.get("lore") or []:
        eid = e.get("id") or "?"
        if ids.count(eid) > 1:
            r.err(f"lore: trùng id {eid}")
        act = e.get("activation") or ("keyword" if e.get("keys") else "director")
        if act == "keyword" and not e.get("keys"):
            r.err(f"lore[{eid}]: activation keyword nhưng không có keys")
        if act == "director" and not (e.get("when") or "").strip():
            r.warn(f"lore[{eid}]: activation director nên có when (câu hỏi Decision dùng để bật)")

    people = set(w.get("characters") or {}) | {c.get("char_id") for c in w.get("cast") or []}
    for c in w.get("cast") or []:
        cid = c.get("char_id")
        sl = c.get("start_location")
        if not sl:
            r.warn(f"cast.{cid}: chưa có start_location")
        elif sl not in locs:
            r.err(f"cast.{cid}.start_location: {sl} không tồn tại")
        if len((c.get("goal") or "").split()) > 25:
            r.warn(f"cast.{cid}.goal: nên là 1 câu ngắn (việc nền dễ gác lại)")
        sched = c.get("schedule_hint")
        if sched is not None and not isinstance(sched, dict):
            r.err(f"cast.{cid}.schedule_hint: phải là {{buổi: id địa điểm}}")
        for slot, loc in (sched.items() if isinstance(sched, dict) else ()):
            if slot not in ("morning", "afternoon", "evening", "night"):
                r.err(f"cast.{cid}.schedule_hint.{slot}: buổi chỉ là morning, afternoon, evening, night")
            elif loc not in locs:
                r.err(f"cast.{cid}.schedule_hint.{slot}: {loc} không tồn tại")
        for s in c.get("secrets") or []:
            if not s.get("known_by"):
                r.err(f"cast.{cid}.secrets[{s.get('id')}]: thiếu known_by")
            if not s.get("reveal_when"):
                r.warn(f"cast.{cid}.secrets[{s.get('id')}]: thiếu reveal_when")
    allowed = people | {"user", "all"}
    for a, row in ((w.get("relationships") or {}).get("edges") or {}).items():
        if a not in allowed:
            r.err(f"relationships.edges.{a}: không phải nhân vật hay user")
        for b, edge in (row or {}).items():
            if b not in allowed:
                r.err(f"relationships.edges.{a}.{b}: không phải nhân vật hay user")
            if len(str((edge or {}).get("tag") or "")) > 140:
                r.warn(f"relationships.edges.{a}.{b}.tag dài {len(edge['tag'])} ký tự; tag hiện ở mọi lượt hai người có mặt, giữ một câu ngắn")
            if not ((edge or {}).get("default") or {}).get("ref_3rd"):
                r.warn(f"relationships.edges.{a}.{b}: thiếu default.ref_3rd")
    for f in w.get("initial_facts") or []:
        if len((f.get("text") or "").split()) >= 25:
            r.warn(f"initial_facts[{f.get('id')}]: text nên dưới 25 từ")
        for k in f.get("known_by") or []:
            if k not in allowed:
                r.err(f"initial_facts[{f.get('id')}].known_by: {k} không tồn tại")
    op = w.get("opening") or {}
    if op.get("user_start_location") and op["user_start_location"] not in locs:
        r.err(f"opening.user_start_location: {op['user_start_location']} không tồn tại")
    if op.get("channel_type") and op["channel_type"] not in CHANNELS:
        r.err(f"opening.channel_type phải là {', '.join(CHANNELS)}")
    if pack is None:
        return w
    try:
        bootstrap_session(pack)
    except Exception as exc:  # noqa: BLE001
        r.err(f"Không tạo được phiên từ world này: {exc}")
    return w


def check_lore(obj: dict, r: Report, world: dict | None) -> None:
    book, errors, warnings = lorebook.parse_book(obj)
    for e in errors:
        r.err(e)
    for x in warnings:
        r.warn(x)
    if not book or not world:
        return
    chars, locs = set(world.get("characters") or {}), set(world.get("locations") or {})
    for e in book["entries"]:
        for c in e["chars"]:
            if c not in chars:
                r.warn(f"{e['id']}: char:{c} không có trong world {world.get('id')}")
        for loc in e["locs"]:
            if loc not in locs:
                r.warn(f"{e['id']}: loc:{loc} không có trong world {world.get('id')}")
        for k in e["known_by"]:
            if k not in chars | {"all", "user"}:
                r.warn(f"{e['id']}: known_by {k} không có trong world {world.get('id')}")
    total = sum(lorebook.est_tokens(e["content"]) for e in book["entries"] if e["on"] == "always")
    if total > lorebook.DEFAULT_BUDGET // 2:
        r.warn(f"Các mục always tốn ~{total} token mỗi lượt, hơn nửa ngân sách {lorebook.DEFAULT_BUDGET}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--world", help="world-v2 để đối chiếu id cho lorebook")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    world = json.loads(Path(args.world).read_text(encoding="utf-8-sig")) if args.world else None
    bad = 0
    for f in args.files:
        r = Report(f)
        try:
            obj = json.loads(Path(f).read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            r.err(f"Không đọc được JSON: {exc}")
            obj = {}
        fmt = obj.get("format") if isinstance(obj, dict) else None
        if fmt == "char-v2":
            check_char(obj, r)
        elif fmt == "world-v2":
            check_world(obj, r)
        elif fmt == lorebook.FORMAT:
            check_lore(obj, r, world)
        elif not r.errors:
            r.err(f"format không hỗ trợ: {fmt!r} (cần char-v2, world-v2 hoặc {lorebook.FORMAT})")
        status = "LỖI" if r.errors else "OK"
        print(f"[{status}] {f} ({fmt})")
        for e in r.errors:
            print(f"  LỖI: {e}")
        for x in r.warnings:
            print(f"  cảnh báo: {x}")
        bad += bool(r.errors)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

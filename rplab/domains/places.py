"""What people call a place, and which place a phrase means.

The map is a network: ``parent`` says what a place belongs to, ``adjacent`` is a door or a shared wall,
``routes`` is a way to walk or ride. On top of it a place can carry

- ``aliases``: other names for it ("quán cô Năm"),
- ``owners``: whose room or home it is (character ids, or ``user``),
- ``level``: its floor, 0 = ground floor ("tầng trệt").

Worlds rarely fill these in, so owners and floors are also read from the name and description
("Phòng của Ngọc Ánh & Minh Thư", "Hành lang lầu 1"). ``resolve_location_mention`` uses all of it to turn
"sang phòng Ánh", "xuống lầu", "phòng bên cạnh", "về trọ", "ra hẻm" into a place id.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any

from rplab.epistemic.embeddings import normalize_vi_en
from rplab.text import names
from rplab.text import vi_lexicon as lex

from . import spatial

ROOF_LEVEL = 99
STAIRS_MAX_MIN = 10  # "xuống lầu" stays inside the building


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", unicodedata.normalize("NFC", str(text or "")).replace("_", " ").casefold())


@lru_cache(maxsize=8192)
def _same_word(said: str, written: str) -> bool:
    """Accents count when both sides have them ("trường" is not "trưởng"); "hoà" and "hòa" are one word."""
    if said == written:
        return True
    plain_said, plain_written = normalize_vi_en(said), normalize_vi_en(written)
    if plain_said != plain_written:
        return False
    return said == plain_said or written == plain_written or sorted(unicodedata.normalize("NFD", said)) == sorted(unicodedata.normalize("NFD", written))


def labels(lid: str, node: dict) -> list[str]:
    """Everything the place answers to: its name, the parts of a combined name, its aliases and its id.

    "Phòng của Ánh & Thư" is not split: "Thư" alone is a person, and "phòng" alone is any room."""
    name = str(node.get("name") or "")
    parts = [p.strip() for p in lex.PLACE_NAME_SPLIT_RE.split(name)] if not lex.PLACE_OWNER_RE.search(name) else []
    out = [name, *parts, *(str(a) for a in node.get("aliases") or [] if isinstance(a, str)), lid.replace("_", " ")]
    return list(dict.fromkeys(p for p in out if p.strip()))


def owners(pack: dict, node: dict) -> list[str]:
    """Whose place this is: the authored ``owners``, or the people named after "của" in its name or description."""
    people = [*(pack.get("characters") or {}), "user"]
    authored = [o for o in node.get("owners") or [] if o in people]
    if authored:
        return authored
    name = str(node.get("name") or "")
    # A description only counts for a room or home: "Tòa nhà X … của Khoa Điện tử" belongs to a faculty.
    for text in (name, str(node.get("desc") or "") if lex.ROOM_NAME_RE.match(name) else ""):
        m = lex.PLACE_OWNER_RE.search(text)
        if m and (found := _people_in(pack, m.group(1))):
            return found
    return []


def _people_in(pack: dict, phrase: str) -> list[str]:
    found = names.find_names(pack, phrase, list(pack.get("characters") or {}))
    if any(re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", phrase, re.I) for a in names.person_aliases(pack, "user")):
        found.append("user")
    return found


def level(locations: dict[str, dict], lid: str | None) -> int | None:
    """The floor of a place: its own ``level``, its name, its description, or the floor of what it belongs to."""
    for cur in spatial.ancestors(locations, lid):
        node = locations.get(cur) or {}
        if isinstance(node.get("level"), int) and not isinstance(node["level"], bool):
            return node["level"]
        for text in (str(node.get("name") or ""), str(node.get("desc") or "")):
            if lex.ROOF_RE.search(text):
                return ROOF_LEVEL
            if lex.GROUND_FLOOR_RE.search(text):
                return 0
            m = lex.FLOOR_RE.search(text)
            if m:
                return int(m.group(1))
    return None


def _nearest(locations: dict[str, dict], here: str | None, lids: list[str]) -> str | None:
    reach = spatial.travel_times(locations, here)
    return min(lids, key=lambda lid: reach.get(lid, 10**6), default=None)


def stairs(locations: dict[str, dict], here: str | None, up: bool) -> str | None:
    """Where "lên lầu" / "xuống lầu" leads: the nearest place on the next floor up or down."""
    now = level(locations, here)
    if now is None:
        return None
    reach = spatial.travel_times(locations, here)
    floors: dict[int, list[str]] = {}
    for lid in locations:
        lv = level(locations, lid)
        if lv is not None and lid != here and (lv > now if up else lv < now) and reach.get(lid, 10**6) <= STAIRS_MAX_MIN:
            floors.setdefault(lv, []).append(lid)
    if not floors:
        return None
    return _nearest(locations, here, floors[min(floors) if up else max(floors)])


def next_door(locations: dict[str, dict], here: str | None) -> str | None:
    """"Phòng bên cạnh": a room that shares a wall or door with this one and hangs off the same corridor."""
    node = locations.get(here or "") or {}
    siblings = [lid for lid in locations if lid != here and node.get("parent") and locations[lid].get("parent") == node["parent"]]
    beside = [lid for lid in spatial.neighbours(locations, here) if lid in siblings]
    return next(iter(beside or siblings), None)


def way_out(locations: dict[str, dict], here: str | None) -> str | None:
    """Where someone stands right after leaving ``here``: the corridor, yard or lane its door opens on."""
    node = locations.get(here or "") or {}
    linked = spatial.neighbours(locations, here)
    parent = node.get("parent") if node.get("parent") in locations else None
    for lid in dict.fromkeys([*linked, *([parent] if parent else [])]):
        if lex.PASSAGE_RE.search(normalize_vi_en(locations[lid].get("name") or lid)):
            return lid
    return parent if parent in linked else None


def home_of(pack: dict, locations: dict[str, dict], who: str, here: str | None = None, phrase: str = "") -> str | None:
    """The room or home of ``who``; when they have several, the one that fits the phrase best, then the nearest."""
    mine = [lid for lid, node in locations.items() if who in owners(pack, node)]
    said = [w for w in _words(phrase) if w not in _GENERIC]
    fits = [lid for lid in mine if any(_same_word(w, t) for w in said for label in labels(lid, locations[lid]) for t in _words(label))]
    return _nearest(locations, here, fits or mine)


# Words that say "a place" without saying which one.
_GENERIC = frozenset(
    "phòng nhà khu tầng lầu tòa toà nhóm quán chỗ cho tiệm đường của ở tại trong ngoài trên dưới và với cùng một cái con "
    "mình tôi tao tui tớ em anh chị ấy đó kia này đây gần cạnh bên phía đầu cuối lại phong nha tang lau toa quan".split()
)


def _score(locations: dict[str, dict], words: list[str], here: str | None, reach: dict[str, int], *, whole: bool) -> str | None:
    content = [w for w in words if w not in _GENERIC and (len(w) >= 2 or w.isdigit())]
    if not content:
        return None
    best: tuple | None = None
    for lid, node in locations.items():
        written = {normalize_vi_en(w) for w in _words(node.get("name"))}
        for label in labels(lid, node):
            is_id = label == lid.replace("_", " ")
            if is_id and set(_words(label)) <= written:
                continue  # the id only repeats the name without its accents
            # Owners are people, not words of the place: "sang Vy" is not her room, "phòng Vy" is (see step 2).
            named = _words(lex.PLACE_OWNER_TAIL_RE.sub(" ", label))
            at = {w: i for w in words for i in [next((i for i, t in enumerate(named) if _same_word(w, t)), None)] if i is not None}
            hit = [w for w in content if w in at]
            if not hit or any(w.isdigit() and w not in at for w in words):
                continue
            if len(hit) < len(content) if whole else len([w for w in at if w not in ("khu", "tầng", "ở", "tại", "và", "của")]) < 2:
                continue
            score = (lid != here, len(hit), not is_id, -at[hit[0]], -reach.get(lid, 10**6), len(hit) / len(named))
            if best is None or score > best[0]:
                best = (score, lid)
    return best[1] if best else None


def _by_words(locations: dict[str, dict], phrase: str, here: str | None) -> str | None:
    """The place whose names hold the words of the phrase ("ra biển", "quán karaoke", "chợ mua ít trái cây").

    The phrase often runs on past the place, so its longest opening whose every word belongs to one place decides;
    failing that, a place that shares two words with it ("phòng học tầng 3" for "Phòng Học Nhóm 302"). Between
    several, the place where the words come first in the name, then the nearest."""
    words = list(dict.fromkeys(_words(phrase)))
    reach = spatial.travel_times(locations, here) if here else {}
    for n in range(min(len(words), 8), 0, -1):
        if lid := _score(locations, words[:n], here, reach, whole=True):
            return lid
    return _score(locations, words, here, reach, whole=False)


def _owner_named(pack: dict, rest: str) -> list[str]:
    """The people a home phrase goes on with: "phòng | chị Vân", but not "phòng | lab kiếm Khoa"."""
    rest = lex.PERSON_TITLE_RE.sub("", rest.strip())
    return [
        who for who in _people_in(pack, rest)
        if any(re.match(re.escape(normalize_vi_en(a)) + r"(?!\w)", normalize_vi_en(rest)) for a in names.person_aliases(pack, who))
    ]


def resolve_location_mention(
    locations: dict[str, dict], phrase: str, *,
    pack: dict[str, Any] | None = None, actor: str | None = None, here: str | None = None, verb: str = "",
) -> str | None:
    """Match a Vietnamese/English place phrase to an existing location id.

    With ``here`` (where the mover stands) the phrase may also be relative ("phòng bên cạnh", "xuống lầu"), and
    with ``pack``/``actor`` it may name an owner ("phòng Ánh", "về phòng mình"). ``verb`` is the movement verb the
    phrase came after ("về")."""
    if not phrase or not isinstance(locations, dict):
        return None
    norm_phrase = normalize_vi_en(phrase)
    if not norm_phrase:
        return None
    moving = f"{normalize_vi_en(verb)} {norm_phrase}".strip()

    if here in locations:
        if lex.NEXT_DOOR_RE.search(norm_phrase):
            return next_door(locations, here)
        m = lex.STAIRS_RE.search(moving)
        if m and (target := stairs(locations, here, up=m.group(0).startswith("len"))):
            return target
    if norm_phrase in lex.GENERIC_STOP_PLACES:
        return None

    # 1. The whole name, an alias, a part of a combined name, or the id is in the phrase; the longest wins.
    best_lid, best_len = None, 0
    for lid, node in locations.items():
        for label in labels(lid, node):
            cand = normalize_vi_en(label)
            if len(cand) > best_len and not set(_words(label)) <= _GENERIC and re.search(r"(?<!\w)" + re.escape(cand) + r"(?!\w)", norm_phrase):
                best_lid, best_len = lid, len(cand)
    if best_lid:
        return best_lid

    # 2. Somebody's room or home.
    home = lex.HOME_PHRASE_RE.match(norm_phrase)
    if pack is not None and home:
        for who in _owner_named(pack, phrase[home.end():]):
            if lid := home_of(pack, locations, who, here, phrase[:home.end()]):
                return lid
        bare = not norm_phrase[home.end():].strip()
        mine = bool(lex.SELF_WORD_RE.match(norm_phrase[home.end():].strip()))
        if actor and (mine or (bare and re.search(r"\bve\b", normalize_vi_en(verb)))):
            if lid := home_of(pack, locations, actor, here, phrase[:home.end()]):
                return lid

    # 3. The words themselves.
    return _by_words(locations, phrase, here)

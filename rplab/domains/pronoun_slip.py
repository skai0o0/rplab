"""0ms check that a reply's dialogue keeps the xưng hô the writer was told to use.

A reply is not one sentence to one person. Each line of dialogue is said to someone: the person the
narration just turned to, the one the line calls by name, the friend being texted, or the turn's
addressee. The check works out who each line may be for and flags a word only when it fits none of
them:

* A line is held only to pairs the writer prompt actually gave as a rule (strict pairs from
  `resolve_pronouns` whose "gọi" is a pronoun). A line that may be for someone without such a rule
  (a bystander during a text chat, a soft fallback pair, a pair that calls by name) is not judged:
  the writer had no rule to break.
* A word counts only when it addresses the listener: "bà ấy", "bà Ngân", "đàn bà", "mặt mày",
  "hai bà ông" and cited words are not (`strip_non_address`), and "bà"/"ông" may point at a person
  the line mentions.
* Only a change of register is a slip: "tui" for "tao" is the same casual voice, "tôi" for "tui"
  or "tớ" for "tao" is not.
* When the evidence is unclear, the line is let through. A missed slip costs one odd word; a false
  alarm costs a rewrite of a reply that was right.
"""

import difflib
import re

from .presence import present_entities_at
from .pronouns import KIN_TERMS, adapt_call, gender_of, resolve_pronouns, strip_non_address

# Self words, by register. A swap inside a register ("tui"/"tao") is voice, not a slip.
SELF_REGISTER = {"tui": "casual", "tao": "casual", "tôi": "formal", "tớ": "soft", "mình": "soft"}
CHECKED_SELF = ("tui", "tôi", "tao", "tớ")
# Call words, by register. "anh"/"chị" are left out: they name third persons far too often.
CALL_REGISTER = {"ông": "ông", "bà": "bà", "cậu": "soft", "bạn": "soft", "mày": "rough"}
CHECKED_CALL = ("ông", "bà", "cậu", "mày")
# A "gọi" that is one of these is a pronoun rule; anything else ("Bình", "Hiển") calls by name and
# leaves the pronoun free, so there is nothing to hold the line to.
_PRONOUN_CALLS = set(CALL_REGISTER) | set(KIN_TERMS) | {"cưng", "bé", "nhóc", "con"}

_UTTERANCE_RE = re.compile(r'["“]([^"”]+)["”]|^[ \t]*>[ \t]?(.*\S.*)$', re.M)
_SPLIT_BUBBLE_RE = re.compile(r"(?m)^\s*---\s*$")
_TEXTING_CUE_RE = re.compile(
    r"\((?:dm_text|tin nhắn|nhắn tin|sms)\)|\bnhắn\b|\btin nhắn\b|\bgõ\b|\breply\b|\bmàn hình\b", re.I,
)
# A name is being called (not talked about) when a call particle or a pause follows it: "Bình ơi",
# "cậu Nem!", "rồi Nem.", "Ngân... cậu cũng", "Bà Ánh này, ...".
_VOCATIVE_TAIL_RE = re.compile(r"\s*(?:(?:ơi|à|ạ|nè|ới|này)(?!\w)|[,!?;:]|\.|…|$)")
_THIRD_BEFORE_NAME = r"(?:thằng|con|nhỏ|bé|lão|mụ|mỗi)"


def _name_index(pack):
    """entity id -> the names a line of text may call it by (proper nouns, so matched case-sensitively)."""
    out = {}
    user = pack.get("user") or {}
    if isinstance(user, dict) and user.get("name"):
        out["user"] = _tokens(user.get("name"), user.get("aliases"))
    for cid, c in (pack.get("characters") or {}).items():
        meta = c.get("meta") or {}
        if meta.get("name"):
            out[cid] = _tokens(meta.get("name"), meta.get("aliases"))
    return out


def _tokens(name, aliases):
    parts = str(name).split()
    toks = {str(name).strip(), parts[-1] if parts else ""}
    if len(parts) >= 3:
        toks.add(" ".join(parts[-2:]))
    toks.update(str(a).strip() for a in (aliases or []) if str(a or "").strip())
    return sorted((t for t in toks if len(t) >= 2), key=len, reverse=True)


def _named(text, ids, names):
    """Ids from `ids` whose name appears in text."""
    return {
        eid for eid in ids
        if any(re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text) for t in names.get(eid, ()))
    }


def _line_mentions(line, ids, names):
    """(called, talked_about) among `ids` in a line of dialogue."""
    kin = "|".join(KIN_TERMS)
    voc, third = set(), set()
    for eid in ids:
        for t in names.get(eid, ()):
            for m in re.finditer(rf"(?<!\w){re.escape(t)}(?!\w)", line):
                before = line[: m.start()]
                called = bool(_VOCATIVE_TAIL_RE.match(line[m.end():]))
                if re.search(rf"(?:^|\W){_THIRD_BEFORE_NAME}\s+$", before, re.I):
                    third.add(eid)  # "thằng Nem", "mỗi ông Hiển"
                elif re.search(rf"(?:^|\W)(?:{kin})\s+$", before, re.I):
                    (voc if called else third).add(eid)  # "bà Ngân!" calls her, "bà Ngân lại..." is about her
                elif called or not before.strip() or re.search(r"[.!?…,]\s*$", before):
                    voc.add(eid)  # "Bình ơi", "Bình đợi tớ", "...á Thư!"
    return voc, third - voc


def _rule_words(pair, pack, state, speaker_id):
    """(self registers, call registers) a strict pair allows: the tier pair plus the configured default."""
    selfs, calls = set(), set()
    tid = pair["target_id"]

    def _add(self_w, call_w):
        s = str(self_w or "").strip().lower()
        if s:
            selfs.add(SELF_REGISTER.get(s, s))
        c = str(call_w or "").strip().lower().split()
        if c:
            calls.add(CALL_REGISTER.get(c[0], c[0]))

    _add(pair.get("self"), pair.get("call"))
    edge = (((state.get("relationships") or {}).get("edges") or {}).get(speaker_id) or {}).get(tid) or (
        ((pack.get("relationships") or {}).get("edges") or {}).get(speaker_id) or {}
    ).get(tid) or {}
    dflt = edge.get("default") or {}
    if dflt:
        short = (str(pair.get("target_name") or "").split() or [""])[-1]
        _add(dflt.get("self"), adapt_call(dflt.get("call"), gender_of(pack, tid), short))
    return selfs, calls


def _is_rule(pair):
    """A pair the writer must keep: not a soft fallback suggestion, and its "gọi" is a pronoun."""
    if pair.get("is_fallback") and pair.get("lock") not in ("manual", "observed"):
        return False
    head = (str(pair.get("call") or "").strip().lower().split() or [""])[0]
    return head in _PRONOUN_CALLS


def _remote_partners(state, speaker_id):
    """People the speaker can be texting/calling this turn (not standing next to them)."""
    out = set()
    ch = state.get("active_channel") or {}
    if ch.get("channel_type", "in_person") != "in_person":
        out.update(ch.get("participants") or [])
    fr = state.get("interaction_frame") or {}
    if fr.get("channel_type", "in_person") != "in_person" and speaker_id in (fr.get("participants") or []):
        out.update(fr.get("participants") or [])
    out.discard(speaker_id)
    return out


_PRONOUN_TOKENS = (
    set(SELF_REGISTER) | set(CALL_REGISTER) | set(KIN_TERMS)
    | {"tụi", "bọn", "chúng", "ta", "mình", "bây", "ấy", "ổng", "bả", "ảnh", "chỉ", "cổ", "t", "m"}
)
_WORD_RE = re.compile(r"[^\W\d_]+|\d+|[^\w\s]", re.U)


def only_pronouns_changed(before, after):
    """True when `after` is `before` with only xưng hô words swapped, added or dropped.

    The pronoun fix must not reword a reply; anything else changed means it rewrote instead.
    """
    if not (after or "").strip():
        return False
    a = _WORD_RE.findall(before or "")
    b = _WORD_RE.findall(after)
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if any(w.lower() not in _PRONOUN_TOKENS for w in a[i1:i2] + b[j1:j2]):
            return False
    return True


def split_utterances(draft):
    """[(kind, text, narration_before)] in order; kind is 'speech' or 'text' (a '>' message line)."""
    out, pos = [], 0
    for m in _UTTERANCE_RE.finditer(draft or ""):
        narration = draft[pos: m.start()]
        if m.group(1) is not None:
            out.append(("speech", m.group(1), narration))
        else:
            out.append(("text", m.group(2), narration))
        pos = m.end()
    return out


def find_pronoun_slip(draft, pack, state, speaker_id, participants, focus_id):
    """First line of dialogue whose xưng/gọi fits none of its possible listeners' rules, or None.

    Returns {"slipped", "utterance", "rules": [{"target_id", "target_name", "self", "call"}], and the
    first rule's "target_name"/"self"/"call"} so a fix can restore exactly those pairs.
    """
    chars = pack.get("characters") or {}
    if not draft or speaker_id not in chars:
        return None
    pr = resolve_pronouns(pack, state, speaker_id, participants, focus_id=focus_id)
    pairs = {p["target_id"]: p for p in pr.get("pairs") or [] if p.get("target_id") and p["target_id"] != speaker_id}
    rules = {tid: p for tid, p in pairs.items() if _is_rule(p)}
    if not rules:
        return None

    names = _name_index(pack)
    all_ids = set(names) - {speaker_id}
    sp_loc = ((state.get("entities") or {}).get(speaker_id) or {}).get("location_id")
    partners = _remote_partners(state, speaker_id)
    nearby = set(present_entities_at(pack, state, sp_loc)) if sp_loc else set()
    # Anyone who can hear a spoken line: people at the speaker's place, plus everyone the prompt gave a pair.
    hearers = (nearby | set(pairs) | partners) - {speaker_id}
    all_names = [t for toks in names.values() for t in toks]

    focus = focus_id if focus_id in pairs else None
    evidence, texting = set(), False
    prev_bubble_audiences: set[str] = set()
    cur_bubble_audiences: set[str] = set()
    in_split_bubble = False
    for kind, line, narration in split_utterances(draft):
        if _SPLIT_BUBBLE_RE.search(narration):
            prev_bubble_audiences |= cur_bubble_audiences
            cur_bubble_audiences = set()
            evidence = set()
            texting = False
            in_split_bubble = True
            active_narr = _SPLIT_BUBBLE_RE.split(narration)[-1]
        else:
            active_narr = narration
        if active_narr.strip():
            narr_names = _named(active_narr, all_ids, names)
            if narr_names:
                evidence = narr_names
            texting = bool(_TEXTING_CUE_RE.search(active_narr))
        is_text = kind == "text" or (texting and bool(partners))
        # A message goes to the chat partner or whoever the narration says it is sent to.
        reachable = (partners | evidence) if is_text else hearers
        voc, third = _line_mentions(line, all_ids, names)
        pointed = voc | ((evidence & reachable) - third)

        # Everyone the line may be for: who it calls, who the narration turned to, the chat partner for a
        # message, and the turn's addressee unless the line talks about them.
        audience = set(pointed)
        if is_text:
            audience |= partners
        elif in_split_bubble and not pointed and prev_bubble_audiences:
            other_hearers = hearers - prev_bubble_audiences - third
            if other_hearers:
                if other_hearers - set(rules):
                    continue  # another present hearer has no strict rule, not ours to judge
                audience = other_hearers & set(rules)
            elif focus and focus not in third:
                if not pointed and hearers - set(pairs):
                    continue
                audience.add(focus)
        elif focus and focus not in third:
            if not pointed and hearers - set(pairs):
                continue  # a bystander the writer was given no pair for may be the listener
            audience.add(focus)
        if not audience:
            audience = (set(rules) & hearers) - third  # the line talks ABOUT the focus: someone else hears it
        if audience:
            cur_bubble_audiences |= audience
        if not audience or any(a not in rules for a in audience):
            continue  # a listener the writer was given no rule for, or no idea who: not ours to judge

        selfs, calls = set(), set()
        for a in audience:
            s, c = _rule_words(rules[a], pack, state, speaker_id)
            selfs |= s
            calls |= c
        # A bystander with only a suggested pair may be turned to mid-line ("..., bà khỏi trách tui"):
        # a word that fits that suggestion is not evidence of a slip.
        for h in (hearers & set(pairs)) - set(rules):
            s, c = _rule_words(pairs[h], pack, state, speaker_id)
            selfs |= s
            calls |= c
        # "bà"/"ông" may point at someone the line mentions ("Nghe bà mắng" about Ánh).
        for m in (voc | third) - audience:
            if m in rules:
                calls |= _rule_words(rules[m], pack, state, speaker_id)[1]
            g = gender_of(pack, m)
            calls |= {"bà"} if g == "nu" else {"ông"} if g == "nam" else {"ông", "bà"}

        cleaned = strip_non_address(line, all_names).lower()
        bad = [w for w in CHECKED_SELF if SELF_REGISTER[w] not in selfs]
        bad += [w for w in CHECKED_CALL if CALL_REGISTER[w] not in calls]
        for w in bad:
            if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", cleaned):
                # The listener the line points at comes first; the turn's addressee after.
                ordered = [rules[a] for a in sorted(audience, key=lambda a: (a not in voc, a not in pointed, a != focus, a))]
                rule_list = [
                    {"target_id": p["target_id"], "target_name": p["target_name"], "self": p["self"], "call": p["call"]}
                    for p in ordered
                ]
                return {
                    "slipped": w,
                    "utterance": line.strip(),
                    "rules": rule_list,
                    "target_name": rule_list[0]["target_name"],
                    "self": rule_list[0]["self"],
                    "call": rule_list[0]["call"],
                }
    return None

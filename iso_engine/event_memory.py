"""Retrieve scoped evidence from a simulation's existing event history.

An utterance is evidence of what was said, not proof that its content is true.
The caller supplies one session and branch, and owns persistence.
"""

from __future__ import annotations

import math
import os
import re
import unicodedata
from bisect import bisect_right
from collections.abc import Mapping

from .perception import is_thought, visible_history
from . import semantic_memory

_STOP_WORDS = frozenset(
    "a ai anh ay ban bay biet cho chi co da dang day di duoc em gi ha hay "
    "khong khi la lam luc minh mot nay nao nhe nhi nhu nhung oi roi sao se "
    "toi truoc va vay voi vua".split()
)
_WORDS = re.compile(r"[^\W_]+", re.UNICODE)
_QUOTES = re.compile(r'“([^”]*)”|"([^"]*)"|‘([^’]*)’|\'([^\']*)\'')
_CLAIM = re.compile(r"^([\w]+(?:\s+[\w]+){0,5})\s+là\s+([^.!?;,:“”\"‘’']{1,100})[.!]?\s*$", re.IGNORECASE)
_LOCATION = re.compile(r"^([\w]+(?:\s+[\w]+){0,3}?)\s+(?:đang\s+)?ở\s+([^.!?;,:“”\"‘’']{1,100})[.!]?\s*$", re.IGNORECASE)
_CORRECTION = re.compile(r"^đính\s+chính\s*:\s*(.+)$", re.IGNORECASE)
_NEGATED = re.compile(r"\b(?:không|chưa|chẳng|chả|đừng|khỏi|chớ)\b", re.IGNORECASE)
_KINDS = {"speech", "whisper", "message"}
_EXCLUDED_SPEAKERS = {"user", "nguoi_dan_truyen", "toan_canh", "narrator", "scene"}
_CLOCK_KEYS = ("mode", "year", "month", "day", "hour", "minute")


def _normalized(text):
    # Remove the possessive before stripping accents so it remains distinct
    # from "cửa", which can be a meaningful part of a subject.
    text = re.sub(r"\bcủa\b", " ", text[:4096], flags=re.IGNORECASE)
    text = re.sub(r"\b(?:nơi|chỗ)\b", "vi tri", text, flags=re.IGNORECASE)
    normalized = unicodedata.normalize("NFKD", text.casefold().replace("đ", "d"))
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    for pattern, replacement in (
        (r"\b(?:ky hieu|code)\b", "ma"), (r"\b(?:danh xung|ten goi)\b", "ten"),
        (r"\b(?:dia diem|vi tri)\b", "vitri"),
        (r"\bthoi gian\b", "gio"), (r"\btrang phuc\b", "ao"),
        (r"\bsac\b", "mau"), (r"\btiem\b", "quan"),
    ):
        normalized = re.sub(pattern, replacement, normalized)
    return normalized


def _tokens(text):
    normalized = _normalized(text)
    return {word for word in _WORDS.findall(normalized)[:256]
            if len(word) >= 2 and word not in _STOP_WORDS}


def _quoted(text):
    return [next(group for group in match.groups() if group is not None).strip()
            for match in _QUOTES.finditer(text)]


def _negated_context(text):
    """Reject inferred claims from an utterance whose narration negates it."""
    return bool(_NEGATED.search(_QUOTES.sub("", text)))


def _question_context(text):
    context = _QUOTES.sub("", text)
    return "?" in context or bool(re.search(r"\b(?:hỏi|liệu)\b", context, re.IGNORECASE))


def _claim(text):
    match = _CLAIM.fullmatch(text.strip())
    if not match:
        location = _LOCATION.fullmatch(text.strip())
        if not location:
            return None
        name, place = location.group(1).strip(), location.group(2).strip()
        name_parts = name.split()
        pronouns = {"tôi", "tui", "mình", "tớ", "ta", "anh", "chị", "em", "bạn", "cô", "cậu"}
        if (not all(part[0].isupper() for part in name_parts) or name.casefold() in pronouns
                or re.search(r"\b(?:không|chưa|chẳng|đâu|nào|gì|sẽ|định|muốn|lúc|giờ|ngày|mai|qua|từng|đã)\b",
                             place, re.IGNORECASE)):
            return None
        return ("vị trí " + " ".join(name.casefold().split()), " ".join(place.casefold().split()))
    subject, value = match.group(1).strip(), match.group(2).strip()
    # Questions and negation are not positive assertions or corrections.
    if any(word in _tokens(subject + " " + value) for word in ("chua", "chang", "phai")):
        return None
    if re.search(r"\b(?:không|chưa|chẳng|phải|gì|sao|nào|nhỉ)\b", subject + " " + value, re.IGNORECASE):
        return None
    return (" ".join(subject.casefold().split()), value.casefold())


def _direct_claim(text):
    if _negated_context(text) or _question_context(text):
        return None
    quotes = _quoted(text)
    if len(quotes) > 1:
        return None
    pieces = quotes if quotes else [text.strip()]
    found = [_claim(piece) for piece in pieces]
    found = [claim for claim in found if claim]
    return found[0] if len(found) == 1 else None


def _correction_claim(text):
    if _negated_context(text):
        return None
    quotes = _quoted(text)
    if len(quotes) > 1 or "?" in text:
        return None
    if quotes:
        context = _QUOTES.sub("", text)
        if re.search(r"\b(?:không|chưa|chẳng|chả|đừng|đâu|liệu|có|hỏi|muốn|định|thử)\b",
                     context, re.IGNORECASE):
            return None
    pieces = quotes if quotes else [text.strip()]
    found = []
    for piece in pieces:
        match = _CORRECTION.fullmatch(piece)
        claim = _claim(match.group(1)) if match else None
        if claim:
            found.append(claim)
    return found[0] if len(found) == 1 else None


def _clock(event):
    result = {}
    clock = event.get("clock")
    if isinstance(clock, dict):
        for key in _CLOCK_KEYS:
            value = clock.get(key)
            if key == "mode" and value in ("calendar", "relative"):
                result[key] = value
            elif key != "mode" and isinstance(value, int) and not isinstance(value, bool):
                result[key] = value
    return result


def _valid_id(value):
    return ((isinstance(value, int) and not isinstance(value, bool) and value >= 0)
            or (isinstance(value, str) and bool(value.strip()) and len(value) <= 128))


def _records(history):
    """Build a bounded timeline, validating relay sources before recipients."""
    records, heard = [], {}
    start = max(0, len(history) - 10000)
    for index in range(start, len(history)):
        message = history[index]
        if not isinstance(message, dict) or message.get("in_context") is False:
            continue
        speaker, turn_id, events = message.get("speaker"), message.get("turn_id"), message.get("events")
        if not isinstance(speaker, str) or not _valid_id(turn_id) or not isinstance(events, list):
            continue
        for event_index, event in enumerate(events[:100]):
            if not isinstance(event, dict) or event.get("actor_id") != speaker:
                continue
            kind, text, witnesses = event.get("kind"), event.get("text"), event.get("witnesses")
            if (not isinstance(kind, str) or kind not in _KINDS
                    or not isinstance(text, str) or not text or len(text) > 4096 or is_thought(text)
                    or not isinstance(witnesses, list) or len(witnesses) > 100
                    or not all(isinstance(w, str) and w for w in witnesses)):
                continue
            source_type, claim, basis = "direct", _direct_claim(text), (index, event_index)
            correction = _correction_claim(text) if speaker == "user" else None
            if correction:
                source_type, claim = "correction", correction
            if speaker != "user":
                if speaker in _EXCLUDED_SPEAKERS:
                    continue
                if _negated_context(text) or _question_context(text):
                    continue
                quotes = _quoted(text)
                matches = [(quote, heard[(speaker, quote)]) for quote in quotes
                           if (speaker, quote) in heard] if len(quotes) == 1 else []
                # Do not combine quotations or surrounding Writer inventions.
                if len(matches) != 1:
                    continue
                text, source = matches[0]
                # Only the matched excerpt can establish its topic. Another
                # quotation in the same user event is not part of this relay.
                source_type, claim, basis = "relay", (_correction_claim(text) or _claim(text)), source["basis"]
            record = {"turn_id": turn_id, "event_index": event_index, "actor_id": speaker,
                      "kind": kind, "text": text, "clock": _clock(event),
                      "witnesses": list(witnesses), "source_type": source_type,
                      "confidence": "reported" if source_type == "relay" else "heard"}
            item = {"record": record, "claim": claim, "order": (index, event_index), "basis": basis}
            records.append(item)
            if speaker == "user":
                if _negated_context(text) or _question_context(text):
                    continue
                quotes = _quoted(text)
                if len(quotes) > 1:
                    continue
                quotes = quotes or [text.strip()]
            else:
                quotes = [text]
            for witness in witnesses:
                if witness != "user":
                    for quote in quotes:
                        if quote:
                            # Preserve an already received instance of this
                            # source so loops never extend its provenance.
                            old = heard.get((witness, quote))
                            if old is None or old["basis"] != item["basis"]:
                                heard[(witness, quote)] = item
    return records


def _visible(item, viewers):
    return viewers.issubset(set(item["record"]["witnesses"]))


def _trust_for(trust, actor):
    value = trust.get(actor) if isinstance(trust, Mapping) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100 and math.isfinite(value):
        return value
    return 50


def _project(records, viewers, trust=None):
    # Build one ordered correction index per subject for any viewer. A group
    # must avoid older evidence if even one member knows a correction.
    corrections = {}
    for item in records:
        if (item["record"]["source_type"] == "correction" and item["claim"]
                and viewers.intersection(item["record"]["witnesses"])):
            corrections.setdefault(item["claim"][0], []).append(item)
    correction_index = {}
    for subject, entries in corrections.items():
        last_value = entries[-1]["claim"][1]
        last_different = next((i for i in range(len(entries) - 1, -1, -1)
                               if entries[i]["claim"][1] != last_value), -1)
        correction_index[subject] = ([entry["order"] for entry in entries], last_value, last_different)
    projected = []
    prior_by_subject = {}
    for item in records:
        if not _visible(item, viewers):
            continue
        record = dict(item["record"])
        # The narrator of a verified relay already has the original event.
        if (len(viewers) == 1 and record["source_type"] == "relay"
                and record["actor_id"] in viewers):
            continue
        record["witnesses"] = list(record["witnesses"])
        record["clock"] = dict(record["clock"])
        claim = item["claim"]
        superseded = False
        if claim and claim[0] in correction_index:
            orders, last_value, last_different = correction_index[claim[0]]
            start = bisect_right(orders, item["basis"])
            superseded = start < len(orders) and (last_value != claim[1] or last_different >= start)
        record["status"] = "superseded" if superseded else "active"
        if record["source_type"] == "correction" and claim:
            prior = prior_by_subject.get(claim[0])
            if prior and prior["claim"][1] != claim[1]:
                source = prior["record"]
                record["supersedes"] = {"turn_id": source["turn_id"], "event_index": source["event_index"]}
        if claim and record["source_type"] in ("direct", "correction"):
            prior_by_subject[claim[0]] = item
        projected.append((item["order"], record, item["basis"], claim))
    if len(viewers) == 1:
        # One root utterance is one piece of evidence, regardless of how many
        # times it is passed around. Prefer its direct form when visible.
        origins = {}
        for order, record, basis, claim in projected:
            if record["status"] != "active" or not claim:
                continue
            score = (_trust_for(trust, record["actor_id"]), record["source_type"] != "relay")
            previous = origins.get(basis)
            direct = record["source_type"] != "relay"
            if previous is None or (direct and not previous[2]):
                origins[basis] = (claim, score, direct)
        subjects = {}
        for claim, score, _ in origins.values():
            values = subjects.setdefault(claim[0], {})
            values[claim[1]] = max(score, values.get(claim[1], (-1, False)))
        leaders = {}
        for subject, values in subjects.items():
            best = max(values.values())
            winners = sum(score == best for score in values.values())
            second = max((score for score in values.values() if score != best), default=best)
            leaders[subject] = (best, winners, second)
        for _, record, _, claim in projected:
            if record["status"] != "active" or not claim:
                continue
            values = subjects[claim[0]]
            own = values[claim[1]]
            if len(values) == 1:
                belief, reason = "tentative", "single_source"
            else:
                best, winners, second = leaders[claim[0]]
                if own == best and winners > 1:
                    belief, reason = "disputed", "tie"
                else:
                    belief = "preferred" if own == best else "doubtful"
                    comparison = second if own == best else best
                    reason = "trust" if own[0] != comparison[0] else "direct"
            record["belief"], record["belief_reason"] = belief, reason
    return projected


def _rank(items, query, limit, *, explain=False):
    if not query:
        ranked = [(0, *item) for item in sorted(items, key=lambda item: item[0], reverse=True)]
        selected = _choose(ranked, limit, diversify=False)
        return ([{**record, "retrieval_reason": "recent"} for record in selected]
                if explain else selected)
    terms = _tokens(query)
    if not terms:
        return []
    location_query = bool(re.search(r"\b(?:ở|tại|đâu|nơi|chỗ|vị trí|địa điểm)\b", query, re.IGNORECASE))
    asking_who = bool(re.search(r"\bai\b", query, re.IGNORECASE))
    explicit_names = set()
    for pattern in (r"\b(?:vị trí(?:\s+của)?|địa điểm(?:\s+của)?|nhân vật)\s+([^\W\d_]\w*)",
                    r"\b([^\W\d_]\w*)\s+(?:đang\s+)?(?:ở|tại)\b"):
        for match in re.finditer(pattern, query, re.IGNORECASE):
            name = match.group(1)
            if name[0].isupper():
                explicit_names.update(_tokens(name))
    if location_query and explicit_names:
        items = [item for item in items if not item[3] or "vitri" not in _tokens(item[3][0])
                 or bool(explicit_names & _tokens(item[3][0]))]
    # A specified code subject must not silently fall back to a generic code
    # when the requested subject is absent from the visible evidence.
    query_words = _WORDS.findall(_normalized(query))[:256]
    known_code_qualifiers = {"cua", "ve"}
    for _, _, _, claim in items:
        if claim:
            subject_words = _tokens(claim[0])
            if "ma" in subject_words:
                known_code_qualifiers.update(subject_words - {"ma"})
    for index, word in enumerate(query_words):
        if word != "ma" or index + 1 >= len(query_words):
            continue
        qualifier = query_words[index + 1]
        filler = _STOP_WORDS | {"ma", "so", "bi", "mat", "giup", "truoc", "sau", "do", "nay", "nao",
                                "hom", "cu", "dung", "tui", "noi"}
        looks_like_value = index + 2 < len(query_words) and query_words[index + 2].isdigit()
        if qualifier in known_code_qualifiers and qualifier not in filler and not looks_like_value:
            items = [item for item in items if not item[3] or "ma" not in _tokens(item[3][0])
                     or qualifier in _tokens(item[3][0])]
        break
    subject_matches = set()
    for _, record, _, claim in items:
        if not claim or record["status"] != "active":
            continue
        subject = _tokens(claim[0])
        exact = bool(subject) and subject.issubset(terms)
        location = "vitri" in subject and (
            "vitri" in terms or (location_query and bool((subject - {"vitri"}) & terms))
            or (asking_who and bool(_tokens(claim[1])) and _tokens(claim[1]).issubset(terms)))
        if exact or location:
            subject_matches.add(claim[0])
    # When the question includes a more specific subject, such as "mã cửa",
    # do not let an overlapping generic "mã" dominate the result.
    subjects = {subject: _tokens(subject) for subject in subject_matches}
    strongest_subjects = {subject for subject, words in subjects.items()
                          if not any(words < other for other in subjects.values())}
    matches = [(terms & _tokens(record["text"]), order, record, basis, claim)
               for order, record, basis, claim in items]
    matches = [item for item in matches if item[0]]
    # Bring conflicting values into view whenever the query matches one
    # claim, even when the question names one particular value.
    relevant_subjects = (strongest_subjects or
                         {item[4][0] for item in matches if item[4] and item[2]["status"] == "active"})
    matched_orders = {item[1] for item in matches}
    matches.extend((set(), order, record, basis, claim) for order, record, basis, claim in items
                   if order not in matched_orders and claim and claim[0] in relevant_subjects)
    frequencies = {term: sum(term in item[0] for item in matches) for term in terms}
    count = len(matches)
    ranked = [(sum(1 + math.log((count + 1) / (frequencies[term] + 1)) for term in matched)
               + (12 + len(_tokens(claim[0])) if claim and claim[0] in strongest_subjects else 0),
               order, record, basis, claim)
              for matched, order, record, basis, claim in matches]
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if ranked:
        ranked = [item for item in ranked if item[0] > ranked[0][0] / 2
                  or (item[4] and item[4][0] in relevant_subjects)]
    lexical = _choose(ranked, limit, diversify=True)
    def explain_lexical(records):
        if not explain:
            return records
        return [{**record, "retrieval_reason": "keyword" if terms & _tokens(record["text"]) else "subject"}
                for record in records]
    if len(lexical) >= min(limit, 20):
        return explain_lexical(lexical)
    # Only already-authorized, active and (for recall) non-recent events reach
    # the optional local model. Lexical results stay in their original order.
    if os.environ.get("RPLAB_EMBEDDING_DIR", "").strip():
        lexical_orders = {item[1] for item in matches}
        eligible = [item for item in items if item[1]["status"] == "active"]
        if strongest_subjects:
            eligible = [item for item in eligible if item[3] and item[3][0] in strongest_subjects]
        eligible.sort(key=lambda item: (item[0] in lexical_orders, item[0]), reverse=True)
        # Repeated chat filler should not crowd out other distinct source texts.
        unique_eligible, seen_texts = [], set()
        for item in eligible:
            text = item[1]["text"]
            if text not in seen_texts:
                unique_eligible.append(item)
                seen_texts.add(text)
                if len(unique_eligible) == semantic_memory.MAX_CANDIDATES:
                    break
        eligible = unique_eligible
    else:
        eligible = []
    semantic_scores = {}
    if eligible:
        try:
            scores = semantic_memory.similarities(query, [item[1]["text"] for item in eligible])
        except Exception:
            scores = None
        if (isinstance(scores, list) and len(scores) == len(eligible)
                and all(isinstance(score, (int, float)) and not isinstance(score, bool)
                        and math.isfinite(score) and -1.0001 <= score <= 1.0001 for score in scores)):
            semantic_scores = {item[0]: float(score) for item, score in zip(eligible, scores)
                               if score >= semantic_memory.MIN_SIMILARITY}
    if not semantic_scores:
        return explain_lexical(lexical)
    selected_ids = {id(record) for record in lexical}
    used_origins = {basis for _, record, basis, _ in items if id(record) in selected_ids}
    semantic = [(semantic_scores[order], order, record, basis, claim)
                for order, record, basis, claim in eligible
                if order in semantic_scores and basis not in used_origins]
    semantic.sort(key=lambda item: (item[0], item[1]), reverse=True)
    semantic_results = _choose(semantic, min(limit, 20) - len(lexical), diversify=True)
    if explain:
        semantic_results = [{**record, "retrieval_reason": "semantic"} for record in semantic_results]
    return explain_lexical(lexical) + semantic_results


def _choose(ranked, limit, *, diversify):
    result, seen_origins, seen_claims, deferred = [], set(), set(), []
    preferred = {}
    for index, (_, _, record, basis, _) in enumerate(ranked):
        current = preferred.get(basis)
        if current is None or (record["source_type"] != "relay"
                               and ranked[current][2]["source_type"] == "relay") or (
                record["source_type"] == ranked[current][2]["source_type"] == "relay"
                and ranked[index][1] < ranked[current][1]):
            preferred[basis] = index
    for index, (_, _, record, basis, claim) in enumerate(ranked):
        if preferred[basis] != index:
            continue
        if basis in seen_origins:
            continue
        seen_origins.add(basis)
        if diversify and claim and claim in seen_claims:
            deferred.append(record)
            continue
        if claim:
            seen_claims.add(claim)
        result.append(record)
        if len(result) == min(limit, 20):
            return result
    result.extend(deferred[:max(0, min(limit, 20) - len(result))])
    return result


def _valid_limit(limit):
    return isinstance(limit, int) and not isinstance(limit, bool) and limit > 0


def inspect_memories(history, viewer, query="", *, limit=20, trust=None):
    """Return accessible evidence, including superseded entries, for one NPC."""
    if (not isinstance(history, list) or not isinstance(viewer, str) or not viewer
            or not isinstance(query, str) or not _valid_limit(limit)):
        return []
    return _rank(_project(_records(history), {viewer}, trust), query, limit, explain=True)


def _recent_indices(history, viewers_set, recent):
    indices = set()
    if recent:
        for index in range(len(history) - 1, max(-1, len(history) - 10001), -1):
            if visible_history([history[index]], list(viewers_set), trust_legacy_witnesses=False):
                indices.add(index)
                if len(indices) >= recent:
                    break
    return indices


def recall(history, viewers, query, *, recent=20, limit=5, trust=None):
    """Return older active evidence accessible to all viewers, ranked locally."""
    return memory_context(history, viewers, query, recent=recent, trust=trust,
                          recall_limit=limit)[0]


def recent_beliefs(history, viewers, *, recent=20, trust=None, limit=5):
    """Return recent belief-bearing evidence for a single viewer."""
    return memory_context(history, viewers, "", recent=recent, trust=trust,
                          recent_limit=limit)[1]


def memory_context(history, viewers, query, *, recent=20, trust=None, recall_limit=5, recent_limit=5,
                   superseded_bases=None):
    """Return (older recall, recent beliefs) using one scoped history pass."""
    if (not isinstance(history, list) or not isinstance(viewers, (list, tuple))
            or not viewers or not all(isinstance(v, str) and v for v in viewers)
            or not isinstance(query, str)
            or not isinstance(recent, int) or isinstance(recent, bool) or recent < 0
            or not _valid_limit(recall_limit) or not _valid_limit(recent_limit)):
        return [], []
    viewers_set = set(viewers)
    recent_indices = _recent_indices(history, viewers_set, recent)
    records = _records(history)
    projected = _project(records, viewers_set, trust)
    # An appointment may be superseded for only one participant. Suppress its
    # original basis, including verified relays, in any shared Writer context.
    older = []
    has_query_terms = bool(_tokens(query))
    if has_query_terms:
        if superseded_bases is None:
            from . import agenda
            superseded_bases = agenda.superseded_bases(history, viewers_set)
        older = [item for item in projected if item[1]["status"] == "active"
                 and item[0][0] not in recent_indices and item[2] not in superseded_bases]
    recent_items = [item for item in projected if item[0][0] in recent_indices and "belief" in item[1]]
    return (_rank(older, query, recall_limit) if has_query_terms else [],
            _rank(recent_items, "", recent_limit) if len(viewers_set) == 1 else [])

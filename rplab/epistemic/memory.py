"""Structured Claims, Trust-Resolved Beliefs, Witnessed Agenda, and Memory Inspector."""

from __future__ import annotations

import copy
import re
from typing import Any

from rplab.domains import time_engine

from . import atoms as atom_lib
from . import scenes
from .embeddings import HybridRetriever, OpenRouterEmbedder


def ingest_stage1_extractions(
    state: dict,
    stage1_result: dict,
    *,
    turn_id: int | str,
    clock: dict | None = None,
) -> None:
    """Append grounded claims and plans from Stage 1 into state with inherited witnesses."""
    claims_store = state.setdefault("claims", [])
    for cl in stage1_result.get("claims") or []:
        if not isinstance(cl, dict) or not cl.get("value"):
            continue
        claims_store.append({
            **({"permanent": cl["permanent"]} if isinstance(cl.get("permanent"), bool) else {}),
            "subject": str(cl.get("subject") or "").strip(),
            "predicate": str(cl.get("predicate") or "").strip(),
            "value": str(cl.get("value") or "").strip(),
            "evidence_quote": str(cl.get("evidence_quote") or ""),
            "source_actor": cl.get("actor_id") or "user",
            "witnesses": list(dict.fromkeys(cl.get("witnesses") or ["user"])),
            "turn_id": turn_id,
            "clock": copy.deepcopy(clock or state.get("clock") or {}),
        })

    agenda_store = state.setdefault("agenda", [])
    for pl in stage1_result.get("plans") or []:
        if not isinstance(pl, dict) or not pl.get("text"):
            continue
        agenda_store.append({
            "text": str(pl["text"]).strip(),
            "place_id": pl.get("place_id"),
            "with_actors": list(pl.get("with_actors") or []),
            "due_clock": copy.deepcopy(pl.get("due_clock")),
            "status": pl.get("status") or "planned",
            "witnesses": list(dict.fromkeys(pl.get("witnesses") or ["user"])),
            "turn_id": turn_id,
            "created_clock": copy.deepcopy(clock or state.get("clock") or {}),
        })


ACTIVE_AGENDA = ("planned", "scheduled", "rescheduled")
SAME_APPOINTMENT_MIN = 30


def _same_appointment(item: dict, ap: dict) -> bool:
    """An agenda item from the player's own words that already covers this appointment."""
    if item.get("atom_key") or item.get("status") not in ACTIVE_AGENDA or item.get("place_id") != ap["place_id"]:
        return False
    if not set(item.get("with_actors") or []) & set(ap["with_actors"]):
        return False
    gap = scenes.clock_diff_minutes(item.get("due_clock"), ap["due_clock"]) if item.get("due_clock") else None
    return gap is not None and abs(gap) <= SAME_APPOINTMENT_MIN


def sync_atom_appointments(state: dict, atoms: list[dict] | None) -> int:
    """Keep the agenda in step with the appointments in the live memory atoms.

    A dated, placed plan or promise (between characters, or a character's word to the player) joins
    the agenda, so living_world takes the people there on time. When its message is edited or
    regenerated away the item is cancelled; when a later message closes it, it is done. ``atoms`` None
    (they could not be read) changes nothing. Returns how many items changed.
    """
    if atoms is None:
        return 0
    agenda = state.setdefault("agenda", [])
    wanted = {ap["atom_key"]: ap for ap in atom_lib.appointments(atoms)}
    have: set[str] = set()
    changed = 0
    for item in agenda:
        key = item.get("atom_key") if isinstance(item, dict) else None
        if not key:
            continue
        have.add(key)
        ap = wanted.get(key)
        status = item.get("status")
        new = (
            "cancelled" if ap is None else "done" if ap["status"] == "done"
            else "planned" if status == "cancelled" else status
        )
        if status in (*ACTIVE_AGENDA, "cancelled") and new != status:
            item["status"] = new
            changed += 1
    for key, ap in wanted.items():
        if key in have or ap["status"] != "planned":
            continue
        if any(isinstance(it, dict) and _same_appointment(it, ap) for it in agenda):
            continue
        agenda.append(ap)
        changed += 1
    return changed


def _trust_for(state: dict, viewer: str, source_actor: str) -> int:
    edges = ((state.get("relationships") or {}).get("edges") or {})
    edge = (edges.get(viewer) or {}).get(source_actor) or {}
    val = edge.get("trust", 50)
    return max(0, min(100, int(val))) if isinstance(val, (int, float)) and not isinstance(val, bool) else 50


def with_names(pack: dict, text: object) -> str:
    """Stored records point at people and places by id; a prompt names them ("duong_ngoc_anh" -> "Dương Ngọc Ánh")."""
    out = str(text or "")
    ids = {cid: ((card or {}).get("meta") or {}).get("name") for cid, card in (pack.get("characters") or {}).items()}
    # A one-word place id ("bep") could be a word of the text.
    ids.update({lid: (node or {}).get("name") for lid, node in (pack.get("locations") or {}).items() if "_" in lid})
    for key, name in ids.items():
        if name and key in out:
            out = re.sub(rf"(?<!\w){re.escape(key)}(?!\w)", lambda _m, n=str(name): n, out)
    player = str((pack.get("user") or {}).get("name") or "").strip()
    if player:
        out = re.sub(r"(?<!\w)user(?!\w)", lambda _m: player, out)
    return out


def claim_text(pack: dict, claim: object) -> str:
    """A stored "subject predicate: value" as plain words: ids become names, a bare "true" goes."""
    if isinstance(claim, dict):
        claim = f"{claim.get('subject')} {claim.get('predicate')}: {claim.get('value')}"
    return re.sub(r"(?i):\s*true\s*$", "", with_names(pack, claim)).replace("_", " ")


def plan_concerns(item: dict, viewer: str) -> bool:
    """A plan is the viewer's business when it names them or was made between them and the player alone."""
    with_actors = item.get("with_actors") or []
    if with_actors:
        return viewer in with_actors
    return not (set(item.get("witnesses") or []) - {"user", viewer})


def plan_line(pack: dict, item: dict, viewer: str, name_of) -> str:
    """One prompt line for a plan: who it involves, when, where it was said.

    Without an ``atom_key`` it was read from the player's words, and whose plan it is may be unsaid.
    """
    turn = f"lượt #{item['turn_id']}" if item.get("turn_id") is not None else ""
    said = turn if item.get("atom_key") else f"{name_of('user')} nhắc" + (f" ở {turn}" if turn else "")
    people = ", ".join(name_of(a) for a in item.get("with_actors") or [])
    due = time_engine.format_clock_rich(item["due_clock"]) if item.get("due_clock") else ""
    meta = " · ".join(x for x in ("lịch hẹn", said, f"gồm {people}" if people else "", f"hẹn {due}" if due else "") if x)
    line = f"- [{meta}] {with_names(pack, item.get('text'))}"
    if not people and not plan_concerns(item, viewer):
        line += f" (không nói rõ là của ai, {name_of(viewer)} đừng tự nhận là của mình)"
    return line


def resolve_beliefs_for_viewer(pack: dict, state: dict, viewer: str) -> list[dict]:
    """Filter claims strictly by `viewer` and resolve conflicts via directed `trust` + recency."""
    if not viewer:
        return []
    visible = [
        (idx, cl)
        for idx, cl in enumerate(state.get("claims") or [])
        if isinstance(cl, dict)
        and cl.get("status") not in ("expired", "superseded")
        and isinstance(cl.get("witnesses"), list)
        and ("all" in cl["witnesses"] or viewer in cl["witnesses"])
    ]
    grouped: dict[tuple[str, str], list[tuple[int, dict]]] = {}
    for idx, cl in visible:
        key = (str(cl.get("subject") or "").casefold(), str(cl.get("predicate") or "").casefold())
        grouped.setdefault(key, []).append((idx, cl))

    resolved: list[dict] = []
    for _, entries in grouped.items():
        scored = []
        for idx, cl in entries:
            src = str(cl.get("source_actor") or "user")
            trust = 100 if src == viewer else _trust_for(state, viewer, src)
            scored.append((trust, idx, cl))
        scored.sort(key=lambda item: (-item[0], -item[1]))
        top_trust, _, best = scored[0]
        distinct_values = {str(c.get("value") or "").casefold() for _, _, c in scored}
        if len(distinct_values) == 1:
            certainty = "trusted" if top_trust >= 65 else "tentative"
        else:
            second_trust = scored[1][0]
            certainty = "trusted" if (top_trust - second_trust) >= 20 else "conflicted"
        resolved.append({
            "subject": best.get("subject"),
            "predicate": best.get("predicate"),
            "value": best.get("value"),
            "source_actor": best.get("source_actor"),
            "trust": top_trust,
            "certainty": certainty,
            "turn_id": best.get("turn_id"),
            "clock": copy.deepcopy(best.get("clock") or {}),
            "witnesses": list(best.get("witnesses") or []),
        })
    resolved.sort(key=lambda b: int(b.get("turn_id") or 0) if str(b.get("turn_id")).isdigit() else 0, reverse=True)
    return resolved


def active_agenda_for_viewers(state: dict, viewers: list[str] | tuple[str, ...]) -> list[dict]:
    """Return active agenda items jointly witnessed by every viewer in `viewers`."""
    vset = {v for v in (viewers or []) if isinstance(v, str) and v}
    if not vset:
        return []
    out = []
    for item in state.get("agenda") or []:
        if not isinstance(item, dict) or item.get("status") not in ("planned", "scheduled", "rescheduled"):
            continue
        w = item.get("witnesses") or []
        if "all" in w or vset.issubset(set(w)):
            out.append(copy.deepcopy(item))
    return out


def collect_searchable_items(
    pack: dict, state: dict, history: list[dict], *, atoms: list[dict] | None = None,
) -> list[dict]:
    """Collect episodic events, structured claims, hard_memory facts and memory atoms into unified items.

    A raw episodic event is replaced by its atoms once the background atomizer has covered it.
    """
    items: list[dict] = []
    covered = {(a.get("turn_id"), int(a.get("event_idx") or 0)) for a in (atoms or []) if isinstance(a, dict)}
    for msg in history or []:
        if not isinstance(msg, dict) or msg.get("in_context") is False:
            continue
        tid = msg.get("turn_id")
        events = msg.get("events")
        if isinstance(events, list) and events:
            for eidx, ev in enumerate(events):
                if not isinstance(ev, dict) or ev.get("delivery_state") == "inner_thought":
                    continue
                txt = str(ev.get("text") or "").strip()
                if not txt or (tid, eidx) in covered:
                    continue
                items.append({
                    "tier": "episodic_event",
                    "cache_key": f"turn:{tid}:{eidx}",
                    "turn_id": tid,
                    "actor_id": ev.get("actor_id") or msg.get("speaker"),
                    "delivery_state": ev.get("delivery_state") or ev.get("kind"),
                    "text": txt,
                    "witnesses": list(ev.get("witnesses") or []),
                    "clock": copy.deepcopy(ev.get("clock") or {}),
                })
        elif (
            isinstance(msg.get("witnesses"), list) and isinstance(msg.get("content"), str)
            and msg["content"].strip() and (tid, 0) not in covered
        ):
            items.append({
                "tier": "episodic_event",
                "cache_key": f"turn:{tid}:0",
                "turn_id": tid,
                "actor_id": msg.get("speaker"),
                "text": msg["content"].strip(),
                "witnesses": list(msg["witnesses"]),
            })

    for idx, cl in enumerate(state.get("claims") or []):
        if not isinstance(cl, dict) or not cl.get("value") or cl.get("status") in ("expired", "superseded"):
            continue
        items.append({
            "tier": "structured_claim",
            "cache_key": f"claim:{idx}",
            "turn_id": cl.get("turn_id"),
            "actor_id": cl.get("source_actor"),
            "text": f"{cl.get('subject')} {cl.get('predicate')}: {cl.get('value')}".strip(),
            "witnesses": list(cl.get("witnesses") or []),
            "clock": copy.deepcopy(cl.get("clock") or {}),
        })

    for fact in state.get("hard_memory") or []:
        if not isinstance(fact, dict) or fact.get("status") in ("superseded", "expired"):
            continue
        txt = str(fact.get("text") or "").strip()
        if not txt:
            continue
        items.append({
            "tier": "world_fact",
            "cache_key": f"fact:{fact.get('id') or len(items)}",
            "text": txt,
            "witnesses": list(fact.get("known_by") or []),
            "secret": bool(fact.get("secret")) or fact.get("status") == "secret",
            "status": fact.get("status"),
        })
    if atoms:
        now_clock = state.get("clock") if isinstance(state.get("clock"), dict) else None
        items.extend(atom_lib.atoms_to_search_items(atoms, now_clock))
    return items


def inspect_character_memory(
    pack: dict,
    state: dict,
    history: list[dict],
    viewer: str,
    query: str = "",
    *,
    session_id: str = "",
    embedder: OpenRouterEmbedder | None = None,
    top_k: int = 20,
) -> dict[str, Any]:
    """Return strictly scoped memories, beliefs, and agenda for a single character (or 'user')."""
    chars = pack.get("characters") or {}
    if viewer != "user" and viewer not in chars:
        raise ValueError(f"Nhân vật không hợp lệ: {viewer}")
    all_items = collect_searchable_items(pack, state, history)
    q = str(query or "").strip()
    if q:
        memories = HybridRetriever.retrieve_memories(
            q, all_items, [viewer], session_id=session_id, top_k=top_k, embedder=embedder,
        )
    else:
        authorized = [
            it for it in all_items
            if "all" in (it.get("witnesses") or []) or viewer in (it.get("witnesses") or [])
        ]
        memories = [{**it, "_retrieval_reason": "recent"} for it in authorized[-top_k:]]
    visible_capsules = [
        copy.deepcopy(c)
        for c in (state.get("scene_capsules") or [])
        if isinstance(c, dict) and ("all" in (c.get("witnesses") or []) or viewer in (c.get("witnesses") or []))
    ]
    visible_arcs = [
        copy.deepcopy(a)
        for a in (state.get("arc_summaries") or [])
        if isinstance(a, dict) and ("all" in (a.get("witnesses") or []) or viewer in (a.get("witnesses") or []))
    ]
    return {
        "viewer": viewer,
        "memories": memories,
        "beliefs": resolve_beliefs_for_viewer(pack, state, viewer),
        "agenda": active_agenda_for_viewers(state, [viewer]),
        "scene_capsules": visible_capsules,
        "arc_summaries": visible_arcs,
    }

"""What each LLM role receives and returns, in one place.

Three roles per turn (plus background jobs):

- **Logic** (``extract_fn(system_prompt, payload_json) -> (Stage1Proposal, cost)``): reads the
  player's line and returns structured facts. Validated by ``continuity.validate_stage1_proposal``.
- **Decision** (``decision_fn(state, questions) -> DecisionResult``): answers small multiple-choice
  or 0..1 questions about a scene. Parsed by ``providers.decisions``.
- **Writer**: receives chat messages built by the compiler and returns prose.

These are ``TypedDict`` (no runtime dependency): annotate with them, and use the ``coerce_*``
helpers where untrusted model output enters the engine.
"""

from __future__ import annotations

from typing import Any, Callable, Literal, TypedDict

# ----------------------------------------------------------------------------- Logic (Stage 1)

LocationPhase = Literal["arrived", "in_transit", "at_door", "left_unspecified", "shift_subzone", "stay_here"]
PlaceScale = Literal["sub_area", "next_door", "same_building", "nearby", "city", "far"]


class LocationUpdate(TypedDict, total=False):
    actor_id: str                    # "user" or a character id
    phase: LocationPhase
    to_location_id: str | None       # a known location id, or None for a new place
    new_location_name: str | None    # accented proper name when the place is not on the map yet
    new_location_scale: PlaceScale | None
    new_location_parent_id: str | None
    travel_min: int | None
    sub_zone: str | None
    evidence_quote: str              # verbatim narration that proves the move


class Stage1Event(TypedDict, total=False):
    text: str
    delivery_state: str              # public_room, private_whisper, remote_dm, inner_thought…
    target_ids: list[str]


class Stage1Proposal(TypedDict, total=False):
    continuity_action: str
    action_duration_group: str
    duration_minutes: int
    events: list[Stage1Event]
    location_updates: list[LocationUpdate]
    move_to: str | None
    moving_companions: list[str]
    entity_moves: list[dict[str, Any]]
    plans: list[dict[str, Any]]


ExtractFn = Callable[[str, str], "tuple[Stage1Proposal, float]"]

# ----------------------------------------------------------------------------- Decision


class ChoiceQuestion(TypedDict, total=False):
    type: Literal["choice"]
    criteria: dict[str, str]         # option id -> description
    instructions: str


class NoulQuestion(TypedDict, total=False):
    type: Literal["noul"]            # probability 0..1
    instructions: str


class ScoreQuestion(TypedDict, total=False):
    type: Literal["score"]           # integer index 0..len(criteria)-1
    criteria: dict[str, str]
    instructions: str


DecisionQuestion = ChoiceQuestion | NoulQuestion | ScoreQuestion


class DecisionAnswer(TypedDict, total=False):
    choice: str
    confidence: float
    probabilities: dict[str, float]
    noul: float
    score: float


class DecisionResult(TypedDict, total=False):
    answers: dict[str, DecisionAnswer]
    cost: float
    secs: float
    model: str


DecisionFn = Callable[[dict, "dict[str, DecisionQuestion]"], DecisionResult]

# ----------------------------------------------------------------------------- coercion helpers

_PHASES = {"arrived", "in_transit", "at_door", "at_doorway", "left_unspecified", "depart_unspecified",
           "shift_subzone", "stay_here"}
_SCALES = {"sub_area", "next_door", "same_building", "nearby", "city", "far"}


def _opt_str(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def coerce_location_update(raw: Any) -> LocationUpdate | None:
    """Clean one ``location_updates`` item from the Logic LLM; None when it is unusable."""
    if not isinstance(raw, dict):
        return None
    actor = _opt_str(raw.get("actor_id"))
    phase = (_opt_str(raw.get("phase")) or _opt_str(raw.get("transition")) or "").lower()
    if not actor or phase not in _PHASES:
        return None
    out: LocationUpdate = {"actor_id": actor, "phase": phase}  # type: ignore[typeddict-item]
    for key in ("to_location_id", "new_location_name", "new_location_parent_id", "sub_zone"):
        if (val := _opt_str(raw.get(key))) is not None:
            out[key] = val  # type: ignore[literal-required]
    scale = (_opt_str(raw.get("new_location_scale")) or "").lower()
    if scale in _SCALES:
        out["new_location_scale"] = scale  # type: ignore[typeddict-item]
    travel = raw.get("travel_min")
    if isinstance(travel, (int, float)) and not isinstance(travel, bool) and travel > 0:
        out["travel_min"] = int(round(travel))
    out["evidence_quote"] = str(raw.get("evidence_quote") or "").strip()
    return out

"""Canonical Character/World schema facade (drop-in replacement for legacy rpformat)."""

from rplab.domains.pronouns import (
    DEFAULT_PRONOUN_DEFAULTS,
    USER_PRONOUN_PAIRS,
    _infer_dialect,
    _infer_pronouns_from_text,
    _parse_pronoun_pair,
    _resolve_sparse_edge,
    adapt_call,
    co_located_npcs,
    detect_user_pronoun_pair,
    forbidden_pronouns,
    gender_of,
    has_authored_pronouns,
    infer_reciprocal,
    norm_gender,
    pair_when_alone,
    resolve_pronouns,
    restore_authored_pronouns,
    speech_line,
)
from rplab.domains.relationships import (
    relationship_can_shift,
    relationship_evidence,
)
from rplab.domains.spatial import (
    _norm_loc_str,
    candidate_locations,
    find_matching_location,
    inherited_lore_ids,
    location_breadcrumb,
    location_tags,
)
from rplab.domains.time_engine import (
    TIME_DELTAS,
    TIME_DELTA_LABELS,
    WEEKDAYS_VI,
    _clock_to_dt,
    apply_time_delta,
    clock_diff_minutes,
    format_clock,
    reset_stale_npc_locations,
    time_period_vi,
)
from . import cards, world
from .cards import (
    REQUIRED_V1,
    SELECT_LABELS,
    FormatError,
    _auto_keywords,
    _split_list,
    ccv3_to_char,
    char_to_internal,
    extract_v1_char_world_data,
    field_label,
    fill_placeholders,
    profile,
    slug,
    upgrade_char_v1_to_v2,
    validate_char,
    validate_char_v2,
)
from .world import (
    _guess_location_tags,
    _norm_location_node,
    _normalize_world_v2,
    _parse_v1_clock,
    _resolve_char_from_disk,
    bootstrap_session,
    build_single_world_pack,
    load_world,
    fill_session,
    minors_present,
    upgrade_world_v1_to_v2,
)

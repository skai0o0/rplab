"""The model and play settings a vault saves, and the upgrade of rows saved by older pages.

A settings row is sent as the options of every turn. Keys that only removed pages read stay out of it,
and so does every API key: those live encrypted in the vault (``rplab.storage.vault``), and
``rplab.providers.endpoints`` picks the one each call sends.
"""

from __future__ import annotations

SETTINGS_VERSION = 1

# Every option the engine or the app reads.
KNOWN = frozenset({
    # Writer
    "provider", "model", "base_url", "reasoning", "max_tokens", "temperature", "top_p", "safety",
    "or_providers", "or_quant", "or_fallbacks", "writer_style", "writer_route_mode", "agy_byom_url",
    "fallback_enabled", "fallback_on_intimate", "fallback_provider", "fallback_model", "fallback_base_url",
    "fallback_reasoning", "fallback_or_providers", "fallback_or_quant",
    # Decision and Logic
    "director_model", "use_director", "director_script", "decision_max_rounds", "decision_time_budget_s",
    "use_logic_llm", "extract_provider", "extract_model", "extract_base_url", "extract_reasoning",
    "extract_max_tokens",
    # Memory, lore and the living world
    "embed_model", "rag_embedding_enabled", "memory_gate", "memory_gate_candidates", "atomize_memory",
    "lore4_budget", "lore4_max_entries", "lore4_scan_depth", "offscreen_life", "ambient_bubble",
    "use_appraisal", "appraisal_escalation", "appraisal_max_npcs", "chain_max", "world_first_mode", "autonomous_continue",
    # Playground / direct LLM controls
    "json_mode", "include_venice_system_prompt",
    "settings_version",
})

# API keys older pages kept as plain text in the row, and the vault entry each one moves to. A key
# with no entry (an embedding-only OpenRouter key, the translator's key) is dropped.
SECRETS = {
    "extract_api_key": "LOGIC_API_KEY",
    "api_key": "CUSTOM_API_KEY",
    "fallback_api_key": "CUSTOM_API_KEY",
    "embed_api_key": None,
    "translate_api_key": None,
}


def strip_secrets(options: dict | None) -> dict:
    """Turn options without any API key: a client from before the vault may still send one."""
    return {k: v for k, v in (options or {}).items() if k not in SECRETS}


def migrate_settings(data: dict | None) -> tuple[dict, dict[str, str]]:
    """``(settings, secrets)``: the row with only known options, and the keys it held, by vault entry.

    A vault entry gets the first non-empty key that maps to it, in ``SECRETS`` order.
    """
    data = data if isinstance(data, dict) else {}
    secrets: dict[str, str] = {}
    for name, entry in SECRETS.items():
        value = str(data.get(name) or "").strip()
        if entry and value and entry not in secrets:
            secrets[entry] = value
    clean = {k: v for k, v in data.items() if k in KNOWN}
    clean["settings_version"] = SETTINGS_VERSION
    return clean, secrets


def is_current(data: dict | None) -> bool:
    return isinstance(data, dict) and data.get("settings_version") == SETTINGS_VERSION and set(data) <= KNOWN

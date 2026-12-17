"""Pronoun check and the small request that fixes a slip.

After the Writer answers, a 0 ms regex pass (``domains.pronoun_slip``) finds a line of dialogue that uses
the wrong pronoun pair with its own listener. The fix is one small request: the finished reply plus the
pair rules, no scene and no reasoning, so only the pronouns change.
"""

from __future__ import annotations

import re

from rplab.domains import pronoun_slip
from rplab.storage import prompts


def detect_pronoun_slip(draft, pack, state, speaker_id, ch_participants, focus_id):
    """The first line of dialogue whose pronouns do not match its listener (see domains.pronoun_slip), or None."""
    if not draft or not pack:
        return None
    return pronoun_slip.find_pronoun_slip(draft, pack, state, speaker_id, ch_participants, focus_id)


def pronoun_fix_messages(draft, char, slip=None, focus_pair=None, pronoun_rule_text=""):
    """Small standalone request that only swaps wrong pronouns in a finished reply.

    A pronoun fix changes a few words, so it needs the reply and the pair rules, not the scene: no
    world context, no history, no reasoning. Returns None when there is no rule to restore.
    """
    rules = [r for r in ((slip or {}).get("rules") or []) if r.get("target_name")]
    if not rules and isinstance(focus_pair, dict) and focus_pair.get("target_name"):
        rules = [focus_pair]
    if rules:
        rules_text = "\n".join(f"- Với {r['target_name']}: xưng \"{r['self']}\", gọi \"{r['call']}\"" for r in rules)
    else:
        found = re.findall(r"với\s+(.+?):\s+xưng\s+'(.+?)'\s*-\s*gọi\s+'(.+?)'", pronoun_rule_text or "")
        if not found:
            return None
        rules_text = "\n".join(f"- Với {n}: xưng \"{s_}\", gọi \"{c}\"" for n, s_, c in found)
    if slip and slip.get("utterance"):
        problem = (
            f"Trong câu thoại «{slip['utterance']}», {char} dùng sai đại từ \"{slip['slipped']}\". "
            "Chỉ sửa trong câu thoại này; các câu thoại khác có thể đang nói với người khác, giữ nguyên."
        )
    elif slip:
        problem = f"Lời thoại của {char} có chỗ dùng sai đại từ \"{slip['slipped']}\"."
    else:
        problem = f"Lời thoại của {char} có chỗ dùng sai đại từ xưng hô."
    instr = prompts.render("judge.surgical_fix", char=char, problem=problem, rules=rules_text)
    return [{"role": "system", "content": instr}, {"role": "user", "content": draft.strip()}]

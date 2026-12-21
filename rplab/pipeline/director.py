"""Logic as director: world events and an ordered list of steps for each player turn.

The Logic call (Stage 1) already reads the player's message for facts: channel, targets, movement,
time. With the director on, the same call also returns ``direction`` as strict JSON:

- ``world_events``: what changes on its own because of this turn, from a fixed set of kinds
                    (someone sets off to the player or elsewhere, walks out, a mood or a bond moves,
                    something happens around the scene);
- ``steps``       : what happens next, in order. Each step says who acts, where, over which channel
                    (face to face, a phone call, a text), toward whom, what kind of act it is
                    (``action_type``, a fixed enum) and where they go afterwards. One character may
                    take several steps. A step away from the player is a cut the player does not see.

The director coordinates; it never writes attitude. Whether a character agrees, refuses, how they
feel and what they say is the Writer's call from the character card and the lorebook: the writer
gets a mechanical task line (``STEP_ACTIONS``), never a note from the director.

Example (prison session): the boss tells the secretary to have the corridor guard bring a prisoner
up. Steps: the secretary replies, then calls the guard; the guard replies on the phone; the guard
walks into the cell and summons a prisoner; the prisoner reacts and both set off.

The engine replays the steps against the world before anyone speaks and drops what cannot happen:
someone acting on news that never reached them, someone in two places, a face-to-face line to
someone who is not there, a muted character. Knowledge spreads step by step: everyone present hears
a face-to-face step, the other end hears a call or a text. Moves happen when their step plays (walk
to ``location`` before, ``then_go`` after), so a step that never plays leaves no trace.

The validated steps become the session's ``script_queue`` ``{id, steps, cursor, status, knows}``:
step 0 plays in the player's turn, each NPC chain turn plays ``steps[cursor]``. Every message is saved
with the state from just before it, so that state holds the cursor of its step: stopping, continuing
and redoing from any step need nothing else.

The plan is made before anyone speaks, so it is checked again after every step against what the step
really did (``after_step``): who heard it, whether its actor went along (the position settled before
the writer wrote), whether the reply already made the next call. A move the prose did not show is
not made behind the player's back (``exit_step``).

Flow in ``v3_pipeline``: ``parse`` -> ``apply_world`` (before Stage 2) -> ``cast_script`` (after the
responder; picks the speaker) -> ``store`` -> each step: ``enter_step`` before the writer,
``step_events`` + ``exit_step`` + ``after_step`` at commit; chain turns ``take_step`` the next one.
"""

from __future__ import annotations

import copy
import re
import uuid
from typing import Any

from rplab.domains import hooks as hooks_lib, location_tracker, pools, presence, spatial
from rplab.epistemic import appraisal, continuity, memory, projection
from rplab.text.names import QUOTED_RE as _QUOTED_RE, find_names as _find_names, has_words as _has_words
from rplab.world import commitments, laws
from . import camera

NARRATOR = "nguoi_dan_truyen"
_WS_RE = re.compile(r"\s+")
# Step actions that stay where the actor is and may carry a commitment (then they become 'work_on').
WORK_ACTIONS = ("work_on", "reply", "react", "prepare")
WHY_MAX = 160
VIA_STATE = {"call": "voice_call", "text": "remote_dm", "aside": "subgroup_aside"}
FACE = ("in_person", "aside")  # steps where the actor stands at 'location' with the targets
QUEUE_LIVE = ("running", "paused")

_PAYLOAD_LINE = (
    "Payload có thêm: cast_state {id:{one_liner, location_id, mood, rel_to_user:{level,trust,friction} (0-100), silent_turns, muted, doing (việc đang làm ngoài màn hình)}}, "
    "bonds [{from, to, level, trust, friction, tag}] (quan hệ đáng chú ý giữa các nhân vật, có hướng: from nhìn to thế nào; tag là lời của from), "
    "open_plans (kế hoạch người chơi biết), max_steps, moods (giá trị mood hợp lệ).\n"
)
_WORLD_TYPES = (
    "type NpcId = string;     // id trong present_npcs/absent_npcs, không bao giờ là 'user': người chơi tự nói, tự làm phần của mình\n"
    "type WorldEvent =\n"
    "  | { kind: 'arrive'; actor: NpcId }                                    // người ở nơi khác lên đường tới chỗ người chơi\n"
    "  | { kind: 'leave'; actor: NpcId; to: LocId | null }                   // người có mặt lặng lẽ bỏ đi\n"
    "  | { kind: 'move'; actor: NpcId; to: LocId }                           // ai đó (ở đâu cũng được) chuyển sang nơi khác\n"
    "  | { kind: 'mood'; actor: NpcId; mood: string }                        // mood ∈ moods\n"
    "  | { kind: 'bond'; actor: NpcId; toward: CharId; axis: 'level' | 'trust' | 'friction'; dir: 'up' | 'down' }\n"
    "  | { kind: 'watch'; actor: NpcId; watched: CharId[] }                // actor lén nhìn/nghe trộm những người cùng chỗ (họ không biết)\n"
    "  | { kind: 'happening'; text: string };                                // chuyện xảy ra quanh chỗ người chơi (tả sự việc, không tả cảm xúc ai)\n"
)
_ACTIONS_LINE = " | ".join(f"'{a}'" for a in pools.STEP_ACTIONS)
_STEP_TYPE = (
    "interface Step {\n"
    "  step_id: number;        // 1, 2, 3… đúng thứ tự xảy ra\n"
    "  actor: NpcId;\n"
    "  location: LocId;        // nơi bước này diễn ra; khác chỗ actor đang đứng = actor đi tới đó trước\n"
    "  via: 'in_person' | 'aside' | 'call' | 'text';  // nói trực tiếp | nói riêng tại chỗ (kéo ra góc, ghé tai: người xung quanh không nghe) | gọi điện | nhắn tin\n"
    "  targets: CharId[];      // hướng tới ai ('user' là người chơi); in_person: người đang ở 'location'\n"
    "  mode: 'speak' | 'act';  // act = bước không cần lời (đứng nhìn, làm việc); người vừa được người chơi nói tới luôn là 'speak'\n"
    f"  action_type: {_ACTIONS_LINE};\n"
    "  then_go: LocId | null;  // xong bước thì đi đâu (null = ở lại)\n"
    "  with: CharId[];         // ai đi cùng khi then_go (phải đang ở 'location')\n"
    "  commitment: string | null;  // id trong open_commitments, chỉ cho action_type 'work_on'\n"
    "  hook?: string | null;       // id trong hooks nếu bước này dùng mầm chuyện engine gợi ý\n"
    "}\n"
    "// action_type: reply = đáp người vừa nói/gọi; relay_order = chuyển lời/lệnh cho người khác; call_someone = liên lạc ai đó;\n"
    "// summon = gọi người tới/ra; react = phản ứng với điều vừa xảy ra; escort = dẫn người đi (then_go + with);\n"
    "// depart = rời đi (then_go); observe = chỉ quan sát; prepare = chuẩn bị việc được giao;\n"
    "// work_on = owner làm việc đang nợ (commitment = id) ngay trong bước này, tới lúc xong.\n"
)
_SCRIPT_RULES = (
    "D0 vai trò: bạn chỉ ĐIỀU PHỐI: ai làm việc gì, ở đâu, qua kênh nào, tới ai. Bạn KHÔNG quyết thái độ, cảm xúc, lời lẽ, "
    "hay việc nhân vật đồng ý hay từ chối: Writer quyết theo hồ sơ nhân vật. Không có trường ghi chú; đừng nhồi thái độ vào bất kỳ trường nào.\n"
    "D1 nhân quả: không ai hành động theo tin họ chưa nhận được. Người nghe được lượt này (có mặt, hoặc cùng kênh nhắn/gọi) biết ngay; "
    "người khác chỉ biết khi một bước trước đó tới được họ: bước in_person thì mọi người đang ở 'location' đều nghe, bước aside/call/text thì chỉ người trong 'targets' nhận. "
    "Một người không thể ở hai nơi; muốn đổi chỗ thì đặt 'location' mới (actor tự đi tới) hoặc then_go.\n"
    "D2 các bước: liệt kê đủ các bước mà lời/lệnh của người chơi kéo theo NGAY (trong vài phút), đúng thứ tự xảy ra. "
    "Lệnh được chuyển tiếp thì có bước người nhận lệnh liên lạc người thi hành, bước người thi hành đáp, bước người thi hành tới chỗ đối tượng, "
    "bước đối tượng phản ứng. Một nhân vật được nhiều bước, liền nhau cũng được. "
    "Lệnh để người thi hành tự chọn (chọn một người, một món) thì bạn chọn thay họ (đó là việc cơ học: ai/cái gì), dựa trên one_liner/vị trí. "
    "Dẫn ai đi thì có bước actor tới chỗ người đó (location = nơi người đó đang ở), bước người đó phản ứng, rồi then_go kèm with=[người đó]. "
    "Việc mất nhiều thời gian (đi xa, áp giải sang khu khác) thì kết bằng then_go, không diễn cảnh tới nơi. "
    "Lượt bình thường thì 1 bước; chỉ kéo dài khi có chuỗi việc thật sự phải diễn ra. Tối đa max_steps. "
    "Dừng khi việc được giao đã bắt đầu và kết quả trực tiếp đầu tiên đã hiện ra, hoặc khi bước tiếp theo cần người chơi quyết. Không làm hộ người chơi.\n"
    "D3 bước đầu: người nhận trực tiếp trong target_ids (kể cả qua tin nhắn/cuộc gọi) LUÔN có bước, thường đứng đầu; "
    "người được trích dẫn trả lời (R10) đứng đầu. Người chỉ nghe thấy mà không có việc gì → không cho bước. Không chọn người muted=true.\n"
    "D4 kênh: in_person thì 'targets' phải đang ở 'location' (người chơi chỉ khi người chơi ở đó). "
    "Bước diễn ở nơi người chơi không có mặt là cảnh cắt: người chơi không chứng kiến. "
    "Khi camera (R13) không ở chỗ người chơi thì các bước diễn ở nơi của camera, giữa những người ở đó, không hướng tới 'user'.\n"
    "D5 chuyện riêng giữa các nhân vật: không phải mọi thứ đều hướng về người chơi. Hai nhân vật có thể có chuyện riêng của họ "
    "(kéo nhau ra góc thì thầm, rủ nhau đi chỗ khác) qua via 'aside', targets không có 'user'. side_scenes trong payload là những nhóm "
    "đang nói riêng: bước tiếp theo giữa họ vẫn là aside cho tới khi một người quay ra nói với người khác hoặc rời đi. "
    "bonds cho biết ai thân, ai đang căng với ai: khi điều vừa xảy ra chạm tới một người, người thân hoặc người đang căng với họ "
    "có thể có bước hướng tới họ (để ý, hỏi han, va chạm), đặt sau các bước đáp người chơi.\n"
    "D7 việc đang nợ (open_commitments): việc chỉ xong khi owner thật sự làm nó trong một bước 'work_on' (commitment = id). "
    "Người chơi hỏi tới hay nhắc việc (kể cả nói trống 'vụ lúc nãy', 'việc mình nhờ') → bước ĐẦU TIÊN là 'work_on' của owner. "
    "Owner đang rảnh ở đúng chỗ làm được và cảnh đang chùng → cũng có thể cho bước 'work_on'. Việc cần đi chỗ khác thì đặt "
    "'location' là nơi làm. Đừng cho bước nào khác nói như thể việc đã xong. Owner là người chơi → không có bước work_on.\n"
    "D8 luật thế giới (world_order): mọi bước và world_events phải tuân theo world_rules và active_laws. "
    "Không xếp bước cho nhân vật vào nơi bị khóa/cấm hoặc dùng kênh bị cấm. Nếu có open_violations hoặc ai đó vừa phạm luật, "
    "người giữ trật tự (enforcers) có mặt hoặc nhận được tin phải phản ứng theo luật thay vì bỏ qua.\n"
    "D9 móc chuyện (hooks): hooks là mầm tình huống engine đã kiểm nhận thức (lệch nền, quan hệ căng, mục tiêu riêng, lịch sắp tới, vi phạm luật). "
    "Dùng khi hợp cảnh (đặt hook=id, tối đa 1 bước/lượt, đặt sau bước đáp trực tiếp); nếu không hợp thì bỏ qua.\n"
)
_WORLD_RULE = (
    "D6 world_events: chỉ khi do điều vừa xảy ra hoặc đã có sẵn (mood, quan hệ, open_plans, giờ giấc); không lý do rõ → []. "
    "arrive cho người vắng mặt được gọi tới/có hẹn (người đó có bước ở chỗ cũ thì đặt then_go thay vì arrive). "
    "mood/bond chỉ khi lượt này chạm rõ vào nhân vật đó. bond.toward là người vừa tác động tới actor trong lượt này: người chơi "
    "(actor nghe/thấy người chơi), một nhân vật có bước qua lại với actor, hoặc người bị nhắc tới trong điều actor vừa nghe/thấy. "
    "Engine bỏ bond không có tiếp xúc đó. Mỗi người tối đa 1 mood, 1 bond."
)

DIRECTOR_SECTION = (
    "\n\n# ĐẠO DIỄN (trường `direction`)\n"
    "Phân tích xong thì bạn còn là ĐẠO DIỄN ĐIỀU PHỐI: lập danh sách các bước sẽ diễn ra ngay sau lượt này. "
    "Engine kiểm tra rồi thi hành từng bước, Writer viết chữ cho từng bước.\n"
    + _PAYLOAD_LINE
    + "```ts\n"
    "interface Stage1Result { /* …các trường ở trên… */ direction: Direction; }\n"
    "interface Direction {\n"
    "  world_events: WorldEvent[];  // phần lớn lượt là []\n"
    "  steps: Step[];               // [] nếu không ai có việc gì\n"
    "}\n"
    + _WORLD_TYPES + _STEP_TYPE
    + "```\n"
    + _SCRIPT_RULES + _WORLD_RULE
)

# Steps off: Logic still changes the world, the responder picks who speaks as before.
WORLD_ONLY_SECTION = (
    "\n\n# ĐẠO DIỄN (trường `direction`)\n"
    "Phân tích xong thì bạn còn quyết định thế giới tự đổi gì vì lượt này. Engine thi hành; ai lên tiếng do engine chọn, bạn không xếp.\n"
    + _PAYLOAD_LINE.replace(", max_steps", "")
    + "```ts\n"
    "interface Stage1Result { /* …các trường ở trên… */ direction: Direction; }\n"
    "interface Direction { world_events: WorldEvent[]; }  // phần lớn lượt là []\n"
    + _WORLD_TYPES
    + "```\n"
    + _WORLD_RULE.replace(" (người đó có bước ở chỗ cũ thì đặt then_go thay vì arrive)", "")
)

DIRECTOR_STEP = (
    "\n7. Đạo diễn: thế giới tự đổi gì (D6)? Lượt này kéo theo chuỗi việc nào, ai làm gì, ở đâu, qua kênh nào, "
    "tin truyền tới ai theo thứ tự nào (D1-D4)? Kiểm tra từng bước: actor đã biết chưa, đang ở đâu. Rồi kiểm lại mọi id trước khi xuất."
)
WORLD_ONLY_STEP = "\n7. Đạo diễn: thế giới tự đổi gì (D6)? Rồi kiểm lại mọi id trước khi xuất."


def system_prompt(base: str, *, script: bool = True) -> str:
    """The Logic prompt with the director section (role, output field, rules, one more thinking step).

    ``script=False`` keeps only the world events: no steps, the responder picks the speaker."""
    return (
        base.replace("Bạn là hàm `analyze(payload) -> Stage1Result`", "Bạn là hàm `analyze(payload) -> Stage1Result` kiêm đạo diễn cảnh", 1)
        + (DIRECTOR_SECTION + DIRECTOR_STEP if script else WORLD_ONLY_SECTION + WORLD_ONLY_STEP)
    )


def _clean(value: Any, limit: int) -> str:
    text = _WS_RE.sub(" ", str(value or "")).strip().strip('"“”')
    return text[:limit].rstrip()


def _chars(pack: dict) -> dict:
    return pack.get("characters") or {}


def _name(pack: dict, cid: str | None) -> str:
    if cid == "user":
        return str((pack.get("user") or {}).get("name") or "Người chơi")
    return str(((_chars(pack).get(cid) or {}).get("meta") or {}).get("name") or cid or "")


def _short(pack: dict, cid: str | None) -> str:
    """The name as a chip shows it: the last two words (Lê Thảo Vy -> Thảo Vy)."""
    words = _name(pack, cid).split()
    return " ".join(words[-2:]) if len(words) > 2 else " ".join(words)


def _loc_name(state: dict, lid: str | None) -> str:
    return str(((state.get("locations") or {}).get(lid) or {}).get("name") or lid or "")


def place_name(state: dict, lid: str | None) -> str:
    """A place's name for the X-Ray and the writer."""
    return _loc_name(state, lid)


def _loc_of(state: dict, cid: str) -> str | None:
    return ((state.get("entities") or {}).get(cid) or {}).get("location_id")


def _is_departed(state: dict, cid: str) -> bool:
    ent = (state.get("entities") or {}).get(cid) or {}
    return ent.get("status") == "departed" or ent.get("presence_mode") == "departed"


def _muted(state: dict) -> set[str]:
    return {c for c in (state.get("director_muted") or []) if isinstance(c, str)}


def _str_id(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _ids(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value else []
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        if isinstance(item, str) and item:
            out.append(item)
        elif isinstance(item, list):
            out.extend(sub for sub in item if isinstance(sub, str) and sub)
    return out


BONDS_MAX = 12
BOND_TAG_MAX = 48


def _notable(edge: dict) -> int:
    """How much a bond stands out from indifference (0 = a stranger), or -1 when it does not."""
    level, trust, friction = int(edge.get("level", 50)), int(edge.get("trust", 50)), int(edge.get("friction", 0))
    tag = bool(str(edge.get("tag") or "").strip())
    if abs(level - 50) < 20 and friction < 40 and not tag:
        return -1
    return max(abs(level - 50), abs(trust - 50), friction) + (10 if tag else 0)


def notable_bonds(pack: dict, state: dict, scene_loc: str | None = None, *, limit: int = BONDS_MAX) -> list[dict]:
    """The bonds between characters worth the director's attention, strongest first: pairs who are
    both at the scene, then those from someone at the scene to someone elsewhere (a call, a text, a
    friend who should hear of it). Authored world data, never a card's secrets."""
    edges = (state.get("relationships") or {}).get("edges") or {}
    here = set(presence.co_located_npcs(pack, state, scene_loc or _loc_of(state, "user")))
    rows = []
    for a in _chars(pack):
        if _is_departed(state, a):
            continue
        for b, edge in (edges.get(a) or {}).items():
            if b == a or b == "user" or b not in _chars(pack) or not isinstance(edge, dict) or a not in here or _is_departed(state, b):
                continue
            weight = _notable(edge)
            if weight < 0:
                continue
            row = {"from": a, "to": b, **{ax: int(edge.get(ax, 50 if ax != "friction" else 0)) for ax in pools.PSYCHOLOGY_AXES}}
            if (tag := _clean(edge.get("tag"), BOND_TAG_MAX)):
                row["tag"] = tag
            rows.append((b in here, weight, row))
    rows.sort(key=lambda r: (not r[0], -r[1]))
    return [r for _, _, r in rows[:limit]]


def payload_extras(
    pack: dict,
    state: dict,
    *,
    script: bool = True,
    scene_loc: str | None = None,
    hooks: list[dict] | None = None,
    scene_idle: bool = False,
) -> dict[str, Any]:
    """Extra Logic payload for directing: where everyone is, public traits, mood, bonds, plans.

    Only what the player-scoped Logic may see: card one-liners (no secrets), the player's own plans,
    and the authored bonds between the characters at the scene.
    """
    entities = state.get("entities") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    muted = _muted(state)
    cast_state: dict[str, dict] = {}
    for cid, card in _chars(pack).items():
        if _is_departed(state, cid):
            continue
        ent = entities.get(cid) or {}
        rel = (edges.get(cid) or {}).get("user") or {}
        cast_state[cid] = {
            "one_liner": _clean(((card or {}).get("core") or {}).get("one_liner"), 140),
            "location_id": ent.get("location_id"),
            "mood": ent.get("mood") or "normal",
            "rel_to_user": {a: int(rel.get(a, 50)) for a in pools.PSYCHOLOGY_AXES},
            "silent_turns": int(ent.get("silence_turns") or 0),
            "muted": cid in muted,
            **({"roles": r} if (r := laws.actor_roles(pack, state, cid)) else {}),
            **({"doing": d} if (d := (((state.get("offscreen") or {}).get("doing") or {}).get(cid) or {}).get("text")) else {}),
        }
    plans = []
    for item in memory.active_agenda_for_viewers(state, ["user"])[:4]:
        plans.append({
            "text": _clean(item.get("text"), 160),
            "place_id": item.get("place_id"),
            "with": list(item.get("with_actors") or []),
            "due_clock": item.get("due_clock"),
        })
    out = {"cast_state": cast_state, "open_plans": plans, "moods": list(pools.MOOD_POOL)}
    bonds = notable_bonds(pack, state, scene_loc)
    if bonds:
        out["bonds"] = bonds
    scenes = live_side_scenes(state)
    if scenes:
        out["side_scenes"] = [{"people": s["participants"], "location_id": s["location_id"]} for s in scenes]
    hook_rows = hooks_lib.payload_view(hooks)
    if hook_rows:
        out["hooks"] = hook_rows
    if scene_idle:
        out["scene_idle"] = True
    if script:
        out["max_steps"] = pools.DIRECTOR_MAX_BEATS
    return out


# --------------------------------------------------------------------------- parse


def parse(raw: Any, pack: dict, state: dict, stage1: dict, *, hooks: list[dict] | None = None) -> dict | None:
    """Check the model's ``direction`` for shape and ids. ``None`` when there is none.

    Causality (who knows what, who is where) is checked later by ``cast_script``, once the world
    events are applied. ``dropped`` lists every rejected pick, for X-Ray.
    """
    if not isinstance(raw, dict):
        return None
    chars = _chars(pack)
    locations = state.get("locations") or {}
    scene_loc = _scene_loc(state, stage1)
    present = set(presence.co_located_npcs(pack, state, scene_loc))
    dropped: list[str] = []

    world: list[dict] = []
    seen: set[tuple[str, str]] = set()
    raw_world_events = raw.get("world_events")
    for item in (raw_world_events if isinstance(raw_world_events, list) else []):
        if len(world) >= pools.DIRECTOR_MAX_WORLD_CHANGES:
            break
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        if kind not in pools.WORLD_CHANGE_POOL:
            dropped.append(f"world: kind lạ '{kind}'")
            continue
        if kind == "happening":
            text = _clean(item.get("text"), pools.WORLD_CHANGE_POOL["happening"]["effects"]["max_chars"])
            if len(text) < 4:
                dropped.append("world: happening rỗng")
            else:
                world.append({"kind": kind, "text": text})
            continue
        raw_actor = item.get("actor")
        actor = _str_id(raw_actor)
        if not actor or actor not in chars:
            dropped.append(f"world: {kind} với actor lạ '{raw_actor}'")
            continue
        if (kind, actor) in seen:
            continue
        why = _clean(item.get("why"), WHY_MAX)
        ev: dict[str, Any] = {"kind": kind, "actor": actor, **({"why": why} if why else {})}
        if kind == "arrive":
            ent = (state.get("entities") or {}).get(actor) or {}
            if actor in present or ent.get("presence_mode") == "in_transit":
                dropped.append(f"world: arrive {actor} đang có mặt/đang trên đường")
                continue
        elif kind == "leave":
            if actor not in present:
                dropped.append(f"world: leave {actor} không có mặt")
                continue
            to = _str_id(item.get("to"))
            ev["to"] = to if to and to in locations and to != scene_loc else None
        elif kind == "move":
            raw_to = item.get("to")
            to = _str_id(raw_to)
            if not to or to not in locations or to == _loc_of(state, actor) or to == scene_loc:
                dropped.append(f"world: move {actor} tới nơi không hợp lệ '{raw_to}'")
                continue
            ev["to"] = to
        elif kind == "watch":
            here = _loc_of(state, actor)
            watched = [c for c in dict.fromkeys(_ids(item.get("watched")))
                       if (c == "user" or c in chars) and c != actor and here and _loc_of(state, c) == here]
            if not watched:
                dropped.append(f"world: watch {actor} không ai cùng chỗ để nhìn")
                continue
            ev["watched"] = watched
        elif kind == "mood":
            mood = str(item.get("mood") or "")
            if mood not in pools.MOOD_POOL:
                dropped.append(f"world: mood lạ '{mood}'")
                continue
            ev["mood"] = mood
        elif kind == "bond":
            toward = _str_id(item.get("toward")) or ("user" if item.get("toward") is None else None)
            axis = _str_id(item.get("axis"))
            direction = _str_id(item.get("dir"))
            if (
                not toward
                or (toward != "user" and toward not in chars)
                or toward == actor
                or not axis
                or axis not in pools.PSYCHOLOGY_AXES
                or direction not in ("up", "down")
            ):
                dropped.append(f"world: bond {actor} không hợp lệ")
                continue
            ev.update(toward=toward, axis=axis, dir=direction)
        world.append(ev)
        seen.add((kind, actor))

    steps: list[dict] = []
    hook_by_id = {h["id"]: h for h in (hooks or []) if isinstance(h, dict) and h.get("id")}
    hook_used = False
    raw_steps_val = raw.get("steps")
    raw_steps = [s for s in (raw_steps_val if isinstance(raw_steps_val, list) else []) if isinstance(s, dict)]
    raw_steps.sort(key=lambda s: s.get("step_id") if isinstance(s.get("step_id"), (int, float)) else 1e9)
    for item in raw_steps:
        if len(steps) >= pools.DIRECTOR_MAX_BEATS:
            break
        raw_actor = item.get("actor")
        actor = _str_id(raw_actor)
        if not actor or actor not in chars:
            dropped.append(f"bước: actor lạ '{raw_actor}'")
            continue
        loc = _str_id(item.get("location"))
        go = _str_id(item.get("then_go"))
        raw_action = item.get("action_type")
        action = _str_id(raw_action)
        if not action or action not in pools.STEP_ACTIONS:
            if raw_action is not None:
                dropped.append(f"bước {actor}: action_type lạ '{raw_action}', coi là react")
            action = "react"
        commit_id = _str_id(item.get("commitment"))
        # The commitment id is what names the task; a step of its owner that answers in place and carries
        # one is the owner doing it, whatever verb came with it (live Logic wrote 'reply' + commitment).
        owed = commitments.work_target(state, commit_id, actor) if commit_id else None
        if owed and action in WORK_ACTIONS:
            action = "work_on"
        elif action == "work_on":
            dropped.append(f"bước {actor}: work_on cho việc '{commit_id or item.get('commitment')}' không phải của {actor} hoặc không còn mở, coi là react")
            action, owed = "react", None
        else:
            owed = None
        via = _str_id(item.get("via"))
        mode = _str_id(item.get("mode"))
        go_valid = go if go and go in locations else None
        raw_hook = _str_id(item.get("hook"))
        hook_meta: dict[str, Any] = {}
        if raw_hook:
            h_obj = hook_by_id.get(raw_hook)
            if not h_obj or h_obj.get("actor") != actor or hook_used:
                dropped.append(f"bước {actor}: hook '{raw_hook}' không hợp lệ hoặc trùng lượt")
            else:
                hook_used = True
                hook_meta = {"hook": h_obj["id"], "hook_fact": h_obj["fact"], "hook_key": h_obj.get("key")}
        steps.append({
            "actor": actor,
            "location": loc if loc and loc in locations else _loc_of(state, actor),
            "via": via if via and via in pools.BEAT_VIA else "in_person",
            "targets": [t for t in dict.fromkeys(_ids(item.get("targets"))) if (t == "user" or t in chars) and t != actor],
            "mode": mode if mode and mode in pools.BEAT_MODES else "speak",
            "action_type": action,
            "then_go": go_valid,
            "with": [c for c in dict.fromkeys(_ids(item.get("with"))) if c in chars and c != actor] if go_valid else [],
            **({"commitment": owed["id"], "task": owed["task"]} if owed else {}),
            **hook_meta,
        })

    for ev in [w for w in world if w["kind"] == "bond"]:
        if not _bond_contact(pack, state, stage1, steps, ev["actor"], ev["toward"]):
            world.remove(ev)
            dropped.append(f"world: bond {ev['actor']}→{ev['toward']} không có tiếp xúc trong lượt")
    return {"world": world, "steps": steps, "dropped": dropped}


def _bond_contact(pack: dict, state: dict, stage1: dict, steps: list[dict], actor: str, toward: str) -> bool:
    """A bond moves only on contact this turn: ``actor`` heard or saw the player (toward the player),
    heard or saw something done to or said about ``toward``, or one of the two had a step reaching
    the other. Without it a bond would drift between people who never met in the turn."""
    for ev in stage1.get("events") or []:
        if not isinstance(ev, dict) or ev.get("delivery_state") == "inner_thought":
            continue
        if actor not in (ev.get("witnesses") or []) and actor not in (ev.get("observers") or []):
            continue
        if toward == "user" and ev.get("actor_id", "user") == "user":
            return True
        if toward != "user" and (
            toward in (ev.get("target_ids") or []) or _find_names(pack, str(ev.get("text") or ""), [toward])
        ):
            return True
    for s in steps:
        if s["actor"] == actor and toward in s["targets"]:
            return True
        if s["actor"] == toward and (
            actor in s["targets"] or (s["via"] == "in_person" and _loc_of(state, actor) == s["location"])
        ):
            return True
    return False


# --------------------------------------------------------------------------- world


def _scene_loc(state: dict, stage1: dict) -> str | None:
    return stage1.get("scene_location_id") or _loc_of(state, "user")


def _sync_channel(pack: dict, state: dict) -> None:
    ch = state.setdefault("active_channel", {"channel_type": "in_person", "participants": ["user"]})
    if ch.get("channel_type", "in_person") == "in_person":
        ch["participants"] = ["user"] + presence.co_located_npcs(pack, state, _loc_of(state, "user"))


def apply_world(pack: dict, state: dict, plan: dict, stage1: dict) -> dict:
    """Apply the plan's world events before Stage 2.

    An arrival, leave or move whose actor has a step elsewhere in the plan waits for it: it becomes
    that actor's last ``then_go``, so they answer the text where they are, then walk.

    Returns ``{"applied": [...], "arrived_now": [...], "happenings": [events]}``.
    """
    out: dict[str, Any] = {"applied": [], "arrived_now": [], "happenings": []}
    if not plan:
        return out
    entities = state.get("entities") or {}
    locations = state.get("locations") or {}
    edges = ((state.get("relationships") or {}).get("edges") or {})
    scene_loc = _scene_loc(state, stage1)
    clock = copy.deepcopy(state.get("clock") or {})
    duration = int(stage1.get("duration_minutes") or 0)
    arrive_spec = pools.WORLD_CHANGE_POOL["arrive"]["effects"]
    last_step = {s["actor"]: s for s in plan.get("steps") or []}

    for w in plan.get("world") or []:
        kind, actor = w["kind"], w.get("actor")
        if kind == "watch":
            presence.start_watching(state, actor, _loc_of(state, actor), w["watched"])
            out["applied"].append(dict(w))
        elif kind == "mood":
            ent = entities.get(actor)
            if isinstance(ent, dict) and ent.get("mood") != w["mood"]:
                out["applied"].append({**w, "before": ent.get("mood")})
                ent["mood"] = w["mood"]
        elif kind == "bond":
            edge = (edges.get(actor) or {}).get(w["toward"])
            if not isinstance(edge, dict):
                continue
            delta = int(pools.WORLD_CHANGE_POOL["bond"]["effects"]["step"]) * (1 if w["dir"] == "up" else -1)
            before = int(edge.get(w["axis"], 50))
            edge[w["axis"]] = max(0, min(100, before + delta))
            out["applied"].append({**w, "before": before, "after": edge[w["axis"]]})
        elif kind == "happening":
            witnesses = presence.present_entities_at(pack, state, scene_loc) if scene_loc else []
            ev = {
                "kind": "director_event", "actor_id": NARRATOR, "delivery_state": "public_room",
                "text": f"*{w['text']}*", "witnesses": list(dict.fromkeys(["user", *witnesses])), "observers": [],
                "location_id": scene_loc, "clock": copy.deepcopy(clock), "source": "director",
            }
            out["happenings"].append(ev)
            out["applied"].append(dict(w))
        elif kind in ("arrive", "leave", "move"):
            dest = scene_loc if kind == "arrive" else w.get("to")
            if kind == "arrive" and (not dest or dest not in locations):
                continue
            if dest:
                res_law = laws.check_location_access(pack, state, actor, dest, clock=clock)
                if res_law["blocked_by"]:
                    plan.setdefault("dropped", []).append(
                        f"world: {kind} {actor} → {dest} bị luật '{res_law['blocked_by']['label']}' chặn"
                    )
                    continue
                for rule in res_law["violations"]:
                    w_here = presence.present_entities_at(pack, state, dest)
                    laws.record_violation(
                        state, actor_id=actor, rule=rule, kind=rule["kind"], location_id=dest,
                        clock=clock, witnesses=[actor, *w_here], detail=f"world {kind} → {dest}",
                    )
            own = last_step.get(actor)
            if own and not own.get("then_go") and own["location"] != dest and dest:
                own["then_go"] = dest
                out["applied"].append({**w, "after_step": True})
                continue
            travel = spatial.travel_time(locations, _loc_of(state, actor), dest) if dest else None
            travel = int(arrive_spec["unknown_travel_min"]) if travel is None else max(1, int(travel))
            now = kind == "leave" or travel <= max(int(arrive_spec["arrive_now_max_min"]), duration)
            move = {
                "actor_id": actor,
                "transition": ("arrive_known" if now else "depart_in_transit") if dest else "depart_unspecified",
                "to_location_id": dest, "reason": w.get("why") or "", "source": "director",
            }
            _, applied, _ = location_tracker.apply_tracked_movements(pack, state, [move], clock=clock)
            if applied:
                if kind == "arrive" and now:
                    out["arrived_now"].append(actor)
                out["applied"].append({**w, "travel_min": travel, "now": now})
    if out["arrived_now"] or any(a["kind"] in ("leave", "move") and not a.get("after_step") for a in out["applied"]):
        _sync_channel(pack, state)
    return out


# --------------------------------------------------------------------------- steps


def _engine_step(state: dict, cid: str, stage1: dict, reason: str) -> dict:
    """A step the engine adds itself: the forced speaker or a direct addressee the plan left out."""
    loc = _loc_of(state, cid)
    user_loc = _loc_of(state, "user")
    last = next((ev for ev in reversed(stage1.get("events") or []) if cid in (ev.get("witnesses") or [])), {})
    remote = last.get("delivery_state")
    via = "in_person" if loc == user_loc and remote not in ("remote_dm", "voice_call", "video_call") else (
        "call" if remote in ("voice_call", "video_call", "speakerphone_call") else "text"
    )
    return {"actor": cid, "location": loc, "via": via, "targets": ["user"], "mode": "speak", "action_type": "reply",
            "then_go": None, "with": [], "engine": reason}


def _spoken_to(pack: dict, stage1: dict, reaction: dict) -> dict[str, bool]:
    """Who the player's message is addressed to -> whether it reached them in words (said or texted)."""
    chars = _chars(pack)
    out = {
        r["id"]: False for r in reaction.get("participant_roles") or []
        if isinstance(r, dict) and r.get("role") == "direct_addressee" and r.get("id") in chars
    }
    for ev in stage1.get("events") or []:
        if not isinstance(ev, dict) or ev.get("actor_id", "user") != "user" or ev.get("delivery_state") == "inner_thought":
            continue
        if not _has_words(ev.get("text")):
            continue
        heard = [c for c in ev.get("witnesses") or [] if c in chars]
        named = [c for c in heard if c in out or c in (ev.get("target_ids") or [])]
        out.update(dict.fromkeys(named or (heard if len(heard) == 1 else []), True))
    return out


def _let_them_answer(steps: list[dict], spoken_to: dict[str, bool], here: set[str]) -> list[dict]:
    """The first step of whoever the player spoke to may always have words. Answering, keeping quiet or
    walking off is the character's own choice (D0); a plan that says 'act' had the writer drop the
    answer it had already drafted. ``here`` = the characters at the player's side."""
    out, done = [], set()
    for s in steps:
        actor = s["actor"]
        if actor in spoken_to and actor not in done:
            done.add(actor)
            s = {**s, "mode": "speak"}
            to_player = "user" in s["targets"] or (not s["targets"] and actor in here)
            if spoken_to[actor] and to_player and s["action_type"] in ("react", "observe"):
                s.update(action_type="reply", targets=s["targets"] or ["user"])
        out.append(s)
    return out


def step_label(pack: dict, state: dict, step: dict) -> str:
    """The queue chip: who · where (or the channel) → what, e.g. 'Thảo Vy · gọi điện → truyền lệnh cho Hoàng Nhi'."""
    names = lambda ids: ", ".join(_short(pack, c) if c != "user" else _name(pack, c) for c in ids)  # noqa: E731
    spec = pools.STEP_ACTIONS.get(step.get("action_type") or "react") or pools.STEP_ACTIONS["react"]
    text = spec["label"]
    targets = [t for t in step.get("targets") or []]
    text = text.replace("{T}", names(targets) or "").replace("{W}", names(step.get("with") or targets) or "")
    text = text.replace("{G}", _loc_name(state, step.get("then_go")) if step.get("then_go") else "")
    text = text.replace("{K}", str(step.get("task") or "việc được nhờ"))
    text = _WS_RE.sub(" ", text).strip()
    if step.get("then_go") and "{G}" not in spec["label"]:
        text += f", rồi đi {_loc_name(state, step['then_go'])}"
    where = {"call": "gọi điện", "text": "nhắn tin"}.get(step.get("via")) or _loc_name(state, step.get("location"))
    if step.get("via") == "aside":
        where += " (riêng)"
    return f"{_short(pack, step['actor'])} · {where} → {text}"


def cast_script(pack: dict, state: dict, reaction: dict, plan: dict, stage1: dict, *,
                force: str | None = None, arrived_now: list[str] | None = None) -> dict:
    """Replay the steps against the world; the steps that can happen pick the speaker.

    Three engine rules stand above the plan: a forced speaker (quoted reply, /say) goes first, whoever
    the player addressed directly gets a step, and that step is never a silent one. Returns the (new)
    reaction; ``plan["steps"]`` keeps only the steps that passed, ``plan["dropped"]`` says why the
    others did not.
    """
    if not plan:
        return reaction
    chars = _chars(pack)
    pos = {cid: _loc_of(state, cid) for cid in chars}
    pos["user"] = _loc_of(state, "user")

    knows = set(reaction.get("eligible") or []) | set(arrived_now or [])
    knows |= {o for ev in stage1.get("events") or [] for o in ev.get("observers") or [] if o in chars}
    if force in chars:
        knows.add(force)

    steps = list(plan.get("steps") or [])
    if steps:
        planned = {s["actor"] for s in steps}
        addressed = [
            r["id"] for r in sorted(reaction.get("participant_roles") or [], key=lambda r: r.get("priority", 9))
            if r.get("role") == "direct_addressee" and r.get("id") in knows and r["id"] not in planned and r["id"] != force
        ]
        steps = [_engine_step(state, cid, stage1, "direct_addressee") for cid in addressed] + steps
    roles = reaction.get("participant_roles") or []
    has_direct_addressee = any(isinstance(r, dict) and r.get("role") == "direct_addressee" for r in roles)
    if len(steps) >= 2 and force not in chars and not has_direct_addressee:
        priority_targets = [
            r["id"] for r in sorted(roles, key=lambda r: r.get("priority", 9))
            if isinstance(r, dict) and r.get("role") == "action_target" and r.get("id") in knows
        ]
        if not priority_targets:
            spoken_evs = [
                ev for ev in (stage1.get("events") or [])
                if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought"
            ]
            if spoken_evs and all(
                ev.get("delivery_state") == "public_room" and ev.get("actor_id") in (None, "user")
                for ev in spoken_evs
            ):
                u_text = "\n".join(str(ev.get("text") or "") for ev in spoken_evs)
                present_here = [c for c in presence.co_located_npcs(pack, state, _scene_loc(state, stage1)) if c in knows]
                named_here = _find_names(pack, u_text, present_here)
                if len(named_here) == 1:
                    priority_targets = named_here
        if (
            priority_targets
            and steps[0]["actor"] not in priority_targets
            and steps[0].get("via") == "in_person"
            and steps[0].get("action_type") in ("reply", "react")
            and not steps[0].get("commitment")
            and (not steps[0].get("targets") or steps[0].get("targets") == ["user"])
        ):
            promote_idx = next(
                (
                    i for i in range(1, len(steps))
                    if steps[i]["actor"] in priority_targets
                    and steps[i].get("via") == "in_person"
                    and steps[i].get("location") == steps[0].get("location")
                    and steps[i].get("action_type") in ("reply", "react")
                ),
                None,
            )
            if promote_idx is not None:
                steps.insert(0, steps.pop(promote_idx))
    if force in chars and (not steps or steps[0]["actor"] != force):
        own = next((i for i, s in enumerate(steps) if s["actor"] == force), None)
        steps = ([steps.pop(own)] if own is not None else [_engine_step(state, force, stage1, "forced")]) + steps
    spoken_to = _spoken_to(pack, stage1, reaction)
    if force in chars:
        spoken_to.setdefault(force, False)
    steps = _let_them_answer(steps, spoken_to, {c for c in chars if pos[c] and pos[c] == pos["user"]})

    plan["knows"] = sorted(knows)
    kept, _ = _replay(pack, state, steps, knows, force=force, limit=pools.DIRECTOR_MAX_BEATS,
                      dropped=plan.setdefault("dropped", []))
    for i, s in enumerate(kept):
        s["step_id"] = i + 1
        s["label"] = step_label(pack, state, s)
    plan["steps"] = kept
    if not kept:
        return reaction

    out = dict(reaction)
    first = kept[0]["actor"]
    out.update({"speaker": first, "action": "reply", "reason": "forced" if first == force else "director",
                "queue": [], "deferred_audience": [], "collective_all": False})
    upcoming = {s["actor"] for s in kept[1:]}
    debug = []
    for row in reaction.get("candidates_debug") or []:
        new = dict(row)
        if row.get("id") == first:
            new["status"] = "selected"
        elif row.get("id") in upcoming:
            new["status"] = "queued"
        elif row.get("status") in ("selected", "queued"):
            new["status"] = "skipped"
        if row.get("id") in upcoming or (row.get("id") == first and first != force):
            new["reason"] = "đạo diễn"
        debug.append(new)
    out["candidates_debug"] = debug
    return out


def _replay(pack: dict, state: dict, steps: list[dict], knows: set[str], *, force: str | None = None,
            limit: int | None = None, first_no: int = 1, dropped: list[str] | None = None) -> tuple[list[dict], set[str]]:
    """Play ``steps`` forward against the world as it stands and keep the ones that can happen.

    ``knows`` = who has the news before the first of them. It spreads step by step: everyone at the
    place hears a face-to-face step, only the targets hear an aside, a call or a text. Someone acting
    on news that never reached them, someone in two places, a walk too long for one step, a blocked
    place or channel: dropped, with the reason in ``dropped``. Used before anyone speaks
    (``cast_script``) and again after every written step (``after_step``). Returns ``(kept, knows)``."""
    chars = _chars(pack)
    muted = _muted(state)
    locations = state.get("locations") or {}
    pos = {cid: _loc_of(state, cid) for cid in chars}
    pos["user"] = _loc_of(state, "user")
    in_transit = {cid for cid, e in (state.get("entities") or {}).items() if (e or {}).get("presence_mode") == "in_transit"}
    now_max = int(pools.WORLD_CHANGE_POOL["arrive"]["effects"]["arrive_now_max_min"])
    knows = set(knows)
    dropped = dropped if dropped is not None else []

    def far(a: str | None, b: str | None) -> bool:
        """A walk longer than a scene step: whoever starts it is on the road, not there yet."""
        if a == b:
            return False
        travel = spatial.travel_time(locations, a, b)
        return travel is None or travel > now_max

    kept: list[dict] = []
    for s in steps:
        if limit is not None and len(kept) >= limit:
            break
        actor, loc = s["actor"], s["location"]
        why = None
        if actor in muted and actor != force:
            why = "bị /mute"
        elif _is_departed(state, actor):
            why = "đã rời khỏi thế giới"
        elif actor not in knows:
            why = "chưa nhận được tin"
        elif loc not in locations:
            why = "không rõ ở đâu"
        elif actor in in_transit:
            why = "đang trên đường"
        elif far(pos.get(actor), loc):
            why = f"còn xa {_loc_name(state, loc)}, chưa tới kịp"
        elif pos.get(actor) != loc:
            res_loc = laws.check_location_access(pack, state, actor, loc)
            if res_loc["blocked_by"]:
                why = f"bị luật '{res_loc['blocked_by']['label']}' chặn"
        if why is None and s["via"] in FACE:
            away = {pos.get(t) for t in s["targets"] if pos.get(t) != loc}
            if len(away) == 1 and None not in away and not far(pos.get(actor), next(iter(away))):
                cand_loc = next(iter(away))
                if not laws.check_location_access(pack, state, actor, cand_loc)["blocked_by"]:
                    # Face to face with someone a few steps away (in the cell, not the corridor): walk there.
                    loc = cand_loc
                    s = {**s, "location": loc}
            here = {c for c, at in pos.items() if at == loc}
            if any(t not in here for t in s["targets"]):
                s = {**s, "targets": [t for t in s["targets"] if t in here]}
        if why is None and s["via"] in ("call", "text"):
            res_ch = laws.check_channel_access(pack, state, actor, laws.via_to_delivery(s["via"]), loc)
            if res_ch["blocked_by"]:
                why = f"kênh bị cấm theo luật '{res_ch['blocked_by']['label']}'"
        if why is None and s["via"] not in FACE and not s["targets"]:
            why = "gọi/nhắn mà không có người nhận"
        if why is None and s["via"] == "aside" and not s["targets"]:
            s = {**s, "via": "in_person"}  # nobody to take aside: it is said out loud
        if why:
            dropped.append(f"bước {first_no + len(kept)}: {actor} @ {loc}: {why}")
            continue
        pos[actor] = loc
        if s["via"] == "in_person":  # aside, call, text: only the targets hear it
            knows |= {c for c, at in pos.items() if at == loc and c in chars}
        else:
            knows |= {t for t in s["targets"] if t in chars}
        if s.get("then_go"):
            res_go = laws.check_location_access(pack, state, actor, s["then_go"])
            if res_go["blocked_by"]:
                dropped.append(
                    f"bước {first_no + len(kept)}: {actor} then_go {s['then_go']}: bị luật '{res_go['blocked_by']['label']}' chặn"
                )
                s = {**s, "then_go": None, "with": []}
            else:
                kept_with = [
                    c for c in s.get("with") or []
                    if pos.get(c) == loc and c not in in_transit
                    and not laws.check_location_access(pack, state, c, s["then_go"])["blocked_by"]
                ]
                s = {**s, "with": kept_with}
                gone = far(loc, s["then_go"])
                for c in [actor, *s["with"]]:
                    pos[c] = s["then_go"]
                    if gone:
                        in_transit.add(c)
        kept.append(s)
    return kept, knows


# --------------------------------------------------------------------------- script queue


def store(state: dict, plan: dict) -> dict | None:
    """Make the steps the session's ``script_queue``; step 0 plays now and is returned."""
    steps = copy.deepcopy(plan.get("steps") or [])
    if not steps:
        return None
    state["script_queue"] = {"id": uuid.uuid4().hex[:12], "steps": steps, "cursor": 1, "status": "running",
                             "knows": list(plan.get("knows") or [])}
    return dict(steps[0], index=0)


def queue_of(state: dict) -> dict | None:
    """The live script queue (running or paused, steps left), else ``None``."""
    q = state.get("script_queue")
    if not isinstance(q, dict) or q.get("status") not in QUEUE_LIVE:
        return None
    if int(q.get("cursor") or 0) >= len(q.get("steps") or []):
        return None
    return q


def waiting_actor(state: dict) -> str | None:
    """Who plays the step a live script is waiting on: a Continue press plays it before anything else."""
    q = queue_of(state)
    return q["steps"][int(q["cursor"])].get("actor") if q else None


def take_step(state: dict, cid: str | None) -> dict | None:
    """The next step of the queue if it belongs to ``cid``; the cursor moves past it."""
    q = queue_of(state)
    if not q or not cid:
        return None
    cur = int(q["cursor"])
    if q["steps"][cur].get("actor") != cid:
        return None
    q["cursor"] = cur + 1
    q["status"] = "running"
    return dict(q["steps"][cur], index=cur)


def next_step(state: dict) -> dict | None:
    """After a committed step: the step that plays next (muted actors are skipped), or ``None``
    when the queue is done."""
    q = state.get("script_queue")
    if not isinstance(q, dict) or q.get("status") not in QUEUE_LIVE:
        return None
    muted = _muted(state)
    steps = q.get("steps") or []
    cur = int(q.get("cursor") or 0)
    while cur < len(steps) and steps[cur].get("actor") in muted:
        cur += 1
    q["cursor"] = cur
    if cur >= len(steps):
        q["status"] = "done"
        return None
    return dict(steps[cur], index=cur)


def queue_event(state: dict, *, active: int | None = None) -> dict | None:
    """The ``queue_state`` SSE event: the steps not yet committed (the active one first) and the status."""
    q = state.get("script_queue")
    if not isinstance(q, dict) or not q.get("steps"):
        return None
    start = active if active is not None else int(q.get("cursor") or 0)
    left = [{"index": i, "actor": s["actor"], "label": s.get("label") or s["actor"]}
            for i, s in enumerate(q["steps"]) if i >= start]
    status = q.get("status") if left else "done"
    return {"type": "queue_state", "id": q.get("id"), "status": status, "active_step": active, "steps": left}


def enter_step(pack: dict, state: dict, step: dict | None) -> list[dict]:
    """Before the writer: an actor whose step happens somewhere else walks there first."""
    if not step or _loc_of(state, step["actor"]) == step["location"]:
        return []
    move = {"actor_id": step["actor"], "transition": "arrive_known", "to_location_id": step["location"],
            "reason": "", "source": "director"}
    _, applied, _ = location_tracker.apply_tracked_movements(pack, state, [move], clock=state.get("clock"))
    if applied:
        _sync_channel(pack, state)
    return applied


# --------------------------------------------------------------------------- side scenes
# A side scene is a private group of characters, without the player, at one place: two people who
# took each other aside. It lives next to the player's own frame instead of replacing it.

live_side_scenes = presence.live_side_scenes


def settle_side_scene(state: dict, step: dict | None) -> None:
    """A face-to-face step between people already in a side scene stays private (the model may forget)."""
    if not step or step.get("via") != "in_person" or not step.get("targets") or "user" in step["targets"]:
        return
    group = {step["actor"], *step["targets"]}
    for sc in live_side_scenes(state):
        if sc["location_id"] == step["location"] and group <= set(sc["participants"]):
            step["via"] = "aside"
            return


def update_side_scenes(state: dict, step: dict | None, events: list[dict] | None = None) -> None:
    """After a step: an aside without the player opens (or keeps) a side scene; a participant turning
    to someone outside it, out loud, ends it; scenes whose people left are dropped.

    ``events`` = the reply as the engine read it from the prose. With no step, or a face-to-face one,
    they decide too: a word in private between characters opens (or keeps) their scene, so the answer
    to it goes back to them instead of to the player."""
    scenes = live_side_scenes(state)
    if step:
        actor = step["actor"]
        if step.get("via") == "aside" and step.get("targets") and "user" not in step["targets"]:
            group = [actor, *step["targets"]]
            scenes = [s for s in scenes if not set(s["participants"]) & set(group)]
            scenes.append({"participants": list(dict.fromkeys(group)), "location_id": step["location"], "state_id": "subgroup_aside"})
        elif step.get("via") in ("in_person", "aside") and step.get("mode") == "speak":
            scenes = [s for s in scenes if actor not in s["participants"]]
    if not step or step.get("via") == "in_person":
        for ev in events or []:
            actor, ds = ev.get("actor_id"), ev.get("delivery_state")
            to = [t for t in ev.get("target_ids") or [] if t != actor]
            if ds in ("private_whisper", "subgroup_aside") and to and "user" not in to:
                group = list(dict.fromkeys([actor, *to]))
                scenes = [s for s in scenes if not set(s["participants"]) & set(group)]
                scenes.append({"participants": group, "location_id": ev.get("location_id"), "state_id": "subgroup_aside"})
            elif ds != "inner_thought" and ("user" in to or (ds == "public_room" and _QUOTED_RE.search(str(ev.get("text") or "")))):
                scenes = [s for s in scenes if actor not in s["participants"]]
    if scenes:
        state["side_scenes"] = scenes
    else:
        state.pop("side_scenes", None)


def watch_step(pack: dict, state: dict, step: dict | None) -> bool:
    """Someone outside a watchable private frame (two people alone on the rocks) observing or reacting
    to it from the same place is secretly watching: from now on they see and hear the frame, its two
    people don't know they are there, and the frame stays as it is. Marks the step ``watch``."""
    if not step or step.get("via") != "in_person" or step.get("mode") == "speak":
        return False
    if step.get("action_type") not in pools.WATCH_ACTIONS:
        return False
    frame = continuity.get_active_frame(pack, state)
    spec = pools.INTERACTION_STATE_POOL.get(frame.get("state_id") or "") or {}
    watched = [c for c in frame.get("participants") or [] if c != step["actor"]]
    if not spec.get("watchable") or step["actor"] in (frame.get("participants") or []):
        return False
    if frame.get("location_id") != step["location"] or not watched:
        return False
    presence.start_watching(state, step["actor"], step["location"], watched)
    step["watch"] = True
    return True


def exit_step(pack: dict, state: dict, step: dict | None, *, already_moved: list[dict] | None = None,
              stayed: bool = False) -> list[dict]:
    """At commit: the step's ``then_go`` (with companions), unless the reply already moved the actor or
    showed them staying (``stayed``): the player read the prose, so a move it did not show is not made."""
    if not step or not step.get("then_go") or stayed:
        return []
    if any(m.get("actor_id") == step["actor"] for m in already_moved or []):
        return []
    locations = state.get("locations") or {}
    now_max = int(pools.WORLD_CHANGE_POOL["arrive"]["effects"]["arrive_now_max_min"])
    moves = []
    for cid in [step["actor"], *(step.get("with") or [])]:
        if _loc_of(state, cid) == step["then_go"]:
            continue
        travel = spatial.travel_time(locations, _loc_of(state, cid), step["then_go"])
        moves.append({"actor_id": cid, "to_location_id": step["then_go"], "reason": "", "source": "director",
                      "transition": "arrive_known" if travel is not None and travel <= now_max else "depart_in_transit"})
    if not moves:
        return []
    _, applied, _ = location_tracker.apply_tracked_movements(pack, state, moves, clock=state.get("clock"))
    if applied:
        _sync_channel(pack, state)
    return applied


_SENT_VIA = {"remote_dm": "text", "voice_call": "call"}


def after_step(pack: dict, state: dict, step: dict | None, *, speaker: str, events: list[dict] | None,
               position: str | None = None, turn_id: Any = None, text: str = "") -> dict:
    """After a step is written, the steps left are checked against what it really did.

    The director planned them before anyone spoke. Now whoever heard the reply knows; a character who
    did not go along (``position`` in ``appraisal.HOLDS_BACK``, settled before the writer wrote) takes no
    more steps in this script; a call or a text the reply already made is not made again, and the answer
    comes back the way it went. Then the steps left replay against the world as it is now, the same way
    they did before anyone spoke, so a step that hung on a dropped one goes with it.
    Returns what changed (``dropped``, ``changed``), for the X-Ray."""
    q = queue_of(state)
    if not q or not isinstance(step, dict) or step.get("actor") != speaker or not isinstance(q.get("knows"), list):
        return {}
    chars = _chars(pack)
    cur = int(q["cursor"])
    rest = [dict(s) for s in q["steps"][cur:]]
    dropped: list[str] = []
    changed: list[str] = []
    said = [ev for ev in events or [] if isinstance(ev, dict) and ev.get("delivery_state") != "inner_thought"]
    heard = set(q["knows"]) | {speaker} | {w for ev in said for w in ev.get("witnesses") or [] if w in chars}

    if position in appraisal.HOLDS_BACK:
        why = appraisal.POSITION_WORDS[position]
        dropped += [f"{s.get('label') or s['actor']}: bỏ, vì {_short(pack, speaker)} {why}" for s in rest if s["actor"] == speaker]
        rest = [s for s in rest if s["actor"] != speaker]

    sent = {t: _SENT_VIA[ev["delivery_state"]] for ev in said if ev.get("actor_id") == speaker
            and ev.get("delivery_state") in _SENT_VIA for t in ev.get("target_ids") or [] if t in chars}
    if sent:
        out = []
        for s in rest:
            targets = s.get("targets") or []
            if (s["actor"] == speaker and s.get("via") in ("call", "text") and targets and not s.get("then_go")
                    and all(t in sent for t in targets)):
                if s.get("action_type") == "relay_order":  # the order went out with that message
                    commitments.on_step_commit(state, s, speaker, turn_id=turn_id, text=text)
                done = "nhắn" if sent[targets[0]] == "text" else "gọi"
                dropped.append(f"{s.get('label') or s['actor']}: bỏ, vì {_short(pack, speaker)} đã {done} ngay trong lời vừa viết")
                continue
            back = sent.get(s["actor"])
            if back and s.get("via") in ("call", "text") and back != s["via"] and targets == [speaker]:
                s = {**s, "via": back}
                changed.append(f"{_short(pack, s['actor'])} đáp {_short(pack, speaker)} bằng "
                               + ("tin nhắn" if back == "text" else "điện thoại") + ", theo cách vừa được liên lạc")
            out.append(s)
        rest = out

    kept, _ = _replay(pack, state, rest, heard, first_no=cur + 1, dropped=dropped)
    for i, s in enumerate(kept, start=cur):
        s["step_id"] = i + 1
        s["label"] = step_label(pack, state, s)
    q["steps"] = q["steps"][:cur] + kept
    q["knows"] = sorted(heard)
    return {k: v for k, v in (("dropped", dropped), ("changed", changed)) if v}


def step_events(pack: dict, state: dict, speaker: str, text: str, step: dict | None, *, clock: dict | None = None) -> list[dict] | None:
    """A call or a text step is delivered by the engine, not guessed from the prose: the other end
    gets it; people beside the actor hear their side of a call, or only see them typing a text.
    ``None`` for face-to-face steps."""
    if step and step.get("watch") and step.get("actor") == speaker:
        # Secretly watching a private frame: only the watcher (and the player, who reads it) knows.
        return [{
            "actor_id": speaker, "kind": "action", "delivery_state": "public_room",
            "text": str(text or "").strip(), "location_id": _loc_of(state, speaker),
            "sub_zone": ((state.get("entities") or {}).get(speaker) or {}).get("sub_zone", "main_area"),
            "clock": copy.deepcopy(clock or state.get("clock") or {}),
            "witnesses": [speaker, "user"], "observers": [], "source": "director",
        }]
    if not step or step.get("via") not in VIA_STATE or step.get("actor") != speaker:
        return None
    state_id = VIA_STATE[step["via"]]
    loc = _loc_of(state, speaker)
    beside = [c for c in presence.present_entities_at(pack, state, loc) if c != speaker]
    spec = pools.INTERACTION_STATE_POOL.get(state_id) or {}
    to = list(step.get("targets") or [])
    return [projection.describe_texting(pack, {
        "actor_id": speaker, "kind": spec.get("legacy_kind") or "dialogue", "delivery_state": state_id,
        "text": str(text or "").strip(), "location_id": loc,
        "sub_zone": ((state.get("entities") or {}).get(speaker) or {}).get("sub_zone", "main_area"),
        "clock": copy.deepcopy(clock or state.get("clock") or {}),
        # A call: people beside hear the actor's side. An aside or a text: only the targets get it.
        "witnesses": list(dict.fromkeys([speaker, *to, *(beside if step["via"] == "call" else [])])),
        "observers": [] if step["via"] == "call" else [c for c in beside if c not in to],
        "target_ids": to, **({"target_id": to[0]} if len(to) == 1 else {}), "source": "director",
    })]


def writer_note(
    pack: dict, state: dict, speaker: str | None, step: dict | None, happenings: list[dict] | None = None,
    *, after: str | None = None, law_blocks: list[dict] | None = None,
) -> str:
    """What the writer needs to stage the step: where, which channel, the mechanical task, where to
    go after. Never an attitude: agreeing or refusing, and how, stays with the character.

    ``after`` = the character who spoke just before, in the same chain. A step carries no content of
    its own, so the second speaker of a chain used to get the first one's task again ("đáp lại Nem")
    and either answered the player's line a second time or echoed what was just said."""
    lines: list[str] = []
    for blk in law_blocks or []:
        if not isinstance(blk, dict):
            continue
        lbl = str(blk.get("label") or blk.get("rule_id") or "luật thế giới")
        if blk.get("kind") == "channel":
            lines.append(
                f"Luật thế giới đang chặn kênh liên lạc ({lbl}): không thể gọi/nhắn tin lúc này, phản ứng theo thực tế bị chặn"
            )
        elif blk.get("kind") == "location":
            lines.append(
                f"Luật thế giới đang chặn lối vào {_loc_name(state, blk.get('target'))} ({lbl}): không qua được"
            )
    for ev in happenings or []:
        if speaker in (ev.get("witnesses") or []):
            lines.append(f"Vừa xảy ra quanh đó: {str(ev.get('text') or '').strip('*')}")
    place = step["location"] if step else camera.current(state)
    if place and place != _loc_of(state, "user") and (step or _loc_of(state, speaker or "") == place):
        lines.append(f"Cảnh ở {_loc_name(state, place)}; người chơi không có mặt, không nghe thấy cảnh này.")
    if step:
        who = _name(pack, speaker)
        names = lambda ids: ", ".join(_name(pack, t) for t in ids)  # noqa: E731
        targets = list(step.get("targets") or [])
        if step["via"] == "call":
            lines.append(f"{who} đang nói chuyện điện thoại với {names(targets)}: chỉ viết phía {who}, người kia ở đầu dây bên kia.")
        elif step["via"] == "text":
            lines.append(f"{who} nhắn tin cho {names(targets)}: viết hành động gõ tin và nội dung tin nhắn.")
        elif step["via"] == "aside":
            lines.append(f"{who} nói riêng với {names(targets)} (kéo ra góc, ghé tai): người xung quanh không nghe được nội dung.")
        task = step.get("task_line") or (pools.STEP_ACTIONS.get(step.get("action_type") or "react") or pools.STEP_ACTIONS["react"])["writer"]
        task = task.replace("{T}", names(targets) or "người liên quan").replace("{W}", names(step.get("with") or targets) or "người đi cùng")
        task = task.replace("{G}", _loc_name(state, step.get("then_go")) or "nơi khác")
        task = task.replace("{K}", str(step.get("task") or "việc được nhờ"))
        lines.append(f"Việc của nhịp này: {who} {task}.")
        if step.get("hook_fact"):
            lines.append(f"Bối cảnh thúc đẩy nhịp này: {step['hook_fact']}")
        if step.get("mode") == "act":
            lines.append(
                "Nhịp này chỉ hành động, không nói thành lời: không có câu thoại nào trong ngoặc kép."
                if step.get("action_type") == "observe" or step.get("watch") else
                f"Nhịp này nghiêng về hành động, {who} chỉ nói khi thật sự có điều cần nói."
            )
        if step.get("then_go") and step.get("action_type") not in ("escort", "depart"):
            along = names(step.get("with") or [])
            lines.append(f"Kết nhịp: rời đi tới {_loc_name(state, step['then_go'])}{f' cùng {along}' if along else ''}.")
        lines.append(f"Thái độ, lời lẽ và việc đồng ý hay không do {who} tự quyết theo tính cách và hoàn cảnh.")
    if after and after != speaker and speaker in (pack.get("characters") or {}):
        who, prev = _name(pack, speaker), _name(pack, after)
        lines.append(
            f"{prev} vừa lên tiếng ngay trước: điều {prev} đã đáp thì {who} không đáp lại lần nữa, không nhắc lại "
            f"hay nói theo ý {prev}; {who} góp phần của riêng mình (việc đang làm, điều muốn, điều để ý thấy, "
            f"kể cả phản ứng với chính {prev}), nối tiếp từ chỗ cuộc nói chuyện đang tới"
        )
    return " ".join(line if line.endswith((".", "!", "?", "…")) else line + "." for line in lines)


def merge_notes(*notes: str | None) -> str:
    return "\n- ".join(n.strip() for n in notes if n and n.strip())[:900]


def public_meta(plan: dict | None, world_result: dict | None) -> dict | None:
    """What X-Ray shows: the steps that passed, the world events applied, what was dropped."""
    if not plan:
        return None
    return {
        "world": plan.get("world") or [],
        "steps": plan.get("steps") or [],
        "applied": (world_result or {}).get("applied") or [],
        "dropped": plan.get("dropped") or [],
    }

"""Every fixed system prompt the engine sends, assembled the way the engine assembles it, for the Prompt Studio.

Each entry is built by the same function the engine calls, from the registry with the owner's edits laid
over it, so what the Studio shows is what the model receives. The Writer's prompt and the Decision
questions change every turn with the scene; Turn X-Ray shows those as they were sent.
"""
from rplab.domains import relocate
from rplab.epistemic import atoms, scenes
from rplab.pipeline import npc_adapt, offscreen, stage1_logic
from rplab.storage import prompts

JSON_TAIL = "common.json_only"
_VIA_LOGIC = "Gửi qua đường gọi JSON nên có đuôi «chỉ trả JSON» ở cuối."


def _json_call(text):
    """What ``decisions.extract_json`` sends as the system message."""
    return text + "\n" + prompts.get_text(JSON_TAIL)


def _uses(*roots):
    out = []
    for root in roots:
        out += [k for k in prompts.parts(root) if k not in out]
    return out


def _entry(entry_id, group, title, note, text, roots):
    return {"id": entry_id, "group": group, "title": title, "note": note, "text": text, "uses": _uses(*roots)}


def assembled():
    """The system prompt of each fixed AI role, in Studio group order."""
    logic_note = "Logic chạy mỗi lượt người chơi. " + _VIA_LOGIC
    creator_note = "Khi tab Soạn dùng model Logic thì có thêm đuôi «chỉ trả JSON»; dùng Writer thì gửi đúng như dưới."
    out = [
        _entry("logic_director", "logic", "Logic kiêm đạo diễn (mặc định)",
               logic_note + " Đây là bản chạy khi Đạo diễn bật và có kịch bản nhịp (mặc định).",
               _json_call(stage1_logic.system_prompt(direct=True, script=True)),
               ("logic.frame", "logic.director_role", "logic.director_frame", JSON_TAIL)),
        _entry("logic_world", "logic", "Logic kiêm đạo diễn, chỉ thế giới",
               logic_note + " Bản chạy khi tắt kịch bản nhịp: đạo diễn chỉ đổi thế giới, không xếp lượt nói.",
               _json_call(stage1_logic.system_prompt(direct=True, script=False)),
               ("logic.frame", "logic.director_role", "logic.world_frame", JSON_TAIL)),
        _entry("logic_plain", "logic", "Logic không đạo diễn",
               logic_note + " Bản chạy khi tắt Đạo diễn trong cài đặt.",
               _json_call(stage1_logic.system_prompt()),
               ("logic.frame", JSON_TAIL)),
        _entry("atoms", "memory", "Tách ký ức", "Chạy nền sau mỗi câu đáp. " + _VIA_LOGIC,
               _json_call(atoms.atomize_system_prompt()), ("memory.atoms_frame", JSON_TAIL)),
        _entry("summary", "memory", "Tóm tắt cảnh", "Chạy khi một cảnh khép lại. " + _VIA_LOGIC,
               _json_call(scenes.summary_system_prompt()), ("memory.summary_frame", JSON_TAIL)),
        _entry("offscreen", "world", "Đời sống ngoài màn hình", "Chạy nền mỗi giờ trong truyện, một lần cho mọi người đang vắng mặt. " + _VIA_LOGIC,
               _json_call(offscreen.system_prompt()), ("world.offscreen_frame", JSON_TAIL)),
        _entry("adapt", "world", "Thích nghi nhân vật mới", "Chạy khi thêm nhân vật vào phiên đang chơi. " + _VIA_LOGIC,
               _json_call(npc_adapt.adapt_system_prompt()), ("world.adapt_frame", JSON_TAIL)),
        _entry("relocate", "world", "Sửa bản đồ", "Nút sửa bản đồ của người chơi, không thuộc lượt chơi. " + _VIA_LOGIC,
               _json_call(relocate.system_prompt()), ("world.relocate_frame", JSON_TAIL)),
        _entry("bootstrap", "world", "Quan hệ và xưng hô ban đầu", "Chạy khi nạp thế giới (tự tạo quan hệ) và khi bấm làm mới quan hệ. " + _VIA_LOGIC,
               _json_call(prompts.get_text("commands.bootstrap_rel_sys")), ("commands.bootstrap_rel_sys", JSON_TAIL)),
    ]
    for key, title in (
        ("creator.draft_char", "Tạo nhân vật"),
        ("creator.draft_world", "Dựng thế giới"),
        ("creator.voice_samples", "Viết câu mẫu"),
        ("creator.fix_issues", "Sửa lỗi theo Engine Verify"),
        ("creator.convert_st", "Chuyển card SillyTavern"),
        ("creator.schedule", "Gợi ý lịch sinh hoạt"),
    ):
        out.append(_entry(key.split(".", 1)[1], "creator", title, creator_note, prompts.compose(key), (key,)))
    return out

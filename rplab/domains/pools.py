"""Declarative catalogs (State Pools) for all 6 dynamic quantitative domains in RP Lab V3."""

from __future__ import annotations

import hashlib
import json
from typing import Any

# -----------------------------------------------------------------------------
# Domain 1: Time & Action Duration Pool ([min, max] bounded quantitative groups)
# -----------------------------------------------------------------------------
ACTION_DURATION_POOL: dict[str, dict] = {
    "micro_beat": {
        "id": "micro_beat",
        "label": "Nhịp tức thời (0–1 phút)",
        "description": (
            "Hành động hoặc câu nói ngắn diễn ra ngay lập tức: liếc mắt, gật đầu, "
            "thì thầm một câu, ra hiệu kín, gửi một tin nhắn ngắn. "
            "Immediate micro-beat, glance, single whisper, quick text message."
        ),
        "min_min": 0,
        "max_min": 1,
        "default_min": 1,
        "interruptible": True,
        "tags": ["instant", "micro", "whisper", "glance", "text", "thi_tham"],
    },
    "dialogue_turn": {
        "id": "dialogue_turn",
        "label": "Trao đổi ngắn tại chỗ (1–4 phút)",
        "description": (
            "Trò chuyện qua lại vài câu bình thường, hỏi đáp ngắn trong phòng hoặc trên điện thoại. "
            "Short back-and-forth conversation, casual dialogue exchange."
        ),
        "min_min": 1,
        "max_min": 4,
        "default_min": 2,
        "interruptible": True,
        "tags": ["dialogue", "chat", "talk", "hoi_dap", "noi_chuyen"],
    },
    "deep_talk": {
        "id": "deep_talk",
        "label": "Tâm sự / tranh luận kỹ (5–15 phút)",
        "description": (
            "Nói chuyện riêng kéo dài, tâm sự bí mật, giải thích bài, tranh luận hoặc hỏi cung kỹ. "
            "Deep conversation, private heart-to-heart, detailed explanation or debate."
        ),
        "min_min": 5,
        "max_min": 15,
        "default_min": 8,
        "interruptible": True,
        "tags": ["deep", "tam_su", "tranh_luan", "giai_thich", "confide", "argue"],
    },
    "quick_errand": {
        "id": "quick_errand",
        "label": "Việc vặt nhanh (4–12 phút)",
        "description": (
            "Đi mua nước căn tin, đi vệ sinh, in tài liệu gần, soạn đồ đạc hoặc kiểm tra thiết bị. "
            "Quick errand, buying drinks, restroom break, printing nearby, packing."
        ),
        "min_min": 4,
        "max_min": 12,
        "default_min": 6,
        "interruptible": True,
        "tags": ["errand", "mua_nuoc", "ve_sinh", "in_an", "can_tin", "drink"],
    },
    "transit_step": {
        "id": "transit_step",
        "label": "Di chuyển giữa địa điểm (theo cây/đồ thị)",
        "description": (
            "Đi bộ hoặc chạy xe từ địa điểm này sang địa điểm khác; thời lượng tính theo đồ thị địa điểm. "
            "Walking, commuting, moving between locations on the spatial graph."
        ),
        "min_min": 1,
        "max_min": 180,
        "default_min": None,
        "interruptible": True,
        "tags": ["move", "transit", "walk", "di_chuyen", "di_bo", "travel"],
    },
    "meal_break": {
        "id": "meal_break",
        "label": "Ăn uống / cà phê (15–60 phút)",
        "description": (
            "Ngồi uống cà phê, ăn vặt, ăn trưa hoặc ăn tối cùng nhau hoặc một mình. "
            "Coffee break, snack, lunch, dinner, cafe hangout."
        ),
        "min_min": 15,
        "max_min": 60,
        "default_min": 30,
        "interruptible": True,
        "tags": ["eat", "meal", "coffee", "cafe", "an_uong", "ca_phe"],
    },
    "work_study_block": {
        "id": "work_study_block",
        "label": "Học nhóm / làm việc / chơi game (25–120 phút)",
        "description": (
            "Làm đồ án, viết báo cáo, sửa slide, ôn bài hoặc chơi một trận game tập trung. "
            "Study session, group project work, coding, repairing slides, gaming match."
        ),
        "min_min": 25,
        "max_min": 120,
        "default_min": 45,
        "interruptible": True,
        "tags": ["study", "work", "project", "game", "hoc_nhom", "do_an", "lam_bai"],
    },
    "event_session": {
        "id": "event_session",
        "label": "Buổi sự kiện / xem phim / tiết học (60–180 phút)",
        "description": (
            "Xem một bộ phim rạp, tham dự một buổi học hoặc buổi họp kéo dài. "
            "Movie screening, class lecture, formal meeting, extended event."
        ),
        "min_min": 60,
        "max_min": 180,
        "default_min": 100,
        "interruptible": False,
        "tags": ["movie", "class", "lecture", "xem_phim", "tiet_hoc", "meeting"],
    },
    "rest_sleep": {
        "id": "rest_sleep",
        "label": "Nghỉ ngơi / chợp mắt / ngủ qua đêm (20–540 phút)",
        "description": (
            "Nghỉ trưa, chợp mắt hoặc ngủ qua đêm tới sáng hôm sau. "
            "Nap, rest, overnight sleep."
        ),
        "min_min": 20,
        "max_min": 540,
        "default_min": 60,
        "interruptible": True,
        "tags": ["sleep", "nap", "rest", "ngu", "nghi_ngoi", "qua_dem"],
    },
    "brief_pause": {
        "id": "brief_pause",
        "label": "Chốc lát / lát sau / một lúc sau (5–15 phút)",
        "description": (
            "Khoảng lặng hoặc tua ngắn trong cảnh: một lát sau, một lúc sau, chốc lát, vài phút sau. "
            "Brief narrative pause or short lapse such as a few minutes or a short while later."
        ),
        "min_min": 5,
        "max_min": 15,
        "default_min": 10,
        "interruptible": True,
        "tags": ["pause", "lat_sau", "mot_luc", "choc_lat", "vai_phut", "short_skip", "later"],
    },
    "extended_pause": {
        "id": "extended_pause",
        "label": "Hồi lâu / nửa tiếng sau (20–45 phút)",
        "description": (
            "Khoảng thời gian trôi qua đáng kể giữa cảnh: hồi lâu sau, khá lâu sau, nửa tiếng sau. "
            "Extended narrative lapse around twenty to forty-five minutes."
        ),
        "min_min": 20,
        "max_min": 45,
        "default_min": 30,
        "interruptible": True,
        "tags": ["extended_pause", "hoi_lau", "nua_tieng", "kha_lau", "half_hour"],
    },
    "multi_hour_lapse": {
        "id": "multi_hour_lapse",
        "label": "Vài tiếng sau / nửa buổi (60–240 phút)",
        "description": (
            "Khoảng trôi dài nhiều giờ: vài tiếng sau, mấy tiếng sau, hết cả buổi. "
            "Multi-hour narrative lapse or half-day block."
        ),
        "min_min": 60,
        "max_min": 240,
        "default_min": 120,
        "interruptible": True,
        "tags": ["hours", "vai_tieng", "may_tieng", "ca_buoi", "het_buoi"],
    },
    "day_part_shift": {
        "id": "day_part_shift",
        "label": "Chuyển buổi / sang ngày hôm sau (60–960 phút)",
        "description": (
            "Nhảy cảnh sang buổi khác trong ngày hoặc ngày hôm sau: đến trưa, chiều muộn, tối hôm đó, sáng hôm sau. "
            "Shift to another part of day or next morning."
        ),
        "min_min": 60,
        "max_min": 960,
        "default_min": 180,
        "interruptible": False,
        "tags": ["day_part", "den_chieu", "toi_hom_do", "sang_hom_sau", "hom_sau", "morning", "evening"],
    },
    "explicit_duration_skip": {
        "id": "explicit_duration_skip",
        "label": "Tua đúng khoảng thời gian nêu rõ (1–10080 phút)",
        "description": (
            "Người chơi nêu rõ thời lượng trôi qua trong lời kể: sau 1 tiếng 30 phút, 2 tiếng sau, 15 phút sau, 2 ngày sau. "
            "Explicit numeric duration skip written in narration."
        ),
        "min_min": 1,
        "max_min": 10080,
        "default_min": 30,
        "interruptible": False,
        "tags": ["explicit", "skip", "tieng", "gio", "phut", "ngay", "sau"],
    },
    "explicit_clock_jump": {
        "id": "explicit_clock_jump",
        "label": "Nhảy tới mốc giờ cụ thể (1–1440 phút)",
        "description": (
            "Người chơi chuyển thẳng tới một mốc giờ cụ thể trong lời kể: đến 17h30, tới 8 giờ tối. "
            "Explicit jump to a concrete wall-clock time."
        ),
        "min_min": 1,
        "max_min": 1440,
        "default_min": 60,
        "interruptible": False,
        "tags": ["clock", "moc_gio", "den_gio", "luc_gio"],
    },
}


# -----------------------------------------------------------------------------
# Domain 2: Spatial Topology, Barriers & Sub-zones
# -----------------------------------------------------------------------------
BARRIER_POOL: dict[str, dict] = {
    "open_air": {
        "id": "open_air",
        "label": "Không gian mở",
        "acoustic_pass": "clear",
        "visual_pass": "clear",
        "description": "Không gian thông thoáng không vách ngăn; nói bình thường nghe rõ từ khu lân cận.",
    },
    "shared_room": {
        "id": "shared_room",
        "label": "Cùng phòng kín",
        "acoustic_pass": "clear",
        "visual_pass": "clear",
        "description": "Cùng một phòng; lời nói thường cả phòng nghe, thì thầm ở góc riêng chỉ thấy cử chỉ.",
    },
    "door_ajar": {
        "id": "door_ajar",
        "label": "Cửa khép hờ / cửa hé",
        "acoustic_pass": "muffled",
        "visual_pass": "partial",
        "description": "Người đứng ngay ngưỡng cửa có thể nghe lỏm tiếng nói thường hoặc hé nhìn một phần.",
    },
    "closed_curtain_glass": {
        "id": "closed_curtain_glass",
        "label": "Cửa kính kéo rèm / vách ngăn",
        "acoustic_pass": "muffled",
        "visual_pass": "none",
        "description": "Che tầm nhìn từ hành lang; âm thanh bình thường bị giảm mạnh, nói nhỏ không lọt ra ngoài.",
    },
    "soundproof_locked": {
        "id": "soundproof_locked",
        "label": "Phòng đóng kín / khóa cửa cách âm",
        "acoustic_pass": "none",
        "visual_pass": "none",
        "description": "Cách âm và che tầm nhìn hoàn toàn từ bên ngoài.",
    },
}

DEFAULT_SUBZONES: tuple[str, ...] = ("main_area", "corner", "doorway", "window_balcony")

SPATIAL_TRANSITION_POOL: dict[str, dict] = {
    "stay_here": {
        "id": "stay_here",
        "label": "Giữ nguyên vị trí tại chỗ",
        "description": (
            "Nhân vật hoặc người chơi tiếp tục ở tại địa điểm hiện tại, không bước sang phòng/khu khác "
            "(kể cả khi chỉ nói về địa điểm khác hoặc hẹn đi sau). "
            "Remain at the current location; mere mentions or future plans do not move the actor."
        ),
        "changes_location": False,
        "creates_place": False,
        "presence_mode": "present",
        "tags": ["stay", "unchanged", "o_lai", "tai_cho"],
    },
    "shift_subzone": {
        "id": "shift_subzone",
        "label": "Đổi góc / vùng đứng trong cùng địa điểm",
        "description": (
            "Chỉ di chuyển bên trong cùng một phòng/địa điểm (ra góc phòng, lại bàn, ra ban công, tới gần cửa). "
            "Move to another sub-zone inside the same room without leaving the location."
        ),
        "changes_location": False,
        "creates_place": False,
        "presence_mode": "present",
        "tags": ["subzone", "corner", "balcony", "goc_phong", "ban_cong"],
    },
    "at_doorway": {
        "id": "at_doorway",
        "label": "Đứng ngoài ngưỡng cửa địa điểm",
        "description": (
            "Nhân vật tiến tới ngay ngoài cửa phòng (gõ cửa, đứng chờ ngoài cửa, hé cửa nhìn vào) nhưng chưa bước hẳn vào trong. "
            "Standing right outside the doorway or knocking without having entered yet."
        ),
        "changes_location": True,
        "creates_place": False,
        "presence_mode": "at_door",
        "tags": ["door", "knock", "ngoai_cua", "go_cua", "nguong_cua"],
    },
    "depart_in_transit": {
        "id": "depart_in_transit",
        "label": "Vừa rời đi và đang trên đường tới đích",
        "description": (
            "Nhân vật vừa rời khỏi nơi cũ và đang trên đường di chuyển sang địa điểm khác, chưa tới đích hoàn toàn. "
            "Departed origin and currently in transit toward destination."
        ),
        "changes_location": True,
        "creates_place": False,
        "presence_mode": "in_transit",
        "tags": ["transit", "walking", "dang_di", "tren_duong"],
    },
    "arrive_known": {
        "id": "arrive_known",
        "label": "Đã di chuyển tới một địa điểm đã có trong bản đồ",
        "description": (
            "Nhân vật hoặc người chơi thực sự bước vào / về tới một địa điểm đã tồn tại trong cây không gian. "
            "Actually arrived at an existing location node in the spatial graph."
        ),
        "changes_location": True,
        "creates_place": False,
        "presence_mode": "present",
        "tags": ["arrive", "enter", "buoc_vao", "di_toi", "den_noi"],
    },
    "arrive_new_place": {
        "id": "arrive_new_place",
        "label": "Di chuyển tới địa điểm mới phát sinh trong hội thoại",
        "description": (
            "Nhân vật hoặc người chơi thực sự đi tới một địa điểm mới chưa có trong bản đồ (như phòng trọ, ký túc xá, quán nước đầu ngõ); "
            "hệ thống tự động tạo node địa điểm mới gắn vào cây không gian. "
            "Arrived at a newly introduced location dynamically added to the spatial tree."
        ),
        "changes_location": True,
        "creates_place": True,
        "presence_mode": "present",
        "tags": ["new_place", "dynamic_location", "dia_diem_moi", "phong_tro", "quan_moi"],
    },
    "depart_unspecified": {
        "id": "depart_unspecified",
        "label": "Rời khỏi phòng / ra về ngoài cảnh hiện tại",
        "description": (
            "Nhân vật tạm biệt, mở cửa bước ra ngoài hoặc ra về mà chưa nêu tên địa điểm cụ thể trong bản đồ; "
            "chuyển sang không gian lối ra / trên đường về thay vì để trống vị trí. "
            "Character leaves the current room or heads home without a specific mapped destination."
        ),
        "changes_location": True,
        "creates_place": True,
        "presence_mode": "present",
        "tags": ["leave", "depart", "roi_di", "ra_ve", "buoc_ra"],
    },
}


# -----------------------------------------------------------------------------
# Domain 3: Presence Modes
# -----------------------------------------------------------------------------
PRESENCE_MODES: tuple[str, ...] = ("present", "at_door", "in_transit", "occupied_away")


# -----------------------------------------------------------------------------
# Domain 4: Interaction & Reception State Pool (All 15 locked states)
# -----------------------------------------------------------------------------
INTERACTION_STATE_POOL: dict[str, dict] = {
    "public_room": {
        "id": "public_room",
        "label": "Nói chuyện công khai tại chỗ",
        "description": (
            "Giao tiếp trực tiếp bình thường với mọi người đang có mặt trong cùng phòng hoặc địa điểm. "
            "Normal spoken dialogue or public action heard by everyone present at the same location."
        ),
        "sticky": False,
        "preserves_base_frame": False,
        "channel": "in_person",
        "medium": "spoken",
        "reception_scope": "all_present",
        "legacy_kind": "speech",
        "observer_cue": None,
        "exposes_room_visual": False,
        "tags": ["public", "in_person", "speech", "cong_khai", "ca_nhom", "moi_nguoi"],
        "entry_cues": ["quay lại bàn", "nói to", "cả nhóm", "mọi người"],
        "exit_cues": [],
    },
    "private_whisper": {
        "id": "private_whisper",
        "label": "Thì thầm / nói nhỏ 1-1",
        "description": (
            "Ghế sát tai hoặc đứng tách ra một góc nói nhỏ riêng với đúng một người; "
            "người khác trong phòng chỉ thấy cử chỉ ghé tai mà không nghe nội dung. "
            "Private 1-on-1 whisper or quiet aside; bystanders only see the gesture."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "in_person",
        "medium": "spoken",
        "reception_scope": "targeted_only",
        "legacy_kind": "whisper",
        "observer_cue": "Có người ghé lại nói nhỏ riêng, không nghe rõ nội dung.",
        "exposes_room_visual": False,
        "tags": ["whisper", "private", "thi_tham", "noi_nho", "ghe_tai", "ke_tai", "rieng"],
        "entry_cues": ["thì thầm", "nói nhỏ", "nói khẽ", "ghé tai", "kề tai", "rỉ tai", "đứng ở góc"],
        "exit_cues": ["quay lại bàn", "nói to", "nói lớn", "cả nhóm", "mọi người"],
    },
    "subgroup_aside": {
        "id": "subgroup_aside",
        "label": "Nhóm nhỏ nói riêng ở một góc",
        "description": (
            "Từ hai NPC trở lên tách sang một góc hoặc ban công trao đổi riêng với người chơi; "
            "những người ở khu vực khác trong phòng chỉ thấy nhóm đang bàn riêng. "
            "Small subgroup side-conversation at a corner or balcony away from the main table."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "in_person",
        "medium": "spoken",
        "reception_scope": "targeted_multi",
        "legacy_kind": "whisper",
        "observer_cue": "Một nhóm nhỏ đứng tách góc nói chuyện riêng, không nghe rõ nội dung.",
        "exposes_room_visual": False,
        "tags": ["subgroup", "aside", "corner", "nhom_nho", "tach_goc", "ban_rieng"],
        "entry_cues": ["kéo ra góc", "ra ban công nói riêng", "hai đứa lại đây"],
        "exit_cues": ["quay lại bàn chung", "nói lớn lên", "gọi cả phòng"],
    },
    "inner_thought": {
        "id": "inner_thought",
        "label": "Độc thoại nội tâm / suy nghĩ thầm",
        "description": (
            "Suy nghĩ trong đầu nhân vật, không phát ra tiếng; không ai khác nghe hay biết, "
            "và không làm mất mạch nói chuyện trước đó. "
            "Silent internal thought or inner monologue, heard by nobody else."
        ),
        "sticky": False,
        "preserves_base_frame": True,
        "channel": "any",
        "medium": "thought",
        "reception_scope": "actor_only",
        "legacy_kind": "thought",
        "observer_cue": None,
        "exposes_room_visual": False,
        "tags": ["thought", "internal", "nghi_tham", "tham_nghi", "tu_nhu", "trong_dau"],
        "entry_cues": ["nghĩ thầm", "thầm nghĩ", "tự nhủ", "trong đầu"],
        "exit_cues": [],
    },
    "remote_dm": {
        "id": "remote_dm",
        "label": "Nhắn tin riêng 1-1 qua điện thoại",
        "description": (
            "Nhắn tin trực tiếp 1-1 qua ứng dụng (Zalo/Messenger) với một người; "
            "người ngồi cạnh không đọc được trừ khi được đưa màn hình xem. "
            "Direct 1-on-1 text messaging over chat app."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "dm_text",
        "medium": "texting",
        "reception_scope": "channel_dm",
        "legacy_kind": "message",
        "observer_cue": "Đang cúi xuống bấm điện thoại nhắn tin riêng.",
        "exposes_room_visual": False,
        "tags": ["dm", "text", "zalo", "messenger", "nhan_tin_rieng", "inbox"],
        "entry_cues": ["nhắn riêng", "ib", "inbox", "nhắn zalo", "chat riêng"],
        "exit_cues": ["cất điện thoại", "ngẩng lên nói", "quay sang hỏi trực tiếp"],
    },
    "remote_group": {
        "id": "remote_group",
        "label": "Nhắn trong nhóm chat chung",
        "description": (
            "Nhắn tin vào nhóm chat online có nhiều thành viên; các thành viên trong nhóm chat đều đọc được. "
            "Group chat messaging over phone or laptop."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "group_text",
        "medium": "texting",
        "reception_scope": "channel_participants",
        "legacy_kind": "message",
        "observer_cue": "Đang nhắn tin vào nhóm chat trên điện thoại.",
        "exposes_room_visual": False,
        "tags": ["group_text", "group_chat", "nhom_chat", "nhan_nhom"],
        "entry_cues": ["nhắn vào nhóm", "chat nhóm", "gửi lên group"],
        "exit_cues": ["cất điện thoại", "quay lại nói trực tiếp"],
    },
    "voice_call": {
        "id": "voice_call",
        "label": "Gọi thoại 1-1 (tai nghe / áp tai)",
        "description": (
            "Gọi điện thoại nói chuyện riêng 1-1 qua tai nghe hoặc áp sát tai; "
            "người ở xa đầu dây nghe rõ, người đứng cạnh chỉ nghe tiếng nói một chiều. "
            "Private 1-on-1 phone voice call using earpiece or headphones."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "dm_text",
        "medium": "spoken",
        "reception_scope": "call_remote_only",
        "legacy_kind": "message",
        "observer_cue": "Đang áp điện thoại lên tai nghe gọi chuyện riêng.",
        "exposes_room_visual": False,
        "tags": ["call", "voice_call", "goi_dien", "alo", "nghe_may", "tai_nghe"],
        "entry_cues": ["gọi điện", "bấm gọi", "alo", "nhấc máy"],
        "exit_cues": ["cúp máy", "tắt máy", "ngắt cuộc gọi"],
    },
    "speakerphone_call": {
        "id": "speakerphone_call",
        "label": "Gọi thoại bật loa ngoài",
        "description": (
            "Gọi điện thoại có bật loa ngoài; cả đầu dây bên kia lẫn mọi người đang có mặt tại chỗ đều nghe thấy cả hai chiều. "
            "Speakerphone call audible to both remote caller and everyone present in the room."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "dm_text",
        "medium": "spoken",
        "reception_scope": "call_plus_present",
        "legacy_kind": "message",
        "observer_cue": None,
        "exposes_room_visual": False,
        "tags": ["speakerphone", "loa_ngoai", "bat_loa", "goi_loa"],
        "entry_cues": ["bật loa ngoài", "mở loa ngoài"],
        "exit_cues": ["tắt loa ngoài", "cúp máy"],
    },
    "screen_share": {
        "id": "screen_share",
        "label": "Đưa màn hình cho người cạnh xem",
        "description": (
            "Nghiêng hoặc đưa điện thoại, laptop cho một hoặc vài người ở cạnh trực tiếp đọc nội dung trên màn hình. "
            "Showing phone or laptop screen directly to nearby target(s)."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "in_person",
        "medium": "visual",
        "reception_scope": "targeted_multi",
        "legacy_kind": "speech",
        "observer_cue": "Có người chìa màn hình điện thoại cho người cạnh xem.",
        "exposes_room_visual": False,
        "tags": ["screen_share", "man_hinh", "dua_may", "cho_xem", "show_screen"],
        "entry_cues": ["đưa màn hình", "chìa điện thoại cho xem", "quay laptop sang"],
        "exit_cues": ["cất điện thoại", "úp máy xuống", "thu màn hình lại"],
    },
    "door_barrier": {
        "id": "door_barrier",
        "label": "Nói qua cửa khép / đóng",
        "description": (
            "Trao đổi xuyên qua cánh cửa phòng hoặc người đứng ngoài ngưỡng cửa (`at_door`); "
            "phạm vi nghe phụ thuộc vào rào cản âm thanh (`BARRIER_POOL`). "
            "Speaking across a closed or ajar door with a person outside."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "in_person",
        "medium": "spoken",
        "reception_scope": "door_filtered",
        "legacy_kind": "speech",
        "observer_cue": "Có tiếng nói vọng qua cánh cửa.",
        "exposes_room_visual": False,
        "tags": ["door", "at_door", "go_cua", "qua_cua", "ngoai_cua"],
        "entry_cues": ["gõ cửa", "nói vọng qua cửa", "đứng ngoài cửa"],
        "exit_cues": ["mở cửa bước vào", "đóng sập cửa", "bỏ đi khỏi cửa"],
    },
    "written_note": {
        "id": "written_note",
        "label": "Truyền mẩu giấy / viết chữ đưa riêng",
        "description": (
            "Viết nhanh lên giấy, sổ tay hoặc gõ ghi chú rồi đẩy sang cho đúng một người đọc giữa chốn đông người; "
            "người khác chỉ thấy động tác chuyền giấy, không đọc được chữ. "
            "Passing a written note or notebook page discreetly to one target."
        ),
        "sticky": False,
        "preserves_base_frame": True,
        "channel": "in_person",
        "medium": "written",
        "reception_scope": "targeted_only",
        "legacy_kind": "whisper",
        "observer_cue": "Có người lén đẩy một mẩu giấy hoặc cuốn sổ sang cho người bên cạnh.",
        "exposes_room_visual": False,
        "tags": ["note", "written_note", "mau_giay", "viet_giay", "truyen_giay"],
        "entry_cues": ["viết vào giấy", "đẩy mẩu giấy", "chuyền tờ giấy", "viết lên sổ"],
        "exit_cues": [],
    },
    "nonverbal_signal": {
        "id": "nonverbal_signal",
        "label": "Nháy mắt / hất hàm / ra hiệu kín",
        "description": (
            "Giao tiếp không lời có chủ đích (nháy mắt, hất hàm, bấu tay dưới gầm bàn) nhắm riêng vào một người; "
            "chỉ người được ra hiệu hiểu thông điệp, người khác cùng lắm thấy cử chỉ nhỏ mơ hồ. "
            "Silent nonverbal cue (wink, nod, tap under table) aimed at a specific person."
        ),
        "sticky": False,
        "preserves_base_frame": True,
        "channel": "in_person",
        "medium": "nonverbal",
        "reception_scope": "targeted_only",
        "legacy_kind": "whisper",
        "observer_cue": None,
        "exposes_room_visual": False,
        "tags": ["signal", "nonverbal", "nhay_mat", "ra_hieu", "hat_ham", "duoi_ban"],
        "entry_cues": ["nháy mắt", "hất hàm", "ra hiệu", "khẽ chạm tay dưới bàn"],
        "exit_cues": [],
    },
    "video_call": {
        "id": "video_call",
        "label": "Gọi video trực tiếp qua camera",
        "description": (
            "Gọi video qua điện thoại hoặc laptop; truyền cả âm thanh lẫn hình ảnh bối cảnh trong phòng cho người bên kia thấy. "
            "Live video call transmitting voice and camera view of the room."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "dm_text",
        "medium": "spoken",
        "reception_scope": "call_remote_only",
        "legacy_kind": "message",
        "observer_cue": "Đang bật camera gọi video.",
        "exposes_room_visual": True,
        "tags": ["video_call", "facetime", "cam", "goi_video", "camera"],
        "entry_cues": ["gọi video", "facetime", "bật cam gọi"],
        "exit_cues": ["tắt cam", "cúp máy"],
    },
    "intimate_secluded": {
        "id": "intimate_secluded",
        "label": "Tương tác thân mật khuất tầm nhìn",
        "description": (
            "Hành động và lời nói thân mật riêng tư (ôm, hôn, đè ép, âu yếm) trong không gian kín hoặc góc khuất; "
            "người ngoài cửa chỉ thấy cửa đóng/kéo rèm, có nguy cơ kịch tính cao nếu ai đó tới cửa. "
            "Intimate secluded interaction in a private corner or locked room."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "in_person",
        "medium": "spoken",
        "reception_scope": "targeted_multi",
        "legacy_kind": "whisper",
        "observer_cue": "Cửa phòng đóng kín kéo rèm, không thấy rõ bên trong.",
        "exposes_room_visual": False,
        "tags": ["intimate", "secluded", "than_mat", "khoa_cua", "keo_rem", "nsfw"],
        "entry_cues": ["chốt cửa", "kéo rèm", "kéo vào góc khuất", "đè xuống"],
        "exit_cues": ["chỉnh lại áo", "mở cửa ra", "rời khỏi góc"],
    },
    "eavesdrop_listen": {
        "id": "eavesdrop_listen",
        "label": "Lắng nghe thụ động từ bên ngoài",
        "description": (
            "Đứng nép ngoài cửa hé hoặc sát vách mỏng để nghe lén cuộc nói chuyện bên trong mà người nói chưa biết có thêm người nghe. "
            "Passive eavesdropping through an ajar door or thin wall without speakers noticing."
        ),
        "sticky": True,
        "preserves_base_frame": False,
        "channel": "in_person",
        "medium": "spoken",
        "reception_scope": "eavesdrop_unannounced",
        "legacy_kind": "speech",
        "observer_cue": None,
        "exposes_room_visual": False,
        "tags": ["eavesdrop", "nghe_len", "nep_ngoai_cua", "nghe_trom", "ap_tai_cua"],
        "entry_cues": ["nghe lén", "áp tai vào cửa", "đứng nép nghe"],
        "exit_cues": ["lùi khỏi cửa", "bước vào phòng", "bị phát hiện"],
    },
}


# -----------------------------------------------------------------------------
# Domain 5 & 6: Psychology & Memory Schemas
# -----------------------------------------------------------------------------
PSYCHOLOGY_AXES: tuple[str, ...] = ("level", "trust", "friction")
MOOD_POOL: tuple[str, ...] = ("normal", "happy", "anxious", "angry", "sad", "flustered")
REACTION_GOALS: tuple[str, ...] = ("auto", "protect", "verify", "engage", "observe", "avoid")
MEMORY_TIERS: tuple[str, ...] = ("world_fact", "episodic_event", "structured_claim", "agenda_item")


# -----------------------------------------------------------------------------
# Domain 7: Responder Role & Turn Handoff Pool
# -----------------------------------------------------------------------------
RESPONDER_ROLE_POOL: dict[str, dict] = {
    "direct_addressee": {
        "id": "direct_addressee",
        "label": "Người được gọi / nhắn trực tiếp",
        "description": (
            "Nhân vật được người chơi gọi tên, hỏi thẳng hoặc nhắn riêng trực tiếp ở lượt này; "
            "đủ điều kiện lên tiếng ngay ở Nhịp 1. "
            "Directly addressed or messaged character eligible to reply immediately on Beat 1."
        ),
        "beat1_allowed": True,
        "chain_allowed": True,
        "requires_public_exposure": False,
        "base_weight": 100.0,
        "chain_weight": 95.0,
        "decision_threshold": 0.35,
        "tags": ["direct", "addressee", "vocative", "truc_tiep", "nhan_rieng", "goi_ten"],
    },
    "scene_co_actor": {
        "id": "scene_co_actor",
        "label": "Đồng chủ thể đang tương tác trong cảnh",
        "description": (
            "Hai hoặc nhiều nhân vật đang trực tiếp tương tác với nhau trong cùng hành động mà người chơi quan sát "
            "(ví dụ: A đưa nước cho B, A và B đang nói chuyện hay tranh luận); cả hai đều xứng đáng được gọi nối tiếp. "
            "Co-actor actively engaged in an observed interaction alongside another character."
        ),
        "beat1_allowed": True,
        "chain_allowed": True,
        "requires_public_exposure": False,
        "base_weight": 85.0,
        "chain_weight": 90.0,
        "decision_threshold": 0.40,
        "tags": ["co_actor", "dyad", "interaction", "quan_sat", "tuong_tac", "cung_nhau"],
    },
    "action_target": {
        "id": "action_target",
        "label": "Đối tượng chịu tác động trực tiếp",
        "description": (
            "Nhân vật bị tác động vật lý hoặc xã hội trực tiếp trong phòng (được đưa đồ, bị chạm vào, bị trêu công khai); "
            "phản ứng ngay sau hành động vừa xảy ra. "
            "Direct target of an observable physical or social action in the room."
        ),
        "beat1_allowed": True,
        "chain_allowed": True,
        "requires_public_exposure": False,
        "base_weight": 80.0,
        "chain_weight": 88.0,
        "decision_threshold": 0.45,
        "tags": ["target", "recipient", "tac_dong", "nhan_do", "bi_treu"],
    },
    "frame_partner": {
        "id": "frame_partner",
        "label": "Bạn đồng hành trong khung tương tác kín",
        "description": (
            "Nhân vật đang giữ mạch tương tác dính (sticky) với người chơi như thì thầm, DM riêng hay góc riêng. "
            "Active partner in a sticky private interaction frame."
        ),
        "beat1_allowed": True,
        "chain_allowed": True,
        "requires_public_exposure": False,
        "base_weight": 60.0,
        "chain_weight": 65.0,
        "decision_threshold": 0.45,
        "tags": ["frame", "sticky", "continuity", "tiep_dien", "thi_tham", "dm"],
    },
    "collective_member": {
        "id": "collective_member",
        "label": "Thành viên tập thể được gọi chung ('mọi người')",
        "description": (
            "Thành viên đang có mặt (hoặc trong nhóm chat) khi người chơi gọi/chào/hỏi tập thể "
            "('mọi người', 'cả nhóm', 'tất cả'); tất cả thành viên đều có quyền phản hồi nối tiếp theo thứ tự. "
            "Co-located member collectively addressed as part of 'everyone / the whole group'."
        ),
        "beat1_allowed": True,
        "chain_allowed": True,
        "requires_public_exposure": False,
        "base_weight": 75.0,
        "chain_weight": 85.0,
        "decision_threshold": 0.25,
        "tags": ["collective", "member", "moi_nguoi", "ca_nhom", "all_present"],
    },
    "intended_audience": {
        "id": "intended_audience",
        "label": "Khán giả mục tiêu chờ hành động công khai",
        "description": (
            "Nhân vật được nhắc làm khán giả hoặc mục tiêu gián tiếp trong một mệnh lệnh kín (ví dụ nhắn riêng A làm trò cho B coi). "
            "CẤM gọi ở Nhịp 1 khi chỉ có tin nhắn kín; chỉ nâng cấp lên phản ứng ở Nhịp 2 nếu A thật sự thực hiện hành động công khai. "
            "Intended audience of a private directive; blocked on Beat 1 and promoted on Beat 2 only upon public exposure."
        ),
        "beat1_allowed": False,
        "chain_allowed": True,
        "requires_public_exposure": True,
        "base_weight": 0.0,
        "chain_weight": 84.0,
        "decision_threshold": 0.45,
        "tags": ["audience", "deferred", "handoff", "cho_coi", "cho_xem", "gian_tiep"],
    },
    "bystander_witness": {
        "id": "bystander_witness",
        "label": "Người chứng kiến cùng phòng ngoài tiêu điểm",
        "description": (
            "Nhân vật đang có mặt và nghe thấy lượt công khai nhưng không phải trọng tâm; "
            "chỉ lên tiếng khi câu hỏi mở cho cả phòng hoặc bị sự cố kịch tính lôi kéo. "
            "Co-located bystander witness outside primary focus with a high speaking threshold."
        ),
        "beat1_allowed": True,
        "chain_allowed": True,
        "requires_public_exposure": False,
        "base_weight": 10.0,
        "chain_weight": 20.0,
        "decision_threshold": 0.78,
        "tags": ["bystander", "witness", "observer", "ben_le", "ca_nhom"],
    },
    "mentioned_only": {
        "id": "mentioned_only",
        "label": "Chỉ bị nhắc tên ở ngôi thứ ba / ngoài tầm tiếp nhận",
        "description": (
            "Nhân vật chỉ bị nhắc tới trong lời kể/câu hỏi ngôi thứ ba hoặc không nghe thấy lượt này; cấm chọn phản hồi. "
            "Third-person mention or out-of-scope character ineligible to respond."
        ),
        "beat1_allowed": False,
        "chain_allowed": False,
        "requires_public_exposure": False,
        "base_weight": -100.0,
        "chain_weight": -100.0,
        "decision_threshold": 1.01,
        "tags": ["mentioned", "third_person", "blocked", "ngoi_thu_ba"],
    },
}

RESPONDER_TRIGGER_POOL: dict[str, dict] = {
    "direct_address_single": {
        "id": "direct_address_single",
        "label": "Gọi thẳng 1 nhân vật",
        "description": (
            "Người chơi gọi tên, hỏi trực tiếp hoặc nhắn riêng đúng 1 nhân vật cụ thể. "
            "Direct address or message aimed at a single character."
        ),
        "max_responders": 1,
        "allows_chain": False,
        "conditional_handoff": False,
        "tags": ["single", "direct", "goi_ten", "hoi_thang"],
        "cues": ["hỏi", "nói với", "gọi", "nhắn riêng"],
    },
    "direct_address_multi": {
        "id": "direct_address_multi",
        "label": "Gọi cùng lúc 2+ nhân vật",
        "description": (
            "Người chơi trực tiếp gọi tên hoặc hỏi cả hai/nhiều nhân vật có mặt hoặc trong nhóm chat; "
            "cho phép từng người lần lượt đáp lại. "
            "Direct address naming two or more eligible characters."
        ),
        "max_responders": 2,
        "allows_chain": True,
        "conditional_handoff": False,
        "tags": ["multi", "direct", "hai_dua", "ca_hai", "voi"],
        "cues": ["hai đứa", "cả hai", "với"],
    },
    "observed_dyad_interaction": {
        "id": "observed_dyad_interaction",
        "label": "Quan sát cặp nhân vật đang tương tác nhau",
        "description": (
            "Người chơi nhìn sang hoặc chú ý đến hai nhân vật đang tương tác trực tiếp với nhau "
            "(đưa nước, nói chuyện, trêu nhau, làm việc chung); gọi nối tiếp cả hai nhân vật trong cặp. "
            "Player observes two co-located NPCs actively interacting with each other."
        ),
        "max_responders": 2,
        "allows_chain": True,
        "conditional_handoff": False,
        "tags": ["observed", "dyad", "pair", "nhin_sang", "dua", "dang_noi", "cung"],
        "cues": ["nhìn sang", "liếc sang", "thấy", "đang đưa", "đang nói chuyện với", "ngồi cùng"],
    },
    "private_directive_to_public_act": {
        "id": "private_directive_to_public_act",
        "label": "Nhắn/ra hiệu kín cho A diễn công khai cho B xem",
        "description": (
            "Người chơi nhắn riêng hoặc ra hiệu kín cho nhân vật A làm trò hay tác động để B thấy. "
            "Nhịp 1 CHỈ gọi A; Nhịp 2 chỉ tự động gọi B nếu A thật sự thực hiện hành động công khai trước mặt B. "
            "Private directive to A to perform a public act for B; Beat 1 calls A only, Beat 2 triggers for B only if A acts publicly."
        ),
        "max_responders": 2,
        "allows_chain": True,
        "conditional_handoff": True,
        "tags": ["private_directive", "dm", "whisper", "audience", "lam_tro", "cho_coi", "cho_xem"],
        "cues": ["nhắn", "thì thầm", "nháy mắt", "làm trò", "cho coi", "cho xem", "trước mặt"],
    },
    "open_group_prompt": {
        "id": "open_group_prompt",
        "label": "Câu hỏi / gợi chuyện mở cho cả nhóm",
        "description": (
            "Phát biểu hoặc câu hỏi công khai không chỉ đích danh ai; chọn 1-2 nhân vật liên quan hoặc chủ động nhất. "
            "Open prompt addressed to the room or group without a named addressee."
        ),
        "max_responders": 2,
        "allows_chain": True,
        "conditional_handoff": False,
        "tags": ["open", "group", "moi_nguoi", "ca_nhom", "ca_phong"],
        "cues": ["mọi người", "cả nhóm", "cả phòng", "ai"],
    },
    "npc_passes_ball": {
        "id": "npc_passes_ball",
        "label": "NPC #1 vừa quay sang kéo NPC #2 vào",
        "description": (
            "Trong lượt phản hồi vừa xong, NPC #1 trực tiếp gọi tên, hỏi hoặc tương tác công khai với NPC #2, "
            "kích hoạt NPC #2 đáp lại ở nhịp kế tiếp. "
            "Responder NPC directly calls or passes the turn to another witness NPC."
        ),
        "max_responders": 2,
        "allows_chain": True,
        "conditional_handoff": False,
        "tags": ["handoff", "pass_ball", "npc_to_npc", "chuyen_loi"],
        "cues": ["quay sang", "hỏi lại", "nhìn sang", "gọi"],
    },
    "sticky_private_turn": {
        "id": "sticky_private_turn",
        "label": "Mạch kín 1-1 đang tiếp diễn",
        "description": (
            "Tiếp diễn kênh riêng 1-1 (thì thầm, nhắn riêng, gọi điện 1-1); khóa cứng chỉ 1 nhân vật trong frame. "
            "Ongoing sticky 1-on-1 private frame locked to a single partner."
        ),
        "max_responders": 1,
        "allows_chain": False,
        "conditional_handoff": False,
        "tags": ["sticky", "private", "lock", "mot_mot", "kin"],
        "cues": ["thì thầm", "nói nhỏ", "nhắn riêng"],
    },
    "social_disruption_or_shock": {
        "id": "social_disruption_or_shock",
        "label": "Sự cố / hành động gây chú ý bất ngờ",
        "description": (
            "Hành động đột ngột giữa phòng (đổ nước, mở cửa xông vào, quát lớn, đứng bật dậy) khiến 1-2 nhân vật bị ảnh hưởng phản ứng. "
            "Sudden physical or social disruption in public triggering 1-2 immediate reactions."
        ),
        "max_responders": 2,
        "allows_chain": True,
        "conditional_handoff": False,
        "tags": ["disruption", "shock", "sudden", "bat_ngo", "su_co"],
        "cues": ["đổ nước", "làm rơi", "hét lên", "bật dậy", "xông vào"],
    },
    "collective_all_present": {
        "id": "collective_all_present",
        "label": "Gọi / nói chuyện với toàn bộ mọi người có mặt",
        "description": (
            "Người chơi chào, tạm biệt, thông báo hoặc hỏi tập thể cả nhóm ('mọi người', 'cả nhóm', 'tất cả', 'các cậu'), "
            "kể cả khi có gọi thêm tên riêng 1 người; toàn bộ nhân vật có mặt đều được gọi nối tiếp (ưu tiên người được nhắc tên trước). "
            "Collective address targeting all co-located members sequentially."
        ),
        "max_responders": 8,
        "allows_chain": True,
        "conditional_handoff": False,
        "override_chain_cap": True,
        "tags": ["collective", "all_present", "moi_nguoi", "ca_nhom", "ca_phong", "tat_ca", "everyone"],
        "cues": ["mọi người", "cả nhóm", "cả phòng", "tất cả", "các bạn", "các cậu", "mấy đứa", "cả nhà", "anh em"],
    },
}


# -----------------------------------------------------------------------------
# Domain 8: Director (Logic as director: world changes and the script of beats)
# -----------------------------------------------------------------------------
# What the director may change in the world on its own. The director only picks the kind and who;
# the engine owns every effect (travel time, step sizes, who witnesses it), so the numbers live here.
WORLD_CHANGE_POOL: dict[str, dict] = {
    "arrive": {
        "id": "arrive",
        "label": "Có người tìm tới",
        "description": "Một nhân vật đang vắng mặt có lý do tìm tới chỗ người chơi (được gọi tới, có hẹn tới giờ, nghe thấy động từ chỗ gần).",
        "actor": "absent",
        # Travel up to this many minutes (or within the turn's own duration) arrives now; longer trips arrive later.
        "effects": {"arrive_now_max_min": 3, "unknown_travel_min": 10},
    },
    "leave": {
        "id": "leave",
        "label": "Có người bỏ đi",
        "description": "Một nhân vật đang có mặt rời đi; nếu họ có bước trong kịch bản thì rời đi sau bước cuối của họ.",
        "actor": "present",
        "effects": {},
    },
    "move": {
        "id": "move",
        "label": "Có người chuyển chỗ",
        "description": "Một nhân vật ở bất cứ đâu đi sang một nơi khác (không phải chỗ người chơi) vì lượt này.",
        "actor": "any",
        "effects": {},
    },
    "mood": {
        "id": "mood",
        "label": "Đổi tâm trạng",
        "description": "Lượt này tác động rõ vào cảm xúc của một nhân vật nghe/thấy được nó.",
        "actor": "witness",
        "effects": {},
    },
    "bond": {
        "id": "bond",
        "label": "Quan hệ nhích",
        "description": "Lượt này làm quan hệ của một nhân vật với người tác động nhích lên/xuống một bậc nhỏ.",
        "actor": "witness",
        "effects": {"step": 4},
    },
    "happening": {
        "id": "happening",
        "label": "Chuyện xảy ra quanh cảnh",
        "description": "Môi trường tại chỗ người chơi có chuyện xảy ra (mưa, mất điện, chuông reo, ai đó gọi vọng vào) do lượt này hoặc do giờ giấc.",
        "actor": None,
        "effects": {"max_chars": 200},
    },
}
BEAT_MODES: tuple[str, ...] = ("speak", "act")
BEAT_VIA: tuple[str, ...] = ("in_person", "call", "text")
DIRECTOR_MAX_BEATS = 6
# What a script step does, mechanically. No attitude: whether the actor agrees, and how, is the
# Writer's call from the character card. ``label`` is the queue chip, ``writer`` the writer's task line.
# {T} = targets, {W} = who goes along (else targets), {G} = then_go place.
STEP_ACTIONS: dict[str, dict[str, str]] = {
    "reply": {"label": "đáp {T}", "writer": "đáp lại {T}"},
    "relay_order": {"label": "truyền lệnh cho {T}", "writer": "chuyển lại cho {T} lời/lệnh vừa được giao"},
    "call_someone": {"label": "gọi {T}", "writer": "liên lạc với {T}"},
    "summon": {"label": "gọi {T} ra", "writer": "gọi {T} ra/tới"},
    "react": {"label": "phản ứng", "writer": "phản ứng trước điều vừa xảy ra"},
    "escort": {"label": "dẫn {W} tới {G}", "writer": "đưa {W} đi tới {G}"},
    "depart": {"label": "rời đi {G}", "writer": "rời đi tới {G}"},
    "observe": {"label": "quan sát", "writer": "quan sát, chưa can thiệp"},
    "prepare": {"label": "chuẩn bị", "writer": "chuẩn bị cho việc vừa được giao"},
}
DIRECTOR_MAX_WORLD_CHANGES = 4

# Guiding questions the engine puts to the director when it sees a situation in the state (never by
# guessing the prose). Each names the people involved and comes with the facts to answer it from; the
# director answers in ``direction.assessment`` before it writes the steps. ``priority``: lower first;
# at most ``DIRECTOR_MAX_PROBES`` a turn. Templates: {X} the character asked about, {U} the player,
# {P} the people in the private frame, {A} the go-between of an order, {here} the scene's place,
# {there} where {X} is, {frame} the frame's label.
DIRECTOR_PROBES: dict[str, dict[str, Any]] = {
    "arrival_into_scene": {
        "priority": 1,
        "when": "Nhân vật đang trên đường tới chỗ người chơi, hoặc được nhắc tên trong tin nhắn mà đang ở nơi khác.",
        "ask": (
            "{X} đang ở {there}. Lượt này có đưa {X} tới {here} không? Nếu tới: lúc bước vào {X} thấy gì "
            "(ai ở đó, đang làm gì)? Quan hệ của {X} với từng người ở đó khiến {X} xen vào, đứng nhìn, lảng đi hay nhập cuộc?"
        ),
    },
    "private_frame_with_bystander": {
        "priority": 2,
        "when": "Đang có khung riêng tư (thân mật, nói thầm, chat riêng) mà có người khác ở cùng chỗ, ngoài khung.",
        "ask": (
            "{X} ở cùng {here} nhưng ngoài cảnh {frame} của {P}. {X} có nhận ra không (thấy tận mắt, chỉ nghe, hay không biết)? "
            "Nếu nhận ra: quan hệ của {X} với {P} khiến {X} làm gì?"
        ),
    },
    "order_relay": {
        "priority": 3,
        "when": "Người chơi giao việc qua một người trung gian (bảo/nhờ/kêu ai đó làm gì với người khác).",
        "ask": (
            "Việc được giao qua {A}. Ai thực sự thi hành, người đó đang ở đâu, tin tới họ bằng cách nào (nói trực tiếp, gọi, nhắn)? "
            "Người thi hành đối với {A} và với {U} thế nào?"
        ),
    },
    "acted_upon": {
        "priority": 4,
        "when": "Nhân vật có mặt là đối tượng của hành động (không phải lời nói) của người chơi trong tin này.",
        "ask": (
            "{X} đang chịu hành động của {U}. Ngay lúc này {X} đang làm gì, ở tư thế/trạng thái nào? "
            "Việc kế tiếp của {X}: chịu, đáp lại, né hay chống?"
        ),
    },
    "loyalty_split": {
        "priority": 5,
        "when": "Người chơi tác động một nhân vật có mặt, và một nhân vật khác có mặt gắn bó mạnh hoặc xung đột mạnh với người đó.",
        "ask": (
            "{X} có quan hệ mạnh với {P}. Điều {U} vừa làm với {P} chạm tới {X} thế nào: đứng về phía {P}, phía {U}, hay đứng ngoài?"
        ),
    },
}
DIRECTOR_MAX_PROBES = 3
# How aware the character asked about is of what is happening.
PROBE_AWARENESS: tuple[str, ...] = ("sees", "hears", "told", "unaware")
# Where the character stands toward someone, as the director judges it for this moment.
PROBE_STANCES: tuple[str, ...] = ("close", "friendly", "neutral", "wary", "hostile", "deferent", "commanding", "rival")


def clamp_duration(group_id: str, minutes: int | float | None) -> int:
    """Clamp proposed minutes into [min_min, max_min] for a duration pool group."""
    spec = ACTION_DURATION_POOL.get(group_id) or ACTION_DURATION_POOL["dialogue_turn"]
    lo = int(spec["min_min"])
    hi = int(spec["max_min"])
    if minutes is None or isinstance(minutes, bool):
        default = spec.get("default_min")
        return int(default) if default is not None else lo
    try:
        val = int(round(float(minutes)))
    except (TypeError, ValueError, OverflowError):
        default = spec.get("default_min")
        return int(default) if default is not None else lo
    return max(lo, min(hi, val))


def pool_documents(pool_name: str) -> list[tuple[str, str]]:
    """Return canonical (item_id, text_for_embedding) pairs for static catalog indexing."""
    if pool_name == "interaction_states":
        source = INTERACTION_STATE_POOL
        return [
            (
                sid,
                f"{spec['label']}. {spec['description']} "
                f"Tags: {', '.join(spec.get('tags') or [])}. "
                f"Cues: {', '.join((spec.get('entry_cues') or []) + (spec.get('exit_cues') or []))}",
            )
            for sid, spec in source.items()
        ]
    if pool_name == "action_durations":
        return [
            (
                gid,
                f"{spec['label']} [{spec['min_min']}-{spec['max_min']}m]. "
                f"{spec['description']} Tags: {', '.join(spec.get('tags') or [])}",
            )
            for gid, spec in ACTION_DURATION_POOL.items()
        ]
    if pool_name == "barriers":
        return [
            (
                bid,
                f"{spec['label']} (acoustic={spec['acoustic_pass']}, visual={spec['visual_pass']}). "
                f"{spec['description']}",
            )
            for bid, spec in BARRIER_POOL.items()
        ]
    if pool_name == "responder_triggers":
        return [
            (
                tid,
                f"{spec['label']} (max={spec['max_responders']}, chain={spec['allows_chain']}). "
                f"{spec['description']} Tags: {', '.join(spec.get('tags') or [])}. "
                f"Cues: {', '.join(spec.get('cues') or [])}",
            )
            for tid, spec in RESPONDER_TRIGGER_POOL.items()
        ]
    if pool_name == "responder_roles":
        return [
            (
                rid,
                f"{spec['label']} (beat1={spec['beat1_allowed']}, exposure={spec['requires_public_exposure']}). "
                f"{spec['description']} Tags: {', '.join(spec.get('tags') or [])}",
            )
            for rid, spec in RESPONDER_ROLE_POOL.items()
        ]
    if pool_name == "spatial_transitions":
        return [
            (
                tid,
                f"{spec['label']} (changes={spec['changes_location']}, mode={spec['presence_mode']}). "
                f"{spec['description']} Tags: {', '.join(spec.get('tags') or [])}",
            )
            for tid, spec in SPATIAL_TRANSITION_POOL.items()
        ]
    raise ValueError(f"Unknown pool name: {pool_name}")


def catalog_hash(pool_name: str) -> str:
    """Compute a deterministic hash for a pool's documents to version SQLite embedding cache."""
    docs = pool_documents(pool_name)
    raw = json.dumps(docs, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

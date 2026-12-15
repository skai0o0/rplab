"""Shared group RP scene, vibe, tension, channel, and timing constants."""

import re

from rplab.domains.time_engine import TIME_DELTA_LABELS

DECISIONS_URL = "https://openrouter.ai/api/alpha/decisions"
OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

NARRATOR = "nguoi_dan_truyen"
SCENE_SPEAKER = "toan_canh"
GROUP = "ca_nhom"
MINOR_NPC = "minor_npc_or_env"

# 3 vung xac suat & hysteresis (Guardrail #2)
CONF_HIGH = 0.80
CONF_LOW = 0.25

CHAIN_THRESHOLD = 0.60
ARRIVE_THRESHOLD = 0.50
ADDRESS_CONF = 0.55
QUIET_TURNS = 3
QUIET_THRESHOLD = 0.35
MODULE_THRESHOLD = 0.38
MAX_Z4_LORE_ENTRIES = 8
MAX_Z4_LORE_CHARS = 4200

# Sawtooth Working Memory & 2-tier Scene Summaries
SAWTOOTH_MIN = 8
SAWTOOTH_MAX = 16
SCENE_MIN_SWITCH = 4
MAX_RECENT_SCENES = 5
RECENT_TURNS = SAWTOOTH_MAX  # tuong thich nguoc

TENSION = ["Rất thoải mái", "Bình thường", "Hơi căng", "Căng thẳng", "Rất căng"]
SCENE_VIBES = {
    "relaxed": "Thư giãn / Đời thường",
    "lively": "Sôi nổi / Tung hứng",
    "awkward": "Ngượng ngùng / Bối rối",
    "sensual": "Ám muội / Căng thẳng ngầm",
    "dramatic": "Kịch tính / Thế khó (Bắt quả tang)",
    "conflict": "Xung đột / Đối đầu gay gắt",
    "intimate": "Cao trào Thể xác / Nhục cảm (NSFW)",
    "shock": "Chấn động / Biến cố đột ngột",
}
SCENE_VIBE_CRITERIA = {
    "relaxed": "Thư giãn / Đời thường: trò chuyện sinh hoạt bình thường, chưa có va chạm lớn",
    "lively": "Sôi nổi / Tung hứng: cà khịa, trêu chọc, tranh luận sôi nổi, giàu năng lượng",
    "awkward": "Ngượng ngùng / Bối rối: lỡ lời, lộ thính, xấu hổ hoặc tình huống khó xử nhẹ",
    "sensual": "Ám muội / Căng thẳng ngầm: đụng chạm gần, ôm ấp, ánh mắt khiêu khích, lực hút giới tính",
    "dramatic": "Kịch tính / Thế khó: bị bắt quả tang, người thứ ba bước vào lúc nhạy cảm, suýt lộ bí mật",
    "conflict": "Xung đột / Đối đầu gay gắt: cãi vã, giận dữ thật sự, tổn thương lòng tự trọng, ghen tuông căng",
    "intimate": "Cao trào Thể xác / Nhục cảm (NSFW): hôn sâu, đè lên người, sờ chạm cơ thể trực tiếp hoặc làm tình",
    "shock": "Chấn động / Biến cố đột ngột: tin sét đánh hoặc hành động gây sốc làm đảo lộn hoàn toàn không khí",
}
SCENE_VIBE_DIRECTIVES = {
    "relaxed": "Nhịp sinh hoạt tự nhiên nhưng không đều đều nhạt nhẽo; luôn cài cắm một cử chỉ, ánh nhìn hoặc câu nói gợi mở tạo đà đẩy tương tác lên nấc kịch tính hơn.",
    "lively": "Đẩy nhanh nhịp đối thoại tung hứng, tăng độ sắc sảo, cà khịa, trêu chọc hoặc phản ứng lanh lẹ; tạo ma sát thú vị giữa các nhân vật.",
    "awkward": "Không khí ngượng ngùng, lúng túng; nhấn mạnh ánh mắt né tránh, nhịp thở khựng lại, khoảng cách cơ thể quá gần hoặc lời nói lắp bắp/nói cứng để che giấu sự bối rối.",
    "sensual": "Không khí ám muội, đặc quánh lực hút giới tính hoặc tình cảm ngầm; tập trung miêu tả khoảng cách cơ thể sát rạt, hơi ấm, ánh mắt dừng lâu trên môi/da thịt và những câu thoại mang ẩn ý khiêu khích.",
    "dramatic": "Tình thế kịch tính cao độ (bị đặt vào thế khó, bắt quả tang, suýt lộ bí mật hoặc có người thứ ba chứng kiến); đẩy mạnh áp lực tâm lý, sự giằng xé, phản ứng gấp gáp để chữa cháy hoặc đối phó ngay tại hiện trường.",
    "conflict": "Xung đột và đối đầu trực diện; tự ái, ghen tuông hoặc giận dữ bùng lên thành lời lẽ sắc lạnh, thái độ gay gắt, không nhượng bộ dễ dàng.",
    "intimate": "Cao trào va chạm thể xác và nhục cảm mãnh liệt; cuốn nhân vật vào phản ứng sinh lý chân thực (nhịp thở đứt quãng, da thịt nóng rực, run rẩy, tiếng rên nghẹn và sự giằng xé giữa vỏ bọc lý trí với khoái cảm/xấu hổ), bỏ qua mọi việc vặt ngoài lề.",
    "shock": "Biến cố bất ngờ gây chấn động mạnh; phá vỡ hoàn toàn vẻ điềm tĩnh thường ngày, buộc nhân vật sững sờ, hoảng hốt hoặc bật ra phản ứng bản năng tức thì.",
}
VIBE_TO_TENSION = {
    "relaxed": 0,
    "lively": 1,
    "awkward": 2,
    "sensual": 2,
    "dramatic": 3,
    "conflict": 4,
    "intimate": 3,
    "shock": 3,
}
TENSION_TO_VIBE = {0: "relaxed", 1: "lively", 2: "awkward", 3: "dramatic", 4: "conflict"}
MOODS = {
    "normal": "Bình thường, ổn định",
    "happy": "Vui vẻ, hào hứng, thoải mái",
    "anxious": "Lo lắng, bồn chồn, chột dạ",
    "angry": "Bực bội, cáu gắt, căng thẳng",
    "sad": "Buồn bã, trầm lắng, thất vọng",
    "flustered": "Bối rối, ngượng ngùng, mất bình tĩnh",
}
TURN_TYPES = {
    "thoai": "Đối thoại là chính",
    "hanh_dong": "Hành động là chính",
    "mo_ta": "Mô tả cảnh, không khí",
    "chuyen_canh": "Chuyển cảnh: người chơi vừa đề nghị hoặc bắt đầu đi chỗ khác, hoặc muốn nhảy thời gian",
}
MOVE_STATUSES = {
    "stay": "Đứng yên tại chỗ hiện tại",
    "plan_only": "Chỉ mới bàn bạc, rủ rê hoặc hẹn đi vào lúc khác (chưa đi ngay)",
    "in_transit": "Đang trên đường di chuyển (vừa đi vừa nói chuyện, chưa tới đích)",
    "arrived": "Thực sự bước tới địa điểm mới ngay trong lượt này",
}
CHANNEL_TYPES = {
    "in_person": "Trò chuyện trực tiếp mặt đối mặt tại cùng địa điểm",
    "dm_text": "Nhắn tin riêng 1-1 qua điện thoại (Zalo/Messenger) — người khác ở cạnh không đọc được",
    "group_text": "Nhắn tin trong nhóm chat chung qua điện thoại (Zalo/Messenger)",
}
DIALOGUE_TIME_DELTAS = {
    "instant": TIME_DELTA_LABELS["instant"],
    "dialogue": TIME_DELTA_LABELS["dialogue"],
    "brief": TIME_DELTA_LABELS["brief"],
    "short": TIME_DELTA_LABELS["short"],
}

_INTIMATE_VIBE_RE = re.compile(
    r"(?i)(?:cặc|lồn|đụ|địt|nắc|bú|liếm|đầu ti|núm vú|lột đồ|cởi đồ|cởi quần|kéo cạp quần|đè ngửa|hôn môi|nút lưỡi|ôm eo|ngồi lên đùi|thúc mạnh|sờ ngực|bóp vú|bóp mông|vén áo)"
)
_SENSUAL_VIBE_RE = re.compile(
    r"(?i)\b(?:ôm lấy|kéo vào lòng|áp sát|hôn nhẹ|vuốt má|ghé sát tai|thì thầm|vuốt ve|ôm chặt|chạm môi)\b"
)

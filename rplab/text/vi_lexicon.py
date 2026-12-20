"""Vietnamese lexicon: the regular expressions that read movement, places and channel cues.

Kept apart from the logic so each pattern can be tested and tuned on its own. Engine modules
import this as ``lex``. The Logic LLM is the primary reader of a turn; these patterns are the
deterministic fallback and the safety checks around it.
"""

from __future__ import annotations

import re

# --------------------------------------------------------------------- channel cues (continuity)
WHISPER_RE = re.compile(r"\b(?:thì thầm|nói (?:rất )?nhỏ|nói khẽ|nói thầm|nói riêng|ghé tai|kề tai|rỉ tai)\b", re.I)
HANGUP_RE = re.compile(r"\b(?:cúp\s+(?:máy|điện\s+thoại)|gác\s+máy|(?:ngắt|kết\s+thúc|tắt)\s+cuộc\s+gọi)\b", re.I)
PUBLIC_EXIT_RE = re.compile(
    r"\b(?:quay\s+lại\s+bàn|quay\s+ra\s+nói|quay\s+sang\s+nói(?:\s+to)?|nhìn\s+lên\s+nói|"
    r"nói\s+to|nói\s+lớn|hỏi\s+lớn|hỏi\s+cả|gọi\s+cả|cất\s+điện\s+thoại|đặt\s+điện\s+thoại\s+xuống|"
    r"bỏ\s+điện\s+thoại\s+xuống|úp\s+điện\s+thoại|tắt\s+màn\s+hình|khóa\s+máy|ngừng\s+nhắn|"
    r"ngẩng\s+lên|cúp\s+máy|tắt\s+máy|ngắt\s+cuộc\s+gọi|mở\s+cửa\s+ra)\b",
    re.I,
)

# --------------------------------------------------------------------- movement & places (location_tracker)
ITALIC_RE = re.compile(r"\*([^*\n]+)\*")
NEGATED_OR_PLAN_RE = re.compile(
    r"\b(?:chưa|không|chẳng|đừng|khỏi|định|sẽ|nếu|dự\s+định|muốn|sắp|tính|suýt|ngừng|dừng\s+lại|ngồi\s+lại|ở\s+lại|"
    r"khao\s+khát|mong(?:\s+muốn)?|nóng\s+lòng|sốt\s+ruột|chờ(?:\s+đợi)?|ước(?:\s+gì)?|hy\s+vọng|"
    r"nghĩ\s+(?:đến|tới)\s+(?:việc|chuyện)|hẹn|rủ|đề\s+nghị)\s+"
    r"(?:(?:được|sẽ|phải|có\s+thể|nhanh(?:\s+chóng)?|sớm|mau(?:\s+chóng)?|ngay(?:\s+lập\s+tức)?|tự|cùng)\s+){0,3}"
    r"(?:đi|về|rời|bước|sang|qua|ra|vào|tới|đến|bỏ\s+đi)\b",
    re.I,
)
FIRST_PERSON_RE = re.compile(r"\b(?:tôi|mình|tao|tớ|anh|em|chúng\s+tôi|tụi\s+mình|hai\s+đứa\s+mình)\b", re.I)
DOORWAY_RE = re.compile(
    r"\b(?:gõ\s+cửa|đứng\s+(?:chờ\s+)?ngoài\s+cửa|thập\s+thò\s+ngoài\s+cửa|đứng\s+ngay\s+cửa|áp\s+tai\s+vào\s+cửa)\b",
    re.I,
)
TRANSIT_ONLY_RE = re.compile(
    r"\b(?:trên\s+đường\s+(?:đi\s+)?(?:ra|về|tới|đến|sang|qua|lên|xuống|vào)|bắt\s+đầu\s+cuốc\s+bộ\s+về|"
    r"đang\s+(?:đi\s+bộ|đạp\s+xe|lái\s+xe|chạy\s+xe|ngồi\s+(?:xe|tàu|taxi|grab))\s+(?:tới|đến|về|sang))\b",
    re.I,
)
MOVE_DEST_RE = re.compile(
    r"\b(?:bước\s+(?:ra|vào|sang|tới|đến|xuống|lên)|"
    r"đi\s+(?:bộ\s+)?(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"(?:chạy|leo|trèo)\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"kéo\s+[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)|"
    r"dắt\s+[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)|"
    r"đẩy\s+cửa\s+(?:bước\s+)?vào|mở\s+cửa\s+bước\s+(?:vào|ra)|"
    r"rời\s+(?:khỏi\s+)?[\w\s]{0,20}?\s*(?:để\s+)?(?:đi\s+|bước\s+)?(?:sang|qua|về|tới|ra|xuống|lên)|"
    r"ghé(?:\s+(?:qua|vào|về|lên|xuống))?|di\s+chuyển\s+(?:sang|tới|về|ra|vào)|về\s+tới|đến\s+nơi|"
    r"đi(?=\s+(?:chợ|siêu\s+thị|rạp|công\s+viên|quán|bar|pub|club|karaoke|biển|phố|nhà\s+(?:sách|vệ\s+sinh)|toilet|wc|bệnh\s+viện)\b)|"
    r"quay\s+(?:trở\s+)?(?:lại|về|vào|ra|lên|xuống)|trở\s+(?:lại|về|vào|ra|lên|xuống)|"
    r"trên\s+đường\s+(?:đi\s+)?(?:ra|về|tới|đến|sang|qua|lên|xuống|vào)|"
    r"(?:bắt|đón|gọi|lên)\s+(?:xe\s+buýt|xe\s+ôm|xe|taxi|grab|tàu|máy\s+bay)(?:\s+[\wÀ-ỹ]+){0,2}?\s+(?:ra|về|tới|đến|sang|qua|lên|xuống|vào)|"
    r"(?:đạp|lái|chạy|phóng)\s+xe\s+(?:ra|về|tới|đến|sang|qua|lên|xuống|vào))\s+"
    r"([^,.;!?\n*]{2,55})",
    re.I,
)
# Someone simply "arrives" with no destination named: in narration this means they reach the
# narrator's place ("Sau 15 phút thì Ánh cũng tới", "Hiển đến rồi", "Vy có mặt", "Bình xuất hiện").
ARRIVE_HERE_RE = re.compile(
    r"(?:(?:cũng|đã|vừa|mới|liền|bèn)\s+)*(?:(?:tới|đến)(?:\s+(?:nơi|rồi|đây|kịp(?:\s+giờ)?))*|có\s+mặt|xuất\s+hiện|ló\s+mặt)"
    r"(?:\s+(?:ở\s+đây|tại\s+đây|rồi|ngay|luôn))*[\s*\"”]*$",
    re.I,
)
BARE_MOVE_RE = re.compile(
    r"^(?:(?:liền|bèn|vội(?:\s+vàng)?|lại|rồi|cũng|đã|vừa|mới|lập\s+tức|lặng\s+lẽ|từ\s+từ)\s+){0,2}"
    r"(về|lên|xuống|vào|ra|sang|qua|tới|đến)\s+([^,.;!?\n*]{2,55})",
    re.I,
)
SUBJECT_PRONOUN_RE = re.compile(
    r"^(?:(?:còn|riêng|lúc\s+này|sau\s+đó)\s+)?(?:tôi|mình|tao|tớ|tui|anh|em|chị|cô|cậu|nó|họ|chúng\s+tôi|tụi\s+mình|"
    r"cả\s+(?:đám|nhóm|hội|bọn)|mọi\s+người|hai\s+đứa(?:\s+mình)?)\b\s*",
    re.I,
)
ONGOING_LOC_RE = re.compile(
    r"\bđang\s+(?:đi|đứng|ngồi|chờ|đợi|ở)\s+(?:ở|tại|trên|dưới|ngoài|trong)\s+([^,.;!?\n*]{2,45})",
    re.I,
)
COLLECTIVE_GROUP_RE = re.compile(
    r"\b(?:cả\s+(?:đám|nhóm|hội|bọn|phòng)|mọi\s+người|tất\s+cả|tụi\s+mình|chúng\s+tôi|mấy\s+đứa)\b",
    re.I,
)
DEPART_ROOM_RE = re.compile(
    r"\b(?:mở\s+cửa\s+(?:bước|đi)\s+ra(?:\s+ngoài)?|"
    r"(?:bước|đi)\s+ra\s+ngoài\b|"
    r"(?:đã\s+)?ra\s+khỏi\s+(?:cổng|phòng|thư\s+viện|quán|trường|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"rời\s+khỏi\s+(?:phòng|bàn|chỗ|thư\s+viện|quán|đây|cổng|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"rời\s+(?:phòng|đi)\b|\bbỏ\s+đi\b|\bra\s+về\b|đi\s+khỏi\s+(?:phòng|đây|quán|lớp)\b|"
    r"(?:quay\s+lưng|quay\s+người|xoay\s+người)\s+(?:bước|đi|bỏ)\s+(?:ra\s+ngoài|đi\s+khỏi|đi\s+ra|đi\s+thẳng|đi\s+về\s+hướng\s+ngược\s+lại)|"
    r"(?:lủi\s+thủi|lặng\s+lẽ|vội\s+vã)\s+(?:bỏ\s+đi|rời\s+đi|đi\s+mất)|"
    r"bước\s+ra\s+khỏi\s+(?:phòng|cửa|hành\s+lang|sảnh)|"
    r"(?:cả\s+(?:đám|nhóm|hội|bọn|phòng)|mọi\s+người|tất\s+cả|tụi\s+mình|chúng\s+tôi|mấy\s+đứa)\s+(?:cùng\s+(?:nhau\s+)?)?(?:thu\s+dọn[^.!?\n]{0,30}?)?(?:ra\s+về|đi\s+về|về\s+nhà|rời\s+đi|rời\s+phòng|giải\s+tán|tan\s+họp)|"
    r"(?:đeo\s+(?:balo|túi)|xách\s+(?:cặp|túi|đồ)|thu\s+dọn\s+xong)[^.!?\n]{0,40}?\b(?:ra\s+về|về\s+trước|rời\s+đi|bước\s+ra))\b",
    re.I,
)
ABSTRACT_OR_MENTAL_DEPART_RE = re.compile(
    r"(?:\b(?:gạt|vứt|xóa|loại|cắt|lược)\s+bỏ\s+đi\b|"
    r"\bbỏ\s+đi\s+(?:một|những|các|đoạn|phần|câu|chữ|chi\s+tiết|suy\s+nghĩ|ý\s+định)\b|"
    r"\b(?:cảm\s+giác|nỗi|sự|ý\s+nghĩ|suy\s+nghĩ|cơn|áp\s+lực|mệt\s+mỏi|căng\s+thẳng)[^.!?\n]{0,30}\brời\s+đi\b|"
    r"\b(?:nghĩ|tưởng|tính|bàn|nói|nhắc)\b[^.!?\n]{0,35}\b(?:ra\s+về|rời\s+đi|bỏ\s+đi)\b)",
    re.I,
)
EXPLICIT_USER_EXIT_RE = re.compile(
    r"\b(?:mở\s+cửa\s+(?:bước|đi)\s+ra(?:\s+ngoài)?|(?:bước|đi)\s+ra\s+ngoài|"
    r"(?:đã\s+)?ra\s+khỏi\s+(?:cổng|phòng|thư\s+viện|quán|trường|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"rời\s+(?:khỏi\s+)?(?:phòng|thư\s+viện|quán|đây|cổng|hành\s+lang|ban\s+công|sảnh|sân|lớp|nhà\s+xe|khu\s+vực|căn\s+tin|nơi\s+này)|"
    r"bước\s+ra\s+khỏi\s+(?:phòng|cửa|hành\s+lang|sảnh))\b",
    re.I,
)
NEW_PLACE_HEAD_RE = re.compile(
    r"^((?:phòng\s+trọ|nhà\s+trọ|khu\s+trọ|trọ|ký\s+túc\s+xá|ktx|căn\s+tin|quán\s+[\wÀ-ỹ]+|"
    r"nhà\s+xe|thang\s+máy|sảnh(?:\s+[\wÀ-ỹ0-9]+)?|bãi\s+(?:đỗ|giữ|gửi)\s+xe|cổng(?:\s+[\wÀ-ỹ0-9]+)?|"
    r"lớp(?:\s+[\wÀ-ỹ0-9]+)?|nhà\s+vệ\s+sinh|toilet(?:\s+(?:nam|nữ))?|wc|nhà\s+tắm|tiệm\s+[\wÀ-ỹ]+|công\s+viên|sân\s+bóng|"
    r"cầu\s+thang(?:\s+bộ)?|hành\s+lang|ban\s+công|sân\s+thượng|sân\s+trường|"
    r"cổng\s+trường|thư\s+viện|phòng\s+[\wÀ-ỹ0-9]+|nhà\s+(?:của\s+|riêng\s+)?[\wÀ-ỹ]+|"
    r"cửa\s+hàng[\wÀ-ỹ\s]*|siêu\s+thị[\wÀ-ỹ\s]*|"
    r"bờ\s+(?:hồ|sông|biển|kè)|bãi\s+(?:biển|cỏ|đất|cát)|hồ(?:\s+bơi)?|bể\s+bơi|sông|biển|đồi|núi|rừng|vườn(?:\s+hoa)?|"
    r"chợ(?:\s+đêm)?|rạp(?:\s+(?:phim|chiếu\s+phim|hát))?|nhà\s+(?:sách|hàng|nghỉ|thuốc|thờ|văn\s+hóa|thi\s+đấu|ga)|"
    r"bệnh\s+viện|phòng\s+khám|trạm\s+(?:y\s+tế|xe\s+buýt|xăng)|cây\s+xăng|ga(?:\s+tàu)?|bến\s+(?:xe|tàu|phà|cảng)|sân\s+bay|"
    r"khách\s+sạn|homestay|căn\s+hộ|chung\s+cư|biệt\s+thự|văn\s+phòng|công\s+ty|xưởng|nhà\s+máy|"
    r"trường(?:\s+[\wÀ-ỹ0-9]+)?|giảng\s+đường|hội\s+trường|phòng\s+thí\s+nghiệm|ký\s+túc|"
    r"trung\s+tâm(?:\s+[\wÀ-ỹ]+)?|bảo\s+tàng|chùa|đền|miếu|nhà\s+thờ|sân\s+vận\s+động|phòng\s+(?:gym|tập)|"
    r"karaoke|bar|pub|club|vũ\s+trường|tiệm|"
    r"phố(?:\s+[\wÀ-ỹ]+)?|con\s+phố|ngõ|hẻm|ngã\s+(?:tư|ba)|vỉa\s+hè|quảng\s+trường|cầu(?:\s+[\wÀ-ỹ]+)?|"
    r"quê(?:\s+nhà)?|làng(?:\s+[\wÀ-ỹ]+)?|thị\s+trấn|thành\s+phố|tỉnh)(?![\wÀ-ỹ])"
    r"(?:\s+(?:của\s+)?[\wÀ-ỹ0-9]+){0,4})",
    re.I,
)
OBSERVE_OTHER_MOVE_RE = re.compile(
    r"\b(?:nhìn\s+theo(?:\s+(?:bóng|dáng|bước\s+chân))?|trông\s+theo|đưa\s+mắt\s+theo|"
    r"nhìn\s+thấy|thấy|ngắm|để\s+ý\s+thấy|chứng\s+kiến)\s+([^,.;!?\n*]{1,65})",
    re.I,
)
COMPANION_CUE_RE = re.compile(
    r"\b(?:cùng\s+(?:với\s+)?|đi\s+cùng\s+|khoác\s+tay\s+|nắm\s+tay\s+|kéo\s+|dắt\s+|với\s+|và\s+)",
    re.I,
)
STEP_SPLIT_RE = re.compile(
    r"\s*(?:,\s*|\b(?:rồi|sau\s+đó|xong|đoạn|tiếp\s+tục)\s+|"
    r"(?=\b(?:đi\s+(?:bộ\s+)?(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"chạy\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|về)|"
    r"di\s+chuyển\s+(?:sang|tới|về|ra|vào)|ghé\s+(?:qua|vào|về))\b))",
    re.I,
)
GENERIC_STOP_PLACES = frozenset({
    "ngoai", "ben ngoai", "trong", "ben trong", "day", "do", "kia", "nay",
    "cho cu", "ban", "ghe", "cua", "goc", "goc phong",
})
# "Vào phòng", "ra quán": a kind of place, not the name of a new one.
BARE_PLACE_NOUNS = frozenset({"phong", "nha", "quan", "tiem", "toa nha", "can phong", "lop"})
MOTION_SIGNAL_RE = re.compile(
    r"\b(?:đi(?:\s+(?:bộ|ra|vào|sang|qua|tới|đến|xuống|lên|về|cùng|theo|khỏi))?|"
    r"bước(?:\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|khỏi))?|"
    r"chạy(?:\s+(?:ra|vào|sang|qua|tới|đến|xuống|lên|về|theo))?|"
    r"rời(?:\s+(?:khỏi|đi|phòng|nhà|bàn|chỗ|cổng|trường|hành\s+lang))?|"
    r"ra\s+(?:khỏi|về|ngoài|xe|nhà\s+xe|cổng|sân|ban\s+công|hành\s+lang|căn\s+tin)|"
    r"vào\s+(?:phòng|lớp|nhà|trọ|cửa|thang\s+máy|nhà\s+vệ\s+sinh|toilet|wc)|"
    r"quay\s+(?:lưng|người|lại|về|trở\s+lại)|trở\s+(?:lại|về)|xoay\s+người|trên\s+đường\s+(?:đi|ra|về|tới|đến|sang)|"
    r"(?:bắt|đón|gọi)\s+(?:xe|taxi|grab)|(?:đạp|lái|phóng)\s+xe|"
    r"mở\s+cửa|đẩy\s+cửa|gõ\s+cửa|đứng\s+ngoài|"
    r"về\s+(?:nhà|trọ|phòng|ktx|ký\s+túc\s+xá)|ghé\s+(?:qua|vào|về)|"
    r"lên\s+(?:tầng|lầu|xe|phòng)|xuống\s+(?:tầng|lầu|sân|căn\s+tin|nhà\s+xe)|"
    r"bỏ\s+đi|kéo\s+[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)|"
    r"dắt\s+(?:xe|[\w\s]{1,20}?\s+(?:ra|vào|sang|qua|về)))\b",
    re.I,
)
COMPLETED_EXIT = re.compile(
    r"^(?:tôi|mình|tớ|tao|anh|em|chị|tui)\s+(?:"
    r"(?:đã|vừa(?:\s+mới)?)\s+(?:rời\s+(?:đi|phòng|khỏi\s+(?:phòng|đây|quán|lớp))|ra\s+khỏi\s+(?:phòng|quán|lớp)|ra\s+về)"
    r"|(?:rời\s+(?:đi|phòng|khỏi\s+(?:phòng|đây|quán|lớp))|ra\s+khỏi\s+phòng|về\s+nhà)\s+rồi)"
    r"(?:\s+(?:rồi|đấy|nha|nhé|ạ|đó|nè))*[.!…]*$",
    re.I,
)
SUB_AREA_CUE_RE = re.compile(
    r"\b(?:của|trong|bên\s+trong|phía\s+sau|sau)\s+(?:quán|phòng|tiệm|nhà|lớp|cửa\s+hàng|siêu\s+thị|rạp|chỗ\s+này|đây)"
    r"(?:\s+(?:này|đó|kia))?\b",
    re.I,
)
OWNER_SUFFIX_RE = re.compile(
    r"\s+(?:của|trong|bên\s+trong)\s+(?:quán|phòng|tiệm|nhà|lớp|cửa\s+hàng|siêu\s+thị|rạp|chỗ\s+này|đây)(?:\s+(?:này|đó|kia))?$",
    re.I,
)
SELF_OWNER_RE = re.compile(r"\s+(?:của\s+(?:mình|tôi|tao|tớ|tui|em|anh)|(?:mình|tôi|tao|tớ|tui))$", re.I)
NEXT_DOOR_HEAD_RE = re.compile(r"^(?:hành\s+lang|ban\s+công|phòng\s+(?:bên\s+cạnh|kế\s+bên|bên|kế)|nhà\s+bên\s+cạnh)\b", re.I)
SAME_BUILDING_HEAD_RE = re.compile(
    r"^(?:sảnh|thang\s+máy|cầu\s+thang|nhà\s+xe|bãi\s+(?:đỗ|giữ|gửi)\s+xe|sân\s+thượng|tầng|lầu|căn\s+tin|thư\s+viện|"
    r"lớp|phòng\s+[\wÀ-ỹ0-9]+|nhà\s+vệ\s+sinh|toilet|wc|sân\s+trường|cổng|giảng\s+đường|hội\s+trường|ký\s+túc|ktx)\b",
    re.I,
)
FAR_CUE_RE = re.compile(r"\b(?:về\s+quê|quê(?:\s+nhà)?|sân\s+bay|bến\s+xe|ga\s+tàu|liên\s+tỉnh|tỉnh|thành\s+phố\s+khác|nước\s+ngoài)\b", re.I)
CITY_CUE_RE = re.compile(
    r"\b(?:bắt|đón|gọi|lên)\s+(?:xe|taxi|grab)|xe\s+buýt|taxi|grab|(?:lái|phóng)\s+xe|"
    r"trung\s+tâm(?:\s+thành\s+phố)?|quận\s+[\wÀ-ỹ0-9]+|bên\s+kia\s+thành\s+phố|trên\s+phố\b",
    re.I,
)

# ----------------------------------------------------------------------------- Camera (where a message's scene is)
# "Cắt cảnh sang căn tin", "chuyển qua chỗ Hiển", "cho xem Hiển với Bình đang làm gì", "camera: sân trường".
# The film words count anywhere in a sentence; the everyday ones only when the sentence starts with them, because
# "tôi đưa máy cho xem ảnh Hiển" shows a photo and "chuyển máy cho Hiển" passes a call on.
_CAMERA_TO = r"(?:\s*(?:sang|qua|tới|đến|về|lên|xuống|ra|vào)\b)?\s*([^.!?\n*\"“”]{0,80})"
CAMERA_COMMAND_RE = re.compile(
    r"(?:\b(?:cắt|chuyển|đổi|nhảy)\s+(?:cảnh|camera|ống\s+kính|góc\s+(?:nhìn|máy))\b|\blia\s+(?:máy|camera|ống\s+kính)\b|"
    r"\b(?:cảnh|camera)\s*(?::|(?:chuyển|cắt|quay|nhảy)(?=\s+(?:sang|qua|tới|đến|về)\b))|\bquay\s+sang\s+cảnh\b)" + _CAMERA_TO,
    re.I,
)
CAMERA_ASK_RE = re.compile(
    r"^(?:(?:hãy|giờ|ok|rồi|thôi)\s+)?(?:(?:cắt|chuyển|quay\s+(?:lại|về|trở\s+lại)|trở\s+(?:lại|về))"
    r"(?=\s+(?:(?:sang|qua|tới|đến|về)\s+)?(?:chỗ|bên|phía|nhóm|góc|với)\b)|"
    r"cắt(?=\s+(?:sang|qua|tới|đến|về|lên|xuống|ra|vào)\b)|cho\s+(?:(?:tôi|mình|tui)\s+)?xem|xem\s+thử|theo\s+chân|"
    r"xem(?=\s[^.!?\n]*\b(?:đang|làm\s+gì|ra\s+sao|thế\s+nào|sao\s+rồi)\b)|"
    r"quay(?=\s+(?:sang|qua|tới|đến)\s+(?:chỗ|phía|cảnh)\b))\b" + _CAMERA_TO,
    re.I,
)
# ... and back: "quay lại chỗ tôi", "về chỗ mình", "trở lại với tôi".
CAMERA_HOME_RE = re.compile(
    r"\b(?:chỗ|phía|bên|với|cảnh(?:\s+của)?|góc(?:\s+nhìn)?(?:\s+của)?)\s+(?:tôi|mình|tui|tao|tớ|chúng\s+tôi|tụi\s+mình|người\s+chơi)\b",
    re.I,
)
# "Quay lại phòng khách." with no subject: an order to the camera while it is away, the player walking otherwise.
CAMERA_RETURN_RE = re.compile(r"^(?:quay|trở)\s+(?:lại|về|trở\s+lại)\b" + _CAMERA_TO, re.I)
# Openers that say nothing about who or where: they are dropped before the sentence is read.
CAMERA_OPENER_RE = re.compile(
    r"^(?:(?:và|rồi|còn|thì|riêng|lúc\s+(?:này|đó|ấy)|khi\s+(?:đó|ấy)|bấy\s+giờ|(?:trong|cùng)\s+(?:lúc|khi)\s+(?:đó|ấy|này)|"
    r"trong\s+khi|cùng\s+lúc|song\s+song|lát\s+sau|một\s+(?:lúc|lát)\s+sau|sau\s+đó|ít\s+phút\s+sau|giờ\s+này|hiện\s+tại|"
    r"thằng|con|nhỏ|bà|ông|chị|anh|cô|cậu|bạn)\b[\s,:]*)+",
    re.I,
)
CAMERA_LOCATIVE_RE = re.compile(r"^(?:ở|tại|dưới|trên|trong|ngoài|bên|phía)\s+(?:(?:dưới|trên|trong|ngoài|bên|phía)\s+)?([^,:;\n]{2,70})", re.I)
PLAYER_SUBJECT_RE = re.compile(
    r"^(?:tôi|mình|tao|tớ|tui|chúng\s+tôi|tụi\s+(?:mình|tui|tao)|bọn\s+(?:mình|tôi|tao)|hai\s+đứa\s+(?:mình|tôi)|cả\s+(?:đám|nhóm|bọn)\s+(?:tôi|mình))\b",
    re.I,
)
# Anywhere in a sentence "mình" is mostly reflexive ("ngồi một mình", "nhìn mình trong gương"), so it is left out.
PLAYER_PRONOUN_RE = re.compile(r"\b(?:tôi|tao|tớ|tui)\b", re.I)
# "Trong khi tôi dọn bếp thì ngoài biển Vy…": the second half is a scene of its own.
MEANWHILE_RE = re.compile(r"^\W*(?:trong\s+(?:khi|lúc)|lúc)\b", re.I)
# Said from where the player is: someone is missed, waited for or guessed about, not watched.
ABSENCE_VIEW_RE = re.compile(
    r"\b(?:(?:vẫn\s+)?chưa\s+(?:thấy|về|tới|đến|quay|ra|lên|xuống)|lâu\s+(?:quá|thế|vậy|dữ|ghê)|đâu\s+(?:rồi|mất)|chắc|hình\s+như|có\s+lẽ|"
    r"không\s+biết|hổng\s+biết|chẳng\s+biết)\b",
    re.I,
)
# A text or call reaches the player where they are.
REMOTE_CUE_RE = re.compile(r"\b(?:nhắn|tin\s+nhắn|gọi\s+(?:điện|video|tới|đến|cho)|điện\s+thoại|chuông|rep|seen|inbox|màn\s+hình)\b", re.I)

# ------------------------------------------------------------------------------- what places are called (places)
PLACE_NAME_SPLIT_RE = re.compile(r"\s*[&(),;/]\s*|\s+[—–-]\s+")
# "Phòng của Ngọc Ánh & Minh Thư", "Phòng trọ của Nem — hẻm 41": who the place belongs to.
PLACE_OWNER_RE = re.compile(
    r"\b(?:phòng|nhà|trọ|căn\s+hộ|chung\s+cư|biệt\s+thự|giường)\b[^.;:]{0,30}?\bcủa\s+([^.;:—–(]{2,80})", re.I
)
ROOM_NAME_RE = re.compile(r"^(?:phòng|nhà\s+trọ|trọ|căn\s+hộ|studio|buồng|nhà\s+của)\b", re.I)
PLACE_OWNER_TAIL_RE = re.compile(r"\bcủa\s+[^—–(]{2,80}", re.I)
ROOF_RE = re.compile(r"^\s*(?:sân\s+thượng|tầng\s+thượng|mái\s+nhà)\b", re.I)
GROUND_FLOOR_RE = re.compile(r"\btầng\s+trệt\b", re.I)
FLOOR_RE = re.compile(r"\b(?:lầu|tầng)\s+(\d{1,2})\b", re.I)
# The patterns below read text that went through normalize_vi_en (lower case, no accents).
PASSAGE_RE = re.compile(r"\b(?:hanh lang|cau thang|san(?! thuong)|cong|ngoai|hem|ngo|sanh|via he)\b")
NEXT_DOOR_RE = re.compile(r"^(?:can |cai )?(?:phong|nha|can ho) (?:(?:o )?(?:ngay )?)?(?:ben canh|ke ben|ke|sat vach|ben)(?: (?:do|kia|minh|toi))?$")
STAIRS_RE = re.compile(
    r"(?:(?:di|chay|buoc|leo|phong|quay) )?"
    r"(?:(?<!\w)(?:len|xuong) (?:tren |duoi )?(?:lau|tang (?:tren|duoi|tret))(?! \d)|(?<!\w)xuong (?:duoi )?nha(?= |$)(?! \w)|(?<!\w)(?:len tren|xuong duoi)$)"
)
HOME_PHRASE_RE = re.compile(r"^(?:lai )?(?:can )?(?:phong tro|nha tro|can ho|phong ngu|phong rieng|phong|nha|tro)(?!\w)(?: rieng| ngu)?(?: cua)?")
PERSON_TITLE_RE = re.compile(r"^(?:(?:chị|anh|em|cô|bà|ông|bé|nhỏ|con|thằng|cậu|bạn|sếp|hai\s+đứa|tụi|nhóm)\s+)+", re.I)
SELF_WORD_RE = re.compile(r"^(?:minh|toi|tao|tui|to|em|anh|rieng)(?!\w)(?: (?:thoi|nghi|ngu|luon|nhe|nha))?$")
# "sang chỗ Hiển": where that person is right now.
WHERE_SOMEONE_IS_RE = re.compile(r"^(?:chỗ|bên\s+(?:cạnh\s+)?|cạnh|gặp|phía)\b", re.I)

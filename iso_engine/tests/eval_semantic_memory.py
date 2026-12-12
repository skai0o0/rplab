"""Compare keyword and optional local embeddings on independent fixtures.

Run with RPLAB_EMBEDDING_DIR set and python -B -m iso_engine.tests.eval_semantic_memory.
Each query has three labelled relevant events, unrelated visible distractors,
110 distinct later filler events and two unauthorized viewpoints.
"""

import json
import os

from iso_engine import semantic_memory
from iso_engine.event_memory import recall


CASES = [
    {
        "relevant": ["Linh tập hít thở sâu mỗi khi thấy bồn chồn.",
                     "Linh bật tiếng mưa nhỏ để đầu óc bớt căng thẳng.",
                     "Linh viết nhật ký cho lòng nhẹ lại."],
        "distractors": ["Linh trồng một cây xương rồng.", "Cánh cổng được sơn màu nâu.",
                        "Chiếc cốc bị nứt ở miệng.", "Chuyến tàu khởi hành lúc tám giờ.",
                        "Minh đang sửa một bóng đèn.", "Trong kho còn hai chiếc bàn.",
                        "Ngoài sân xuất hiện một con mèo."],
        "questions": ["Khi áp lực, Linh thường tìm cách bình tâm ra sao?", "Những thói quen nào giúp Linh thư giãn?"],
    },
    {
        "relevant": ["Mai bị dị ứng với tôm và thường nổi mẩn.",
                     "Mai ăn cua sẽ bị ngứa ngoài da.",
                     "Bác sĩ dặn Mai tránh những món có cá biển."],
        "distractors": ["Mai thích áo khoác màu vàng.", "Quán cà phê mở cửa từ sáng sớm.",
                        "Một chiếc đèn nằm dưới ghế.", "Lan mang theo một quyển sách.",
                        "Buổi họp kết thúc vào buổi trưa.", "Con đường bên sông khá vắng.",
                        "Căn phòng có hai cửa sổ."],
        "questions": ["Khi chuẩn bị bữa ăn cho Mai cần kiêng những gì?", "Các loại thực phẩm nào có thể ảnh hưởng sức khỏe của Mai?"],
    },
    {
        "relevant": ["Vy đạp xe đến trường mỗi buổi sáng.",
                     "Vy để chiếc xe đạp cạnh cổng trường.",
                     "Lốp xe đạp của Vy bị xẹp hôm thứ ba."],
        "distractors": ["Vy thích xem phim vào tối thứ bảy.", "Túi của Vy có một quyển vở.",
                        "Cửa hàng hoa ở bên kia phố.", "Minh đang học đàn.",
                        "Trên bàn có một bình nước.", "Bức tường mới sơn màu trắng.",
                        "Lan ghé thư viện vào trưa nay."],
        "questions": ["Phương tiện đi học của Vy có đặc điểm gì?", "Việc đi lại tới lớp của Vy diễn ra thế nào?"],
    },
]


def _entry(turn, text, witnesses):
    return {"speaker": "user", "turn_id": turn, "events": [{"actor_id": "user", "kind": "speech",
            "text": text, "witnesses": list(witnesses), "clock": {"mode": "day_counter", "day": 1, "hour": 9, "minute": 0}}]}


def _score():
    stats = {"queries": 0, "relevant_total": 0, "relevant_in_top_5": 0, "returned": 0,
             "false_positives": 0, "leaks": 0, "unauthorized_queries": 0}
    for case in CASES:
        history = [_entry(i + 1, text, ("user", "vy")) for i, text in enumerate(case["relevant"])]
        history.extend(_entry(i + 4, text, ("user", "vy", "tuan")) for i, text in enumerate(case["distractors"]))
        history.extend(_entry(i, f"Một hộp giấy được chuyển tới bàn số {i}.", ("user", "vy", "tuan"))
                       for i in range(11, 121))
        for question in case["questions"]:
            stats["queries"] += 1
            stats["relevant_total"] += len(case["relevant"])
            result = recall(history, ["vy"], question)[:5]
            relevant = sum(item["turn_id"] in (1, 2, 3) for item in result)
            stats["relevant_in_top_5"] += relevant
            stats["returned"] += len(result)
            stats["false_positives"] += len(result) - relevant
            for viewers in (["tuan"], ["vy", "tuan"]):
                denied = recall(history, viewers, question)[:5]
                stats["unauthorized_queries"] += 1
                stats["leaks"] += sum(item["turn_id"] in (1, 2, 3) for item in denied)
    stats["precision_at_5"] = stats["relevant_in_top_5"] / (stats["queries"] * 5)
    stats["recall_at_5"] = stats["relevant_in_top_5"] / stats["relevant_total"]
    return stats


def evaluate():
    path = os.environ.pop("RPLAB_EMBEDDING_DIR", None)
    try:
        keyword = _score()
        if not path:
            return {"keyword": keyword, "semantic_backend": "not configured", "semantic": None}
        os.environ["RPLAB_EMBEDDING_DIR"] = path
        if semantic_memory.similarities("test", ["test"]) is None:
            return {"keyword": keyword, "semantic_backend": "unavailable", "semantic": None}
        return {"keyword": keyword, "semantic_backend": "active", "semantic": _score()}
    finally:
        if path is None:
            os.environ.pop("RPLAB_EMBEDDING_DIR", None)
        else:
            os.environ["RPLAB_EMBEDDING_DIR"] = path


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))

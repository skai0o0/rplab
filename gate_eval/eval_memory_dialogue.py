"""Compare top-five Writer recall on a fixed Vietnamese group conversation.

Run python -B -m gate_eval.eval_memory_dialogue with an optional local
RPLAB_EMBEDDING_DIR. No API, session files or network access are needed.
"""
import json
import math
import os
import time
from unittest.mock import patch

from iso_engine import semantic_memory
from iso_engine.event_memory import recall


# Each exchange has two private answers, a public near miss and two ways of
# asking for both answers. Labels use event identity, not token overlap.
SCENES = [
    ("phà", "Chuyến phà cuối rời bến lúc chín giờ tối.",
     "Vé phà mua ở quầy sát gốc me, nhớ mang tiền lẻ nha.",
     "Tớ gặp bác lái phà ở chợ cá hồi sáng.",
     "Cậu nhắc lại giờ phà cuối và chỗ mua vé được không?",
     "Tối nay muốn qua sông thì phải tới đâu trả tiền và đi trễ nhất lúc mấy giờ?"),
    ("mèo", "Con mèo mun nhà tớ chỉ chịu ăn cá hấp thôi.",
     "Tối ngủ nhớ lót cái khăn xanh vào ổ cho mèo mun nhé.",
     "Mèo mướp bên nhà cô Tư mê cá khô lắm.",
     "Chăm mèo mun thì cho ăn gì và lót ổ bằng gì?",
     "Trông hộ bé đen nhà cậu thì chuẩn bị bữa với chỗ ngủ ra sao?"),
    ("sân khấu", "Lên sân khấu tớ sẽ đeo chiếc mặt nạ giấy.",
     "Đến đoạn chào khán giả thì đưa tớ bó hoa hướng dương.",
     "Chiều qua bọn mình quét sàn sân khấu rồi.",
     "Nhắc tớ hai món cần mang lên sân khấu lúc diễn và lúc chào khán giả nhé.",
     "Mở màn cậu che mặt bằng gì, kết thúc tiết mục thì tớ trao gì?"),
    ("bánh", "Bánh sinh nhật của bà nhớ đặt vị trà xanh.",
     "Nhờ tiệm ghi trên bánh câu ‘Bảy mươi vẫn mê đi chơi’ nha.",
     "Bánh sinh nhật của Tuấn năm ngoái phủ đầy sô cô la.",
     "Bánh sinh nhật của bà vị gì, ghi câu nào ấy nhỉ?",
     "Mừng thọ thì dặn thợ làm hương nào với viết lời chúc ra sao?"),
    ("đĩa", "Đĩa nhạc mượn của Hân nằm dưới chồng báo cũ.",
     "Vỏ đĩa tớ nhét trong ngăn ngoài ba lô rồi.",
     "Hân bảo cái đĩa sứ trắng ấy sứt cạnh rồi đấy.",
     "Cái đĩa nhạc của Hân và vỏ đĩa cất đâu rồi?",
     "Trước khi trả album đã mượn, tớ tìm bản thu với hộp đựng ở đâu?"),
    ("vườn", "Góc vườn bên trái tớ vừa gieo hạt cải.",
     "Bên phải vườn có mấy luống cà chua mới trồng.",
     "Bên phải cổng vườn có người bán nước mía.",
     "Hai bên vườn trồng rau gì thế, bên trái với bên phải ấy?",
     "Mảnh đất sau nhà được chia ra canh tác những loại cây nào nhỉ?"),
]


def conversation():
    history, questions, private = [], [], set()

    def add(text, whisper=False):
        turn = len(history) + 1
        audience = ["user", "vy"] if whisper else ["user", "vy", "tuan"]
        event = {"actor_id": "user", "kind": "whisper" if whisper else "speech",
                 "text": text, "witnesses": audience}
        history.append({"speaker": "user", "turn_id": turn, "events": [event]})
        return turn

    for topic, first, second, nearby, direct, alternate in SCENES:
        gold = {add(first, True), add(second, True)}
        private.update(gold)
        add(nearby)
        questions.extend([(topic, direct, gold), (topic, alternate, gold)])
    for i in range(1, 51):
        add(f"Tới lượt số {i} rồi, cả nhóm đoán hình đi nào!")
        add(f"Đáp án vòng {i} để cuối buổi công bố luôn nhé.")
    return history, questions, private


def measure(repeats=3):
    history, questions, private = conversation()
    samples, rows = [], []
    for topic, query, gold in questions:
        for _ in range(repeats):
            start = time.perf_counter_ns()
            items = recall(history, ["vy"], query)
            samples.append((time.perf_counter_ns() - start) / 1e6)
        hits = sum(item["turn_id"] in gold for item in items)
        leaks = 0
        for viewers in (["tuan"], ["vy", "tuan"]):
            denied = recall(history, viewers, query)
            leaks += int(any(item["turn_id"] in private for item in denied))
        rows.append({"topic": topic, "query": query, "hits": hits, "gold": len(gold),
                     "wrong": len(items) - hits, "leaks": leaks})
    samples.sort()
    totals = {k: sum(row[k] for row in rows) for k in ("hits", "gold", "wrong", "leaks")}
    return {**totals, "denied_queries": len(rows) * 2, "samples": len(samples),
            "p50_ms": round(samples[math.ceil(len(samples) * .50) - 1], 2),
            "p95_ms": round(samples[math.ceil(len(samples) * .95) - 1], 2), "rows": rows}


def evaluate():
    with patch.dict(os.environ, RPLAB_EMBEDDING_DIR=""):
        keyword = measure()
    result = {"keyword": keyword, "semantic": None, "backend": "not configured"}
    if os.environ.get("RPLAB_EMBEDDING_DIR", "").strip():
        if semantic_memory.similarities("thử", ["thử"]) is None:
            result["backend"] = "unavailable"
        else:
            result.update(backend="active", semantic=measure())
    return result


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))

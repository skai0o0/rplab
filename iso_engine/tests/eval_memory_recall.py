"""Offline keyword recall evaluation on explicitly labelled fixtures.

Run python -B -m iso_engine.tests.eval_memory_recall. Results describe these
fixtures and should not be treated as a general benchmark of model quality.
"""

import json

from iso_engine.event_memory import recall


CASES = [
    {"claim": "Mã là HOA-17", "queries": ["mã là gì", "mã số trước đó", "code trước đó", "nhớ mã giúp mình"],
     "no_key": ["ký hiệu bí mật trước đó"], "distractors": ["Mã bưu kiện màu cam", "Mã bưu phẩm đã cũ", "Mã chuyến tàu bị mờ", "Mã kho lưu ở đây", "Mã hàng ghi trên giấy", "Mã cửa ở trên bàn"]},
    {"claim": "Màu áo là xanh", "queries": ["màu áo là gì", "áo màu nào", "nhắc màu áo", "màu của áo"],
     "no_key": ["trang phục có sắc gì"], "distractors": ["Màu tường sáng", "Màu túi đậm", "Áo treo trước cửa", "Áo nằm trên ghế", "Màu ghế đã cũ", "Áo đặt cạnh bàn"]},
    {"claim": "Tên quán là Sen", "queries": ["tên quán là gì", "quán tên nào", "nhớ tên quán", "tên của quán"],
     "no_key": ["tiệm có danh xưng gì"], "distractors": ["Tên trường trên bảng", "Tên người trên giấy", "Quán mở buổi sáng", "Quán cạnh cầu", "Tên đường đã đổi", "Quán bán đồ ăn"]},
    {"claim": "Nem đang ở thư viện", "queries": ["Nem ở đâu", "Nem tại thư viện", "Nem đang đâu", "thư viện có ai"],
     "no_key": ["vị trí nhân vật hiện giờ"], "distractors": ["Nem chào mọi người", "Thư viện mở sáng", "Nem mặc áo xanh", "Thư viện có sách", "Nem cầm bút", "Thư viện đóng cửa"]},
]


def _message(turn, text, witnesses):
    return {"speaker": "user", "turn_id": turn, "events": [{
        "actor_id": "user", "kind": "whisper", "text": text,
        "witnesses": witnesses, "observers": [], "clock": {"day": 1, "hour": 8}}]}


def _empty():
    return {"queries": 0, "hits": 0, "correct_results_in_top_5": 0,
            "results_returned": 0, "false_positives": 0, "permission_leaks": 0,
            "forbidden_viewer_queries": 0}


def evaluate():
    groups = {"shared_key": _empty(), "no_shared_key": _empty()}
    for case in CASES:
        claim = case["claim"]
        history = [_message(1, f'Tôi nói với Vy “{claim}”', ["user", "vy"])]
        history.extend(_message(i + 2, text, ["user", "vy", "tuan"])
                       for i, text in enumerate(case["distractors"]))
        history.extend(_message(turn, "Tôi chào mọi người", ["user", "vy", "tuan"])
                       for turn in range(8, 108))
        for group, questions in (("shared_key", case["queries"]), ("no_shared_key", case["no_key"])):
            scores = groups[group]
            for question in questions:
                scores["queries"] += 1
                found = recall(history, ["vy"], question)
                relevant = sum(item["turn_id"] == 1 for item in found[:5])
                scores["hits"] += int(relevant > 0)
                scores["correct_results_in_top_5"] += relevant
                scores["results_returned"] += len(found[:5])
                scores["false_positives"] += len(found[:5]) - relevant
                for viewers in (["tuan"], ["vy", "tuan"]):
                    hidden = recall(history, viewers, question)
                    scores["forbidden_viewer_queries"] += 1
                    scores["permission_leaks"] += sum(claim in item["text"] for item in hidden[:5])
    for scores in groups.values():
        scores["hit_at_5"] = scores["hits"] / scores["queries"] if scores["queries"] else 0
    return groups


if __name__ == "__main__":
    print(json.dumps(evaluate(), ensure_ascii=False, indent=2))

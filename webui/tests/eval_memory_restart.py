"""Evaluate scoped recall through SQLite reload and the memory endpoint.

Run python -B -m webui.tests.eval_memory_restart. Set RPLAB_EMBEDDING_DIR
before running to compare the optional local backend on the frozen fixture.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

CASES = [
    {"query": "Điều gì giúp cô ấy lấy lại bình tĩnh?", "gold": [
        "Hương đếm nhịp thở chậm khi bối rối.",
        "Hương nghe tiếng mưa để dịu cảm giác căng thẳng."], "distractors": [
        "Hương trồng một cây xương rồng.", "Cửa sổ phòng khách mới sơn màu nâu.",
        "Chiếc cốc sứ bị nứt ở miệng.", "Chuyến tàu rời ga lúc tám giờ.",
        "Minh đang sửa một bóng đèn.", "Trong kho có hai chiếc bàn gỗ.",
        "Ngoài sân xuất hiện một con mèo." ]},
    {"query": "Thực phẩm nào khiến người này khó chịu?", "gold": [
        "Lan nổi mề đay sau khi ăn tôm.",
        "Cua làm Lan ngứa ran."], "distractors": [
        "Lan thích áo khoác màu vàng.", "Quán nước mở cửa từ sáng sớm.",
        "Một chiếc đèn nằm dưới ghế dài.", "Minh mang theo quyển sách bìa xanh.",
        "Buổi họp kết thúc vào buổi trưa.", "Con đường bên sông khá vắng.",
        "Căn phòng có hai cửa sổ." ]},
    {"query": "Lúc bầu trời trút nước, chỗ nào cất vật che chắn?", "gold": [
        "Quân để chiếc ô trong hộc tủ cạnh lối ra.",
        "Tấm áo mưa nằm trong giỏ xe của Quân."], "distractors": [
        "Quân mua một đôi giày thể thao mới.", "Bức tường phía bắc phủ rêu xanh.",
        "Một quyển truyện đặt trên ghế gỗ.", "Cô giáo viết bài tập lên bảng.",
        "Chiếc xe tải dừng cạnh nhà ga.", "Ngoài hiên có chậu hoa giấy.",
        "Hộp bánh nằm trên kệ bếp." ]},
    {"query": "Phương thức nào tạo hiệu quả khi chuẩn bị bài?", "gold": [
        "Bảo học bằng cách vẽ sơ đồ bằng tay.",
        "Bảo ghi nhớ tốt hơn khi tự thuyết trình lại."], "distractors": [
        "Bảo chơi cầu lông vào chiều thứ bảy.", "Trên bàn có bình nước bằng thủy tinh.",
        "Lan ghé thư viện vào giữa trưa.", "Một con chim sẻ đậu trên mái nhà.",
        "Chiếc áo len được gấp cạnh cửa.", "Người bán hàng đóng quầy lúc sáu giờ.",
        "Cánh cổng trường sơn màu trắng." ]},
    {"query": "Vật chuyển phát được mở khóa ra sao?", "gold": [
        "Vy đặt bí số của tủ thư là 47-19.",
        "Con số xác nhận hộc thư mang nhãn 47-19."], "distractors": [
        "Vy thường uống nước lọc sau khi chạy.", "Một chiếc xe đạp dựa vào hàng rào.",
        "Bưu tá nghỉ chân dưới tán cây.", "Mái hiên nhà kế bên vừa sửa xong.",
        "Tấm lịch treo tường chỉ ngày thứ hai.", "Minh cất chìa khóa trong ngăn kéo.",
        "Ánh đèn ngoài phố bật lên lúc tối." ]},
]
FILLER = "Buổi sáng yên ả, người qua đường chào nhau bên hàng cây."


def create_fixtures(db_path):
    from webui.tests.test_group_turn_commit import server
    from iso_engine.event_memory import _tokens

    pack = {"format": "world-v2", "cast": [{"char_id": "vy"}, {"char_id": "tuan"}],
            "characters": {"vy": {"meta": {"name": "Vy"}}, "tuan": {"meta": {"name": "Tuấn"}}}}
    state = {"simulation_enabled": True, "simulation_revision": 0, "relationships": {"edges": {}}}
    with patch.object(server.db, "DB_PATH", str(db_path)):
        for number, case in enumerate(CASES):
            if any(_tokens(case["query"]) & _tokens(text) for text in case["gold"]):
                raise AssertionError("Frozen question overlaps relevant terms")
            history = []
            def add(text, witnesses):
                event = {"actor_id": "user", "kind": "speech", "text": text, "witnesses": witnesses,
                         "observers": [], "clock": {"mode": "day_counter", "day": 1, "hour": 8, "minute": 0}}
                history.append({"speaker": "user", "turn_id": len(history) + 1, "events": [event]})
            for text in case["gold"]:
                add(text, ["user", "vy"])
            for text in case["distractors"]:
                add(text, ["user", "vy", "tuan"])
            for index in range(110):
                add(f"{FILLER} Tin sinh hoạt số {index}.", ["user", "vy", "tuan"])
            server.db.upsert_session(f"semantic-fixture-{number}", "group", "External semantic QA",
                                     pack, state, history)


def measure(db_path, mode):
    from webui.tests.test_group_turn_commit import server
    from iso_engine import semantic_memory
    from iso_engine.event_memory import recall

    if mode == "keyword":
        os.environ.pop("RPLAB_EMBEDDING_DIR", None)
    backend = (semantic_memory.similarities("một câu thử", ["đoạn văn thử"]) is not None
               if mode == "semantic" else False)
    if mode == "semantic" and not backend:
        return {"backend_active": False, "cases": [], "reason": "model unavailable"}
    server.db.DB_PATH = str(db_path)

    def endpoint(session_id, viewer, query):
        handler = object.__new__(server.Handler)
        handler.path = "/api/group/memories"
        payload = {"session_id": session_id, "viewer": viewer, "query": query}
        handler._body = lambda: json.dumps(payload, ensure_ascii=False).encode("utf-8")
        response = {}
        handler._json = lambda body, code=200: response.update(body=body, code=code)
        handler.do_POST()
        if response.get("code") != 200:
            raise RuntimeError(f"memory endpoint status {response.get('code')}")
        return response["body"]["memories"][:5]

    rows = []
    for number, case in enumerate(CASES):
        session_id = f"semantic-fixture-{number}"
        session = server.db.get_session(session_id)
        expected = {1, 2}
        vy = endpoint(session_id, "vy", case["query"])
        tuan = endpoint(session_id, "tuan", case["query"])
        joint = recall(server.group.rp_history(session["history"]), ["vy", "tuan"], case["query"], recent=20)[:5]
        hits = sum(item["turn_id"] in expected for item in vy)
        rows.append({"query": case["query"], "expected_turn_ids": sorted(expected),
                     "viewer_turn_ids": [item["turn_id"] for item in vy], "hits": hits,
                     "returned": len(vy), "false_positives": len(vy) - hits,
                     "tuan_gold_leaks": sum(item["turn_id"] in expected for item in tuan),
                     "joint_gold_leaks": sum(item["turn_id"] in expected for item in joint)})
    keys = ("hits", "returned", "false_positives", "tuan_gold_leaks", "joint_gold_leaks")
    return {"backend_active": backend, "cases": rows,
            "totals": {key: sum(row[key] for row in rows) for key in keys}, "gold_total": 10}


def run_child(db_path, mode):
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if mode == "keyword":
        env.pop("RPLAB_EMBEDDING_DIR", None)
    process = subprocess.run([sys.executable, "-B", "-m", "webui.tests.eval_memory_restart",
                              "--measure", str(db_path), mode],
                             env=env, capture_output=True, text=True, encoding="utf-8",
                             timeout=180, check=True)
    return json.loads(process.stdout)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--measure" and sys.argv[3] in ("keyword", "semantic"):
        print(json.dumps(measure(sys.argv[2], sys.argv[3]), ensure_ascii=False))
        return
    if len(sys.argv) != 1:
        raise SystemExit("Run without arguments")
    with tempfile.TemporaryDirectory(prefix="rplab-semantic-independent-") as temporary:
        db_path = Path(temporary) / "fixtures.sqlite"
        create_fixtures(db_path)
        keyword = run_child(db_path, "keyword")
        semantic = run_child(db_path, "semantic") if os.environ.get("RPLAB_EMBEDDING_DIR", "").strip() else {
            "backend_active": False, "cases": [], "reason": "not configured"}
        repeat = run_child(db_path, "keyword")
        if repeat != keyword:
            raise AssertionError("Keyword results differ after restart")
        print(json.dumps({"keyword": keyword, "semantic": semantic, "keyword_repeat_identical": True},
                         ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()

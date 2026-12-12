# Báo cáo cleanup RP Lab V2

Baseline là `origin/main` tại [`0762e82`](https://github.com/skai0o0/rplab/commit/0762e82102658ff9de09925124745150069f8679). GitHub có hai commit mới hơn checkout gốc `a2b5bf3`. `db33dc9` thêm agy-byom, fallback Writer và tùy chọn model Decision/Extractor. `0762e82` sửa đồng hồ, địa điểm, trạng thái nhân vật và sidebar sau lượt nhóm. Công việc diễn ra trên nhánh `codex/rplab-legacy-cleanup` trong worktree riêng, vì checkout gốc có cả thay đổi tracked và file chưa track.

## Các nhóm đã dọn

| Nhóm | Thay đổi và bằng chứng |
| --- | --- |
| Thử nghiệm ở gốc repo | Xóa 19 file gồm `cmp_ds_off.json`, `cmp_ds_on.json`, `cmp_gem.json`, `compare_3way.md`, `compare_notes.md`, `focus_lines.json`, `focus_notes.md`, `focus_v1_high.json`, `focus_v1_medium.json`, `focus_v2_medium.json`, `log_ds_off.txt`, `log_ds_on.txt`, `log_f1h.txt`, `log_f1m.txt`, `log_gem.txt`, `scene.json`, `scene_notes.md`, `scene_transcript.md`, `script_lines.json`. Nhóm này là snapshot chat, log, transcript, ghi chú và input dành riêng cho các đợt thử thủ công. Tìm tên trong file tracked và rà các cơ chế load động cho thấy các tham chiếu nằm trong cụm ghi chú, ví dụ CLI và hướng dẫn SillyTavern. WebUI và suite hiện tại dùng fixture trong `samples/` và dữ liệu mock. |
| Gate eval | Xóa `gate_eval/v1_run1.log`, `v1_run2.log`, `v1_run3.log`, `v2_run1.log`. Đây là progress, token và latency ghi khi replay. Builder glob `*_run*.json`, còn evaluator đọc `dataset.json`. Giữ JSON đầu vào và `results.json` để tái lập và đối chiếu bảng 24 mẫu đã công bố trong README. Số liệu chi tiết trong log cũ vẫn có trong lịch sử Git. |
| WebUI | Xóa `webui/server.py:SCAN_DEPTH`, `webui/index.html:isV2Pack`, `webui/index.html:fillUser` và `webui/editor.html:esc`. Rà cả khai báo, caller Python, HTML inline, handler và tham chiếu động. Những hàm cùng tên còn được gọi ở các trang khác vẫn được giữ. Scan depth hiệu lực nằm ở `turn_pipeline.compile_turn`, `lore.activate` và tùy chọn request. |
| Cô lập kiểm thử ISO | Fixture `iso_engine/tests/test_mvp_engine.py` trỏ `db.DEFAULT_DB_PATH` vào DB tạm và khôi phục bằng cleanup. Tra cứu asset ở ca intrusion đi qua catalog mà không truyền `db_path`, nên trước đó có thể mở DB mặc định. |
| Cấu hình và tài liệu | Thêm ignore cho output session `/scene.json` của ví dụ CLI và `/gate_eval/*.log`. Đổi ví dụ `st_presets/README.md` thành `new` rồi `dump` với session tự tạo. Bốn tài liệu trong `docs/` mô tả implementation hiện hành. |

Số dependency bị loại bỏ là 0. Đồ thị import nội bộ ở mức module của WebUI và ISO không có vòng. Một số import trong hàm, như lookup catalog và DB của ISO, vẫn được thực thi qua các đường runtime. WebUI dùng thư viện chuẩn Python và JavaScript trình duyệt. Manifest duy nhất là `iso_engine/web/package.json`, chỉ đặt chế độ ES module, và không có lockfile. Vendor Three.js còn được test ISO tham chiếu. Không có manifest môi trường mẫu được track. [ARCHITECTURE_CURRENT.md](ARCHITECTURE_CURRENT.md) liệt kê các tên biến đang dùng và thứ tự nạp. Các file trên đĩa của phiên thật, các cấu hình model, template mặc định và override người dùng vẫn thuộc các điểm sở hữu cũ.

## Phân loại theo nhóm

| Nhóm | Phân loại | Cơ sở |
| --- | --- | --- |
| `webui/server.py`, `turn_pipeline.py`, `turn_writer.py`, `group.py`, `turn_state.py`, `rpformat.py` | CORE | Handler gọi trực tiếp pipeline, compile, render, state và import. Preview, replay và turns dùng chung các giai đoạn. |
| `webui/lore.py`, `prompts.py`, prompt JSON, `judge.py`, `translator.py`, `commands.py` | CORE / ACTIVE | Có caller theo định tuyến hoặc tùy chọn. Prompt Studio còn đọc registry và override toàn phần. |
| `webui/db.py`, HTML, launcher, samples, converter `formats/` | ACTIVE | Có endpoint, entry point, fixture hoặc CLI đọc trực tiếp. Card mẫu tham chiếu qua ID được resolve từ đĩa. |
| `webui/tests/`, `.agents/skills/`, tài liệu và `.gitignore` | SUPPORT | Regression, authoring, vận hành và hướng dẫn. |
| `rp_chat.py`, card gốc, `st_presets/` | SUPPORT | CLI và preset SillyTavern có đầu vào riêng, còn có hướng dẫn và có thể chạy offline ở `new/show/dump`. |
| `gate_eval/*.py` và dữ liệu JSON | SUPPORT | Công cụ nghiên cứu có glob đọc run, dataset và kết quả nghiên cứu. Hai script có gọi provider nếu chạy live. Chúng vẫn dùng quy ước `.env` của công cụ cũ và có thể ghi đè dataset/kết quả khi được chạy chủ đích. |
| Route cũ và nâng v1, state projection, localStorage migrate, fallback trace file | LEGACY / ACTIVE | Route cũ còn là hợp đồng HTTP. Dữ liệu import và phiên cũ có fixture và caller. `server.translator` còn được test lấy qua `getattr`, nên phép dò import tĩnh không đủ để bỏ. Độ phủ người dùng ngoài repo chưa rõ. |
| `iso_engine/*.py`, asset catalog, export kit, test MVP | EXPERIMENTAL | Chạy độc lập với WebUI. Có test cho compiler, pathfinding, state, prefetch, asset và SQLite. |
| `iso_engine/web/`, test E2E và các asset chưa đầy đủ | EXPERIMENTAL / UNKNOWN | File vendor và các endpoint được E2E tham chiếu. Một số server, launcher, renderer và world sample cần thiết vắng mặt trong baseline. |
| Hiện vật đã liệt kê và khai báo đã xóa | DEAD | Bằng chứng theo từng nhóm ở trên. |

## Kết quả xác minh

| Kiểm tra | Baseline | Sau cleanup |
| --- | --- | --- |
| `python -B -m unittest discover -s webui/tests` | 56/56 đạt | 56/56 đạt. |
| ISO MVP `python -B iso_engine/tests/test_mvp_engine.py` | 11/11 đạt khi hướng DB mặc định sang temp. Chạy thử khi sandbox chặn đường DB mặc định tạo failure ở ca intrusion. | 11/11 đạt với fixture tự cô lập. Kiểm riêng intrusion đạt, hash DB mặc định trong worktree và đường dẫn sau test giữ nguyên. |
| ISO full `python iso_engine/tests/run_e2e.py --all` | 89 ca, 5 failure và 58 error. | 89 ca, 5 failure và 58 error như baseline. Kiểm cô lập WebUI và DB đạt. |
| Startup WebUI với SQLite tạm | HTTP 200 tại `/`, `/group`, `/editor`, `/prompts`, `/api/prompts`, `/api/group/sample`, `/api/db/sessions`. | Cả 7 tuyến HTTP 200. |
| Python compile, `node --check` trên JS inline bốn trang | Đạt | Đạt. |
| Group sidebar, browser headless và mock SSE | 5/5 nhóm tình huống đạt trên Chrome headless, dùng scratch harness với cùng assertions. | 5/5 nhóm tình huống đạt với cùng fixture và adapter Chrome. |
| CLI CCv3 `new/show/dump` | `new/show/dump` chạy từ archive với session tạm. | Session JSON, `show` và `dump` trùng từng byte. Ignore cho `scene.json` và log gate hoạt động. |

### Đối chiếu prompt, routing và state

- So bản archive `0762e82` với worktree bằng fixture `samples/dai_hoc_ben_nghe_world.json` và SQLite tạm. Năm ca gồm gọi trực tiếp một nhân vật, world đã giảm còn một NPC, scene nhóm, lượt `npc_chain` và tiếp diễn im lặng/narrator. Cả năm ca có cùng ba message, cùng Writer options và request body OpenAI, cùng snapshot state. Token floor cho cấu hình thử là 2.000. Save/load/resume trên DB tạm đạt ở cả hai bản.
- Kiểm cấu trúc riêng với hai NPC có mục tiêu đối lập, một fact đã biết, một fact ẩn và một lượt nhắn riêng ngoài phạm vi nhân chứng. Prompt scene giữ cả hai mục tiêu. Prompt Vy có fact được phép biết, bỏ fact riêng của Khánh và chứa chỉ dẫn về lượt Vy vắng mặt. Hai bản prompt có cùng SHA-256 `cc7894ff500e2150367d34baf4d86d00de7a9254db7ad75ea99e65445e87b4ec`.
- `test_routing.py` và `test_location_routing.py` kiểm chọn người nói, queue, không mời người vắng mặt, đổi địa điểm và tránh nhầm lời nói với hành động. `test_post_render_state.py`, `test_relationship_state.py` và `test_turn_relationships.py` kiểm clock, mood, directed edges, evidence của memory và đồng bộ state cũ.
- `test_provider_routing.py` kiểm streaming, lỗi, retry, Extractor và Writer fallback. `test_group_turn_commit.py` kiểm thứ tự SSE, không chốt khi lỗi/stream dở, giữ summary chờ và dùng chung writer/gate/translation trong replay. Kiểm save/load/resume ghi rồi đọc lại pack/state/history và turn count trên DB tạm.
- WebUI chạy trực tiếp từ source, nên các cổng kiểm ở đây là compile Python, kiểm cú pháp JavaScript, test và startup. Repo không khai báo bước build WebUI, trình type check hoặc lint.

Các failure ISO có sẵn gồm `test_t1_f01`, `test_t1_f18`, `test_t1_f19`, `test_t1_f20` và `test_t1_f21`. Ca đầu yêu cầu entry point độc lập. Các ca frontend yêu cầu `iso_renderer.js`, `voxel_studio.js` và `ui.js`. Phần lớn error đến từ `ModuleNotFoundError` khi bộ E2E khởi động `iso_engine/server.py`. Runner còn gặp các tệp vắng mặt như `Iso_Engine.bat`, `web/index.html` và `samples/biet_thu_mua_ngau.json`.

## Giới hạn và vấn đề ngoài phạm vi

- Kết quả offline kiểm tra state, routing và prompt/params ở các scenario đã chạy. Chất lượng văn xuôi, giọng qua phiên dài, hành vi model ở lỗi provider thật và kết quả gate live cần môi trường có model và thiết lập phù hợp.
- Với ISO, các thiếu hụt của checkout được ghi theo baseline. Xem [MERGE_READINESS.md](MERGE_READINESS.md) cho ranh giới state, provider, memory, prompt và rủi ro tích hợp Chronicle.
- Session thật cần được kiểm tra bằng bản sao có quyền truy cập phù hợp nếu muốn chứng nhận cho từng phiên cụ thể. Đợt này kiểm fixture và DB tạm, bao gồm các đường tương thích có sẵn trong test.

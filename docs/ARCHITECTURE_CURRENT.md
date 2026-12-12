# Kiến trúc RP Lab V2 hiện tại

Phạm vi là WebUI trong checkout dựa trên [`0762e82`](https://github.com/skai0o0/rplab/commit/0762e82102658ff9de09925124745150069f8679), cùng các công cụ chạy riêng còn có trong repo. Hai commit mới trên nhánh GitHub lần lượt thêm tuyến agy-byom và fallback Writer (`db33dc9`), rồi đồng bộ đồng hồ, vị trí và trạng thái nhân vật nhóm (`0762e82`).

## Entry point và hợp đồng HTTP

Chạy `python webui/server.py --port 7861` từ gốc repo, hoặc mở [RP_Lab.bat](../webui/RP_Lab.bat) trong thư mục `webui`. `server.main` khởi tạo SQLite rồi chạy `ThreadingHTTPServer`. Host mặc định là `127.0.0.1`. Python dùng thư viện chuẩn. Bốn trang HTML có CSS và JavaScript inline, được server trả trực tiếp. WebUI không có bước bundle, manifest phụ thuộc, lockfile, lint hay type check được cấu hình trong commit này.

| Entry point hoặc nhóm API | Trách nhiệm và caller |
| --- | --- |
| `/`, `/group` | [index.html](../webui/index.html) dựng chat đơn, [group.html](../webui/group.html) dựng chat nhóm, theo dõi stream và lưu phiên. |
| `/editor`, `/prompts` | [editor.html](../webui/editor.html) tạo world và mở phiên nhóm. [prompts.html](../webui/prompts.html) đọc và ghi registry qua `/api/prompts`. |
| `POST /api/group/turn` | Đường xử lý lượt chung của chat đơn và nhóm. |
| `POST /api/group/command`, `/api/group/preview`, `/api/group/replay` | Lệnh OOC, xem prompt, và A/B replay. Preview và replay chia sẻ định tuyến và biên dịch context, replay cũng chia sẻ Writer. |
| `/api/single/{load,card}`, `/api/group/{load,card,bootstrap,sample,sample_world}`, `/api/lorebook` | Import và khởi tạo. Các tuyến sample phân giải dữ liệu trong `samples/`. |
| `/api/db/*`, `/api/group/trace` | Liệt kê, đọc, ghi, đổi tên, xóa phiên, settings, lorebooks, world của Editor và trace lượt. |
| `/api/status`, `/api/models` | Khả năng provider và danh mục model. Status có thể thử kết nối agy-byom. |
| `POST /api/card`, `/api/preview`, `/api/chat` | HTTP tương thích cũ, có parser và prompt builder riêng trong `server.py`. Các trang hiện hành dùng nhóm API phía trên. |

## Vòng đời lượt

1. Trình duyệt gửi `pack`, `state`, `history`, `options`, `lorebooks` và thông tin nguồn lượt, chỉ định người nói hoặc kênh nếu có. [server.Handler._group_turn](../webui/server.py) chuẩn hóa state, nối tin người dùng và giữ bản dùng cho trace. Với lượt tiếp diễn được kích hoạt trong UI, source có thể là `npc_chain`.
2. [turn_pipeline.route_turn](../webui/turn_pipeline.py) gọi `group.direct` để phân giải kênh, đối tượng, presence, vị trí, thời gian, chủ đề và speaker. Khi Decision lỗi, tuyến dự phòng dùng lời gọi tên và thành viên kênh. Lượt người dùng chạy `group.apply_pre_render_updates` và ghi nhân chứng vào tin mới.
3. `turn_pipeline.compile_turn` kích hoạt lorebook với tùy chọn quét và ngân sách, rồi gọi `group.compile_context_4zones`. Translator có thể bổ sung chỉ dẫn pivot cho Writer.
4. [turn_writer.render_turn](../webui/turn_writer.py) gọi adapter theo provider, có tuyến fallback, dịch, kiểm định và sửa bản nháp tùy cấu hình. Adapter trong [server.py](../webui/server.py) chuyển streaming provider thành các event nội bộ.
5. `group.update_state` đọc bản trả lời cuối và áp dụng hậu quả được kiểm soát ở [turn_state.py](../webui/turn_state.py). Khi cả nội dung và state mới đã sẵn sàng, SSE `commit` mang `state`, `info` và `turn`. Nội dung stream trước commit là bản đang hiển thị. Nếu lượt thiếu commit, UI khôi phục bản đã chốt và bỏ lượt dở. Trang nhóm có thể dùng state trước render để tạm cập nhật sidebar. `next_speaker` có thể khiến UI gọi lượt NPC tiếp theo.
6. UI lưu `pack/state/history` qua endpoint session. Server có thể ghi trace sau commit và xếp việc tóm tắt chạy nền. Job tóm tắt theo session trong RAM, được trộn vào lần xử lý tiếp theo thích hợp. Ghi trace và ghi session là hai thao tác riêng.

## Sở hữu dữ liệu

| Dữ liệu | Nơi tạo, chuẩn hóa và lưu |
| --- | --- |
| Character và world | [rpformat.py](../webui/rpformat.py) nạp `char-v2`, `world-v2`, nâng v1, giải quyết tham chiếu card trên đĩa và chuyển CCv3. `build_single_world_pack` đưa card đơn vào cùng runtime world. [formats/](../formats/) chứa CLI chuyển CC và schema char v1. |
| State động | Backend tạo snapshot qua `bootstrap_session`, đồng bộ trường tương thích qua `sync_legacy_state`, tính state mới trong `group` và `turn_state`. State gồm `clock`, `locations`, `entities`, `active_channel`, directed relationship edges, facts, summaries và hàng đợi. |
| History và giao dịch lượt | Browser giữ snapshot đã commit, với speaker, content, channel, witnesses và turn ID. SQLite là nơi lưu phiên qua API. Các khóa localStorage và nhánh migrate vẫn phục vụ browser khởi động lại và dữ liệu cũ. |
| SQLite WebUI | [db.init_db](../webui/db.py) dùng SQLite WAL và `CREATE TABLE IF NOT EXISTS` cho `sessions`, `settings`, `lorebooks`, `editor_worlds`, `traces`. Session lưu `pack_json/state_json/history_json` cùng metadata. Đường mặc định là `webui/data/rplab.db`. |
| Công cụ debug | [prompts.py](../webui/prompts.py) hình thành trace, tách zone, hash prompt prefix và state diff. Dữ liệu có thể lưu SQLite và đọc từ trace file tương thích. `server` ghi lỗi lượt cục bộ. Các trace có thể chứa nhiều chi tiết của phiên. |

## Prompt và cấu hình provider

- [prompts_default.json](../webui/prompts_default.json) có 72 mục trong sáu họ `writer`, `director`, `post_render`, `judge`, `translator`, `commands`. [data/prompts_custom.json](../webui/data/prompts_custom.json) là override có 12 mục trong baseline. `prompts._ensure_loaded` hòa theo key và nạp lại khi mtime thay đổi. Một phần chỉ dẫn được kết hợp trực tiếp trong các builder Python. [ROLEPLAY_BEHAVIORAL_CORE.md](ROLEPLAY_BEHAVIORAL_CORE.md) ghi thứ tự context và các ràng buộc.
- `group.DecisionProvider` dùng API Decision dạng xác suất của OpenRouter cho Director, hậu xử lý và gate khi được cấu hình. `group.extract_json` là bước trích xuất riêng, có phân tuyến provider và parser JSON sửa một số lỗi định dạng.
- Writer mặc định trên hai trang là OpenRouter `deepseek/deepseek-v4.1-flash-1017`, temperature 1.0, top-p 0.95, reasoning high, 4096 token cấu hình. Director mặc định là `microsoft/microsoft-decision-1`. Extractor dùng OpenRouter DeepSeek mặc định trong UI. Settings lưu từ trước và `options` trong request xác định cấu hình hiệu lực của từng phiên. Backend có token floor và cách xây payload riêng cho từng adapter.
- `stream_fn_for` dùng adapter kiểu Gemini cho Google, Vertex và agy-byom. OpenRouter và endpoint tương thích OpenAI dùng adapter OpenAI. Writer có fallback thủ công, theo scene và theo lỗi, còn Translator có tuyến retry/fallback riêng. `server.env` ưu tiên biến tiến trình, sau đó đọc các `.env` theo thứ tự thư mục cha của repo, gốc repo, rồi `webui/`. `--env-file` thay danh sách tệp. Các tên đang đọc gồm `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `VERTEX_API_KEY` và `AGY_BYOM_URL`.
- Trace ghi tham số hiệu lực của lượt, prompt và quyết định theo nhánh đã chạy. Cấu hình mặc định trong code chỉ là một nguồn trong quá trình đó.

## Thành phần chạy riêng

- [iso_engine/](../iso_engine/) có compiler world và floorplan, mô phỏng scene và NPC, catalog asset, prefetch/cache, checkpoint/undo và adapter LLM live/mock. Dữ liệu campaign nằm trong SQLite riêng, gồm `campaigns`, `scene_cache`, `checkpoints`, `undo_stack`, `custom_assets`, `settings`. Bộ test gọi core trực tiếp. Repo thiếu server, launcher và renderer mà suite ISO E2E mong đợi.
- [rp_chat.py](../rp_chat.py) có CLI CCv3 riêng gồm `new`, `say`, `show`, `dump`, `replay`. CLI lưu session JSON do người dùng chọn và cài prompt riêng. [st_presets/](../st_presets/) mô tả cách dùng card và preset trong SillyTavern.
- [gate_eval/](../gate_eval/) chứa công cụ đánh giá Decision có fixture ghi sẵn. `build_dataset.py` đọc `*_run*.json`, `eval_decisions.py` đọc dataset và ghi kết quả. Chạy đánh giá trực tuyến có phát sinh request provider.

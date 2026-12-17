# Kiến trúc RP Lab hiện tại (Modular V3/V2)

> **Đã cũ.** File này tả RP Lab trước GĐ1 của `docs/REFACTOR_PLAN.md`. Giao diện HTML cũ (`web/pages/`),
> `RP_Lab.bat`, chế độ không mô phỏng, dịch và Gate đã bị gỡ; server chỉ chạy qua `web/v4_app.py`.
> README là nguồn đúng cho tới khi `docs/ARCHITECTURE.md` thay file này ở GĐ5.

Phạm vi là hệ thống RP Lab sau đợt tái cấu trúc mô-đun hóa: tách lõi simulation & pipeline vào `rplab/`, tách HTTP server & giao diện vào `web/`, tập trung dữ liệu runtime vào `data/` và `prompts/`, gom toàn bộ kiểm thử vào `tests/`, và chuyển các thử nghiệm/CLI cũ vào `archive/`.

## Cấu trúc thư mục chính

- `RP_Lab.bat`: Script khởi chạy server trên Windows (`py -3 web/server.py --port 7861`, hỗ trợ local, Tailscale, listen all).
- `rplab/`: Lõi Python theo kiến trúc phân lớp:
  - `rplab/storage/`: [db.py](../rplab/storage/db.py) (SQLite WAL tại `data/rplab.db`), [prompts.py](../rplab/storage/prompts.py) (registry `prompts/` + `data/prompts_custom.json` + traces), [timeline.py](../rplab/storage/timeline.py) (player view & god mode).
  - `rplab/domains/`: [constants.py](../rplab/domains/constants.py), [pools.py](../rplab/domains/pools.py), [time_engine.py](../rplab/domains/time_engine.py), [spatial.py](../rplab/domains/spatial.py), [presence.py](../rplab/domains/presence.py), [living_world.py](../rplab/domains/living_world.py), [pronouns.py](../rplab/domains/pronouns.py), [relationships.py](../rplab/domains/relationships.py), [location_tracker.py](../rplab/domains/location_tracker.py).
  - `rplab/schemas/`: [cards.py](../rplab/schemas/cards.py), [world.py](../rplab/schemas/world.py) (và facade `__init__.py` thay thế `rpformat` cũ).
  - `rplab/epistemic/`: [embeddings.py](../rplab/epistemic/embeddings.py), [lore.py](../rplab/epistemic/lore.py), [continuity.py](../rplab/epistemic/continuity.py), [memory.py](../rplab/epistemic/memory.py), [projection.py](../rplab/epistemic/projection.py).
  - `rplab/providers/`: [decisions.py](../rplab/providers/decisions.py), [llm.py](../rplab/providers/llm.py).
  - `rplab/pipeline/`: [request_budget.py](../rplab/pipeline/request_budget.py), [compiler.py](../rplab/pipeline/compiler.py), [pronoun_fix.py](../rplab/pipeline/pronoun_fix.py), [stage1_logic.py](../rplab/pipeline/stage1_logic.py), [stage2_responder.py](../rplab/pipeline/stage2_responder.py), [v3_pipeline.py](../rplab/pipeline/v3_pipeline.py), [legacy_v2.py](../rplab/pipeline/legacy_v2.py), [group.py](../rplab/pipeline/group.py), [commands.py](../rplab/pipeline/commands.py), [writer.py](../rplab/pipeline/writer.py), [orchestrator.py](../rplab/pipeline/orchestrator.py), [benchmark.py](../rplab/pipeline/benchmark.py).
- `web/`: [server.py](../web/server.py), giao diện HTML tại `web/pages/` (`index.html`, `group.html`, `player.html`, `editor.html`, `prompts.html`, `quality.html`), và script JS tách rời tại `web/static/js/` (`occupied_map.js`, `xray_helpers.js`).
- `prompts/`: [prompts_default.json](../prompts/prompts_default.json).
- `data/`: dữ liệu cục bộ (`rplab.db`, `prompts_custom.json`, `errors.log`, `traces/`).
- `tests/`: [tests/v3/](../tests/v3/) và [tests/webui/](../tests/webui/).
- `archive/`: các thành phần thử nghiệm/legacy không dùng trên đường chạy WebUI (`iso_engine/`, `rp_chat.py`, `vy_card*.json`, `formats/`, `gate_eval/`).

## Entry point và hợp đồng HTTP

Chạy `py -3 web/server.py --port 7861` từ gốc repo, hoặc mở [RP_Lab.bat](../RP_Lab.bat). `web.server.main` khởi tạo SQLite rồi chạy `ThreadingHTTPServer`. Host mặc định là `127.0.0.1`. Server phục vụ các trang từ `web/pages/`, tĩnh JS từ `/static/` (`web/static/`), và API từ `rplab/`.

| Entry point hoặc nhóm API | Trách nhiệm và caller |
| --- | --- |
| `/`, `/group` | [index.html](../web/pages/index.html) dựng chat đơn, [group.html](../web/pages/group.html) dựng chat nhóm, theo dõi stream và lưu phiên (nạp thêm `occupied_map.js` và `xray_helpers.js`). |
| `/editor`, `/prompts`, `/player`, `/quality` | [editor.html](../web/pages/editor.html) tạo world, [prompts.html](../web/pages/prompts.html) chỉnh prompt registry, [player.html](../web/pages/player.html) xem góc nhìn mô phỏng V3, [quality.html](../web/pages/quality.html) đánh giá cảnh mẫu. |
| `POST /api/group/turn` | Đường xử lý lượt chung của chat đơn và nhóm (V3 + V2). |
| `POST /api/group/command`, `/api/group/preview`, `/api/group/replay` | Lệnh OOC, xem prompt, và A/B replay. |
| `/api/single/{load,card}`, `/api/group/{load,card,bootstrap,sample,sample_world,quality-scenes}`, `/api/lorebook` | Import và khởi tạo từ `samples/`. |
| `/api/db/*`, `/api/group/trace` | Liệt kê, đọc, ghi, đổi tên, xóa phiên, settings, lorebooks, world của Editor và trace lượt. |
| `/api/status`, `/api/models` | Khả năng provider và danh mục model. |
| `POST /api/card`, `/api/preview`, `/api/chat` | HTTP tương thích cũ. |

## Vòng đời lượt

1. Trình duyệt gửi `pack`, `state`, `history`, `options`, `lorebooks` và thông tin nguồn lượt. [web.server.Handler._group_turn](../web/server.py) chuẩn hóa state, nối tin người dùng và giữ bản dùng cho trace.
2. [orchestrator.route_turn](../rplab/pipeline/orchestrator.py) gọi `v3_pipeline.route_v3_turn` (khi bật mô phỏng V3) hoặc `group.direct` (V2), phân giải kênh, cảnh hiện tại (`scene_location_id`), nhân chứng, thời gian và speaker.
3. `orchestrator.compile_turn` kích hoạt lorebook với ngân sách, xây dựng V3 micro-context (`v3_pipeline.build_micro_context_pack`) nếu là V3, rồi gọi `compiler.compile_context_4zones` giữ nguyên cấu trúc 4-Zone (speaker-centric + sliding window Zone 3 + anti-echo RAG).
4. [writer.render_turn](../rplab/pipeline/writer.py) gọi adapter trong [llm.py](../rplab/providers/llm.py), hỗ trợ fallback trên intimate/refusal; sau đó `pronoun_fix.py` sửa xưng hô trong bản nháp.
5. Sau render: V3 gọi `v3_pipeline.commit_v3_npc_reply` (đồng bộ di chuyển, nhân chứng, đồng hồ, ký ức); V2 gọi `legacy_v2.update_state` áp dụng hậu quả ở [relationships.py](../rplab/domains/relationships.py). SSE `commit` mang `state`, `info` và `turn`.
6. UI lưu `pack/state/history` vào SQLite (`data/rplab.db`) qua endpoint session.

## Sở hữu dữ liệu

| Dữ liệu | Nơi tạo, chuẩn hóa và lưu |
| --- | --- |
| Character và world | [schemas/cards.py](../rplab/schemas/cards.py) và [schemas/world.py](../rplab/schemas/world.py) nạp `char-v2`, `world-v2`, nâng v1 và chuyển CCv3. `build_single_world_pack` đưa card đơn vào cùng runtime world. |
| State động | Backend tạo snapshot qua `bootstrap_session`, chuẩn hóa V3 qua `presence.ensure_v3_state`, bảo vệ xưng hô gốc bằng `has_authored_pronouns`/`restore_authored_pronouns`, tính state mới qua V3 Stage 1/2 hoặc V2. |
| SQLite & Trace | [db.init_db](../rplab/storage/db.py) dùng SQLite WAL cho `sessions`, `settings`, `lorebooks`, `editor_worlds`, `traces`, `embedding_cache`, `simulation_commits`, `timeline_checkpoints`, `trace_invalidations` tại `data/rplab.db`. |
| Prompt & Debug | [prompts_default.json](../prompts/prompts_default.json) và [prompts_custom.json](../data/prompts_custom.json). [prompts.py](../rplab/storage/prompts.py) tách 4 zone, hash prefix và state diff. `web.server` ghi lỗi cục bộ tại `data/errors.log`. |

## Prompt và cấu hình provider

- [decisions.py](../rplab/providers/decisions.py) chứa `DecisionProvider` (Decision API) và `extract_json` (Logic LLM).
- [llm.py](../rplab/providers/llm.py) cung cấp adapter streaming cho OpenRouter, OpenAI-compatible, Google AI Studio, Vertex AI và `agy-byom`. `web.server.env` đọc biến môi trường và `.env` theo thứ tự thư mục cha của repo, gốc repo, rồi `web/`.
- Kiểm thử & Benchmark:
  ```powershell
  py -3 -B -m unittest discover -s tests/v3 -v
  py -3 -B -m unittest discover -s tests/webui -v
  py -3 -B -m rplab.pipeline.benchmark --offline
  ```

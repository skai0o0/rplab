# Kế hoạch refactor: một kiến trúc, không còn V2 / V3 / V4 (ghi 2026-12-16)

Mục tiêu là dọn codebase trước khi xây thêm tính năng. Tài liệu này ghi hiện trạng đo được, nguyên nhân gốc,
kiến trúc đích và các giai đoạn làm. Mỗi giai đoạn chạy được và deploy được riêng.

---

## 1. Mục tiêu và phạm vi

- **Mỗi thứ chỉ có một bản:** một server, một đường xử lý lượt, một định dạng state, một hệ lorebook, một
  bố cục prompt cho Writer.
- **Đặt tên theo vai trò, không theo thế hệ:** thư mục và tên gọi theo việc nó làm (thời gian, ký ức, Logic,
  Writer…). Số phiên bản chỉ còn trong dữ liệu (`state_version`, `format`), không xuất hiện trong tên file,
  tên hàm, tùy chọn hay URL.
- **Không đổi hành vi:** cùng input thì cùng prompt gửi model và cùng state sau khi commit. Chỗ nào buộc phải
  đổi hành vi thì đó là một quyết định riêng, ghi ở mục 6.
- **Luật phụ thuộc giữa các tầng có test giữ,** để code không trôi lại thành một mớ lắp ghép.

**Ngoài phạm vi:** tính năng mới (hooks GĐ3 của sandbox, Event Engine…), đổi model, sửa prompt, viết lại
engine từ đầu. Năm điều "không được đánh mất" trong README giữ nguyên.

---

## 2. Hiện trạng (đo 2026-12-16)

| Chỉ số | Giá trị |
|---|---|
| Python trong `rplab/` + `web/` | 31.4k dòng |
| Giao diện cũ (`web/pages/*.html`, `web/static/js/*.js`) | 7.8k dòng; React app (`webapp/`) không dùng tới |
| Server | **Hai server chồng nhau:** `web/v4_app.py` (FastAPI) chuyển mọi `/api/*` sang `web/server.py` (`BaseHTTPRequestHandler`, 2.052 dòng) qua một socket giả (`run_legacy`) |
| Hàm xử lý một lượt | `Handler._group_turn`: khoảng 550 dòng nằm ngay trong lớp HTTP |
| Đường xử lý lượt | Hai nhánh: mô phỏng (`v3_pipeline`) và không mô phỏng (`group.direct` + `legacy_v2.update_state`). React app chỉ tạo phiên mô phỏng |
| Lorebook | Hai hệ: kiểu SillyTavern (`epistemic/lore.py`) và `rplab-lore-1` (`epistemic/lorebook.py`) |
| Tóm tắt | Hai hệ: tóm tắt V2 (`legacy_v2.summary_*`, `_spawn_async_summary`) và scene capsule (`scenes.py`, `_spawn_v3_consolidation`) |
| Bố cục prompt Writer | Hai bố cục: `writer_layout` `v2` (mặc định) và `v4` |
| State | 9 khóa nhân đôi kiểu V2 cùng tồn tại với khóa mới: `dia_diem`, `thoi_gian`, `co_mat`, `do_cang`, `im_lang`, `cho_tra_loi`, `tom_tat`, `tom_tat_upto`, `summary_sync`. Có trong cả 11/11 phiên của DB local. Được đồng bộ bằng `sync_legacy_fields`, và nhiều chỗ đọc kiểu `… or state.get("dia_diem")` |
| Settings | Cũng là một dict không có schema. Khóa do trang cũ lưu vẫn nằm đó dù không trang nào hiện chúng. Lỗi 401 của provider tự host (sửa ở `865f90a`) xảy ra đúng vì một `api_key` cũ còn trong settings đè lên key mới trong vault. `extract_api_key` (và `api_key` cũ) nằm **dạng chữ thường** trong settings và đi theo mỗi lượt trong `options`, trong khi key trong vault được mã hóa AES-GCM. Thứ tự ưu tiên key nằm rải ở 3 chỗ (`llm.custom_api_key`, `decisions.decision_models`, `decisions.extract_json`) |
| Nguồn sự thật | Mỗi lượt, client gửi **toàn bộ** `pack`, `state`, `history` lên server. Server lại có bản trong DB, nên đầu `_group_turn` phải có đoạn hòa giải hai bản (`summarized_upto`, `scene_capsules`, `three_request_mode`…) |
| Facade "tương thích" | `pipeline/group.py` re-export khoảng 90 tên từ 6 module; `rplab/schemas/__init__.py` (bí danh `rpformat`) re-export từ `domains` |
| Phụ thuộc vòng | `domains ↔ epistemic`; `domains → pipeline`; `storage → pipeline/domains/epistemic`; `providers → pipeline/domains`; `schemas → domains` |
| Hàm trùng | 12 hàm lấy tên nhân vật (`_name`, `_char_name`, `name_of`…); 9 hàm đồng hồ/phút nằm trong 4 module; `co_located_npcs`, `location_breadcrumb`, `stream_openai`, `list_models`, `activate` mỗi hàm có 2 bản |
| Hàm quá to | `compiler.compile_context_4zones` khoảng 600 dòng; `v3_pipeline.py` 1.467 dòng; `location_tracker.py` 1.359 dòng; `continuity.py` 1.418 dòng |
| Tên mang số thế hệ | Hơn 600 lần xuất hiện trong Python (`v3_meta`, `ensure_v2_state`, `route_v3_turn`, `v4_books`, `char_v2`…); thêm URL `/v4/*`, skill `rplab-v4-creator`, venv `.venv-v4` |
| Prompt | 78 id trong `prompts/prompts_default.json`. Prompt của Logic, offscreen và atoms viết thẳng trong Python. 12 override trong `data/prompts_custom.json`: 6 `writer.*`, 2 `scene_vibe`, 4 `translator.*` |
| Test | 458 test + 125 subtest đều đạt trên `865f90a`, mất 74 s (`py -3 -m pytest -q tests`). Thư mục test chia theo thế hệ: `v3/`, `v4/`, `webui/` |

---

## 3. Vì sao thành ra thế này

Không phải do một quyết định sai, mà do cùng một kiểu làm lặp lại qua ba lần nâng cấp:

1. **Nâng cấp bằng cách thêm, chưa bao giờ bỏ.** V3 được dựng cạnh V2, V4 được dựng cạnh V3. Mỗi lần đều kèm
   lớp tương thích (`group.py`, `rpformat`, `sync_legacy_fields`, cầu `run_legacy`). Bước "Gỡ phần cũ"
   (GĐ5 của `V4_MODERNIZATION_PLAN.md`) chưa bao giờ chạy.
2. **Không có luật tầng.** Không có gì ngăn `storage` gọi `pipeline`, hay `domains` gọi `epistemic`, nên phụ
   thuộc mọc theo hướng tiện tay và sinh vòng.
3. **State và settings là dict không có chủ.** Không có schema và không có hàm nâng cấp duy nhất, nên mỗi thế
   hệ thêm khóa của mình, rồi giữ khóa cũ "cho chắc", kèm fallback rải khắp nơi. Lỗi 401 ở `865f90a` là ví dụ
   mới nhất: khóa của trang cũ không ai thấy nhưng vẫn được đọc trước khóa mới.
4. **Logic nghiệp vụ nằm trong lớp HTTP.** Lượt chơi, việc chạy nền và hòa giải state đều nằm trong
   `Handler`. Muốn đổi server thì phải dựng cầu thay vì chuyển code đi.
5. **Client giữ bản sao phiên.** Đây là di sản của V2 khi trình duyệt giữ phiên trong localStorage. Hệ quả là
   hai nguồn sự thật và một đoạn code hòa giải.

Kế hoạch dưới đây sửa ở năm gốc này. Ngoài việc dời file, nó còn thêm test giữ luật tầng, cấm tên mang số thế
hệ và chỉ cho state một cửa nâng cấp.

---

## 4. Kiến trúc đích

### 4.1 Thư mục

```
rplab/
  text/      Tiếng Việt thuần, không I/O: tên riêng, từ vựng, tách đoạn tin nhắn, nhận diện @mention / người được gọi
  world/     Luật thế giới, không I/O, không gọi LLM:
             state.py (schema + new_state + migrate_state), clock.py, places.py, presence.py,
             cast.py (tên, tra nhân vật), pronouns.py, pronoun_slip.py, relationships.py,
             schedule.py (lịch ngày, lịch hẹn), pools.py (ngân hàng nhãn),
             commitments.py (việc đang nợ: ai nhận làm gì cho ai, tới lúc xong; đã có từ 2026-12-17)
  memory/    Ai biết gì: reception.py (ai nghe/thấy, frame, cảnh phụ), projection.py (góc nhìn),
             atoms.py, beliefs.py, agenda.py, scenes.py (capsule, arc), causality.py, lore.py (rplab-lore-1),
             retrieval.py (RAG; embedder được truyền vào)
  formats/   Card / world / lorebook: đọc, kiểm, chuẩn hóa, chuyển từ CCv2/CCv3/SillyTavern
  store/     SQLite (chia theo nhóm bảng), vault, registry prompt, snapshot / checkpoint
  llm/       Một client cho mọi nhà cung cấp, chọn endpoint (routing), sổ chi phí, ngân sách lượt
  roles/     Mỗi việc LLM một module (prompt + kiểu vào/ra + parse), không điều phối:
             logic.py, director.py, decision.py, writer/ (prompt theo zone, POV, sửa xưng hô),
             archivist.py (memory atoms, tóm tắt cảnh), offscreen.py, bootstrap.py
  turn/      Điều phối một lượt: context.py (TurnContext), route.py, responders.py, compile.py,
             commit.py, script.py (hàng đợi đạo diễn), service.py (vòng đời lượt + stream sự kiện),
             jobs.py (việc chạy nền), commands.py (lệnh /), god_mode.py
  api/       FastAPI: app.py, vault.py, sessions.py, turn.py (SSE), worlds.py, lore.py,
             director.py, debug.py (trace, chi phí, model); __main__.py là entry point
tools/       Công cụ dev, app không bao giờ import: logic_eval, benchmark, golden, scene_runner, sandbox_metrics
webapp/      React (giữ nguyên cấu trúc)
prompts/     prompts_default.json
tests/       Chia theo package: text/ world/ memory/ formats/ store/ llm/ roles/ turn/ api/ golden/
```

### 4.2 Luật phụ thuộc (có test giữ)

Mỗi package chỉ được import các package đứng trước nó trong danh sách:

```
text → world → memory → formats → store → llm → roles → turn → api
tools: import gì cũng được; không ai được import tools
```

Ngoại lệ có chủ đích: `formats` dùng `world` để dựng state ban đầu, còn `world` không biết gì về `formats`.
`tests/test_architecture.py` đọc import bằng `ast` và làm đỏ test khi có cạnh sai luật. Cùng file đó còn có
test cấm tên chứa `v2` / `v3` / `v4` trong `rplab/`, chỉ trừ hàm đọc dữ liệu cũ trong
`world/state.py` và `formats/`.

### 4.3 Server là nguồn sự thật duy nhất

- Client gửi một lượt dạng `{session_id, text, reply_to, director_note, camera}`. Server tự nạp `pack`,
  `state`, `history` từ DB và đọc tùy chọn từ settings của vault.
- Bỏ đoạn hòa giải client/DB ở đầu `_group_turn`.
- Mọi ghi đều so `simulation_revision`, như hiện nay.

### 4.4 Settings có schema, khóa bí mật chỉ nằm trong vault

- `store/settings.py`: schema các tùy chọn (provider, model, base URL, reasoning, văn phong, độ sâu lore…) và
  `migrate_settings()`. Hàm này bỏ khóa của trang cũ và khóa lạ.
- **Không có khóa bí mật nào trong settings hay `options`.** Key riêng cho server Logic (`extract_api_key`)
  chuyển thành secret trong vault (ví dụ `LOGIC_API_KEY`). Bản chữ thường trong settings bị xóa khi chuyển.
  Việc chuyển chạy lúc vault đang mở, vì chỉ khi đó mới mã hóa được.
- `llm/endpoints.py`: **một hàm duy nhất** trả về `{provider, base_url, model, key}` cho từng việc (Writer,
  Logic, Decision, embedding, nền). Thứ tự ưu tiên key mà `865f90a` vừa chốt nằm ở đúng một chỗ:
  1. key riêng của một server Logic khác;
  2. key trong vault;
  3. `.env`.

### 4.5 Bảng chuyển chỗ

| Hiện tại | Đích |
|---|---|
| `web/server.py`, `web/v4_app.py` | `rplab/api/*`; `_group_turn` → `turn/service.py`; `_spawn_*` → `turn/jobs.py` |
| `pipeline/orchestrator.py` (nhánh mô phỏng) + `v3_pipeline.route_v3_turn` | `turn/route.py` |
| `v3_pipeline.build_v3_context_sections` + `orchestrator.compile_turn` | `turn/compile.py` |
| `v3_pipeline.commit_v3_npc_reply` | `turn/commit.py` |
| `v3_pipeline.scoped_*` | `memory/projection.py` |
| `pipeline/stage1_logic.py` | `roles/logic.py` |
| `pipeline/director.py` | `roles/director.py` (parse, kiểm tra) + `turn/script.py` (diễn lại, hàng đợi) |
| `stage2_director.py` + `decision_rounds.py` + `providers/decisions.DecisionProvider` + `epistemic/next_questions.py` | `roles/decision.py` |
| `pipeline/stage2_responder.py`, `epistemic/ambient.py` | `turn/responders.py` |
| `pipeline/compiler.py` + `writer.py` + `pov.py` + `epistemic/appraisal.py` | `roles/writer/` (chia theo zone; `compile_context_4zones` tách thành các hàm từng zone) |
| `pipeline/memory_atoms.py` + `scenes.consolidate_scene_with_llm` | `roles/archivist.py` |
| `pipeline/offscreen.py` | `roles/offscreen.py` (gọi model) + `world/schedule.py` (áp kết quả) |
| `commands.py` + `director_commands.py` | `turn/commands.py` (một parser cho mọi lệnh) |
| `storage/timeline.py` | `turn/god_mode.py` + `api/debug.py` (player view) |
| `domains/time_engine.py` + các hàm đồng hồ trong `living_world` / `scenes` / `offscreen` | `world/clock.py` |
| `domains/spatial.py` + `relocate.py` + phần đồ thị của `location_tracker.py` | `world/places.py` |
| Phần regex của `location_tracker.py` và `legacy_v2` (mention, người được gọi) | `text/` |
| Phần gọi LLM (sensor) của `location_tracker.py` | `roles/` |
| `domains/presence.py` (bỏ `ensure_v3_state`) | `world/presence.py`; dựng/nâng state chuyển sang `world/state.py` |
| `domains/living_world.py` | `world/schedule.py` |
| `domains/pools.py` + `ambient_pool.py` + `constants.py` | `world/pools.py`; hằng số chuyển về module dùng nó |
| `epistemic/continuity.py` | `memory/reception.py` |
| `epistemic/memory.py` | `memory/beliefs.py` + `memory/agenda.py` |
| `epistemic/lorebook.py` | `memory/lore.py` |
| `epistemic/embeddings.py` | `memory/retrieval.py` (truy xuất) + `llm/` (gọi embedding) |
| `epistemic/segments.py`, `text/*` | `text/` |
| `schemas/cards.py`, `schemas/world.py` | `formats/` |
| `schemas/llm_io.py` | kiểu vào/ra trong từng `roles/*` |
| `providers/llm.py` + `_post` / `_parse_or_repair_json` / `extract_json` trong `decisions.py` + các wrapper trong `server.py` | `llm/client.py` |
| `providers/or_routing.py`, `spend.py`, `pipeline/request_budget.py` | `llm/routing.py`, `llm/spend.py`, `llm/budget.py` |
| `storage/db.py` | `store/` chia theo nhóm bảng (phiên, snapshot, trace, ký ức, vault, chi phí) |
| `logic_eval`, `benchmark`, `golden`, `scene_runner`, `sandbox_metrics` | `tools/` |

---

## 5. Những gì bỏ hẳn

Số liệu ở GĐ0 có thể giữ lại một mục nếu nó đang được dùng thật.

- **Giao diện cũ:** `web/pages/*`, `web/static/*`, `RP_Lab.bat`. Thay bằng `run.bat` chạy `python -m rplab.api`.
- **Endpoint chỉ trang cũ dùng:** `/api/single/*`, `/api/chat`, `/api/card`, `/api/preview`, `/api/lorebook`,
  `/api/status`, `/api/group/{sample, preview, replay, player, timeline, memories, quality-scenes}`,
  `/api/db/{lorebooks, session/rename, session/delete}`. Cái nào React app cần thì làm lại dưới tên mới
  (ví dụ đổi tên, xóa phiên).
- **Nhánh không mô phỏng:** `orchestrator._fallback_decision` và nhánh `else` của `route_turn`;
  `legacy_v2.update_state`, `apply_pre_render_updates`, `summary_*`; `Handler._spawn_async_summary`;
  `compiler.ensure_v2_state`; `preview_speaker`; tùy chọn `group_mode`.
- **Cờ luôn bật:** `simulation_enabled`, `engine_version`, `three_request_mode`. Thay bằng `state_version`.
  Phần đo ngân sách gọi model vẫn giữ.
- **Khóa state nhân đôi:** 9 khóa ở mục 2, cùng `sync_legacy_fields` và mọi fallback đọc chúng.
- **Dịch pivot** (`translator.py`, 6 prompt `translator.*`) và **LLM chấm + viết lại** (`judge.judge`,
  `fix_instruction`, 11 prompt `judge.*`). Kiểm xưng hô và đường sửa nhỏ vẫn giữ, chuyển sang
  `roles/writer/pronoun_fix.py`.
- **Lorebook kiểu SillyTavern:** bỏ đường kích hoạt riêng. Khi nhập file ST, chuyển nó sang `rplab-lore-1`.
- **Bố cục Writer `v4`** và 3 prompt `writer.v4_*` (chờ quyết định D5).
- **Facade:** `pipeline/group.py` và phần re-export trong `rplab/schemas/__init__.py`.
- **Hàm trùng:** gộp mỗi nhóm về một bản.

Ước lượng giảm khoảng 4k dòng Python và 7.8k dòng HTML/JS cũ. Đây là ước lượng trước khi làm, không phải số
đo.

---

## 6. Quyết định cần chốt

| # | Câu hỏi | Đề xuất | Cách chốt |
|---|---|---|---|
| D1 | Bỏ chế độ không mô phỏng và chat một card kiểu cũ? | Bỏ. Phiên cũ không mô phỏng được nâng lên khi mở (giống `/simulation/create` đang làm) | Số liệu VPS ở GĐ0 |
| D2 | Prompt Studio (`prompts.html`) | Chuyển vào React app thành một mục trong Cài đặt, dùng lại API registry. Bỏ các trang Quality / Player / editor cũ / God Mode cũ, vì React app đã có editor, X-Ray và lệnh đạo diễn | **Bạn chọn** |
| D3 | Dịch pivot và LLM chấm/viết lại | Bỏ: React app không có công tắc cho hai tính năng này | Số liệu VPS (settings từng vault) |
| D4 | Lorebook kiểu SillyTavern | Chỉ giữ `rplab-lore-1` và chuyển đổi khi nhập | Số liệu VPS (định dạng lorebook đang lưu) |
| D5 | Bố cục Writer `v4` | Bỏ, chỉ giữ bố cục đang mặc định (README ghi bố cục này cho văn hay hơn) | **Bạn chọn** |
| D6 | Tên định dạng `char-v2` / `world-v2` | Ghi ra `rplab-char-1` / `rplab-world-1`, vẫn đọc được tên cũ. Đổi tên skill thành `rplab-creator` | Mình tự làm |

Nếu không có ý kiến khác, mình làm theo cột "Đề xuất".

---

## 7. Các giai đoạn

Mỗi giai đoạn chỉ xong khi `pytest` xanh, snapshot lượt (GĐ0) không đổi, `npm run build` đạt và chạy thử
trên DB nháp. Sau đó mới deploy, mỗi lần deploy cần bạn OK.

### GĐ0. Lưới an toàn và số liệu (nhỏ, không đổi code đang chạy)

1. **Mốc:** 458 test + 125 subtest đạt trên `865f90a` (đo 2026-12-16).
2. **Snapshot lượt:** chạy một bộ cảnh cố định qua đường xử lý lượt thật, với model giả trả output viết sẵn
   (không gọi mạng):
   - chat thường, gọi tên một người, nói với cả phòng;
   - một tin nhiều kênh (ví dụ Nhi/Vy), nhắn riêng, gọi điện;
   - tua giờ, `/skip`, kịch bản đạo diễn nhiều bước, dừng / chạy tiếp;
   - tạo lại, xóa tin cuối.

   Mỗi cảnh ghi lại: request gửi Logic, câu hỏi Decision, messages gửi Writer, thứ tự sự kiện SSE, state sau
   commit. Các trường hay đổi (giờ máy, request id, chi phí) được chuẩn hóa trước khi so. Bản ghi nằm trong
   `tests/golden/snapshots/`. Từ đây, mọi diff đều phải giải thích được.
3. **Snapshot request HTTP theo từng nhà cung cấp** (OpenRouter, custom, Venice, agy_byom, Decision), chụp qua
   một transport giả: URL, header (có `User-Agent: RP-Lab/4`), các trường như `chat_template_kwargs`,
   `provider.order`, `prompt_cache_key`, có stream hay không, và key nào được dùng. Snapshot chỉ ghi tên nguồn
   key, không ghi giá trị. Nhờ vậy, khi gộp client LLM ở GĐ3, các bản sửa cho provider tự host (`d6601b6`,
   `865f90a`) không bị mất.
4. **Test kiến trúc dạng chốt chặn:** ghi lại các cạnh phụ thuộc sai luật hiện có, cấm thêm cạnh mới. Mỗi
   giai đoạn sau xóa bớt khỏi danh sách.
5. **Đọc DB trên VPS** (chỉ đọc, cần bạn OK):
   - số phiên không mô phỏng, số phiên `mode='single'`;
   - settings từng vault: `translate_enabled`, `judge*`, `writer_layout`, `three_request_mode`; có hay không có
     `api_key` / `extract_api_key` (chỉ đếm, không in giá trị); danh sách mọi khóa đang có, để viết
     `migrate_settings`;
   - định dạng của các lorebook đang lưu.
6. **Dọn nhánh cũ:**
   - worktree `.claude/worktrees/elastic-dirac-6eb3df`;
   - nhánh `claude/elastic-dirac-6eb3df`, `feat/v4-ios-speech-debug-avatars`, `fix/v3-arrival-and-public-pronouns`.

   Cả ba nhánh đều đã merge vào `main` (kiểm 2026-12-16). Xóa nhánh trên GitHub cần bạn OK.

**Xong khi:** snapshot test xanh trên code hiện tại và có đủ số liệu VPS để chốt D1, D3, D4.

### GĐ1. Gỡ phần chết (vừa)

1. Prompt Studio vào React app (nếu D2 giữ).
2. Xóa giao diện cũ, các endpoint chỉ trang cũ dùng và các nhánh ở mục 5.
3. Tạo `rplab/world/state.py`:
   - `new_state(pack)` và `migrate_state(state)` (bỏ khóa nhân đôi và cờ cũ, gắn `state_version: 1`);
   - được gọi ở **mọi** chỗ nạp state: phiên, `turn_snapshots`, `timeline_checkpoints`;
   - nâng cấp lười khi đọc, không chạy script ghi hàng loạt lên DB thật; tạo lại hoặc xóa từ một snapshot cũ
     vẫn chạy đúng;
   - thay mọi chỗ đọc `dia_diem`, `co_mat`, `thoi_gian`… bằng nguồn thật (`entities`, `clock`).
4. Tạo `store/settings.py` (4.4):
   - schema các tùy chọn và `migrate_settings()`;
   - chuyển `extract_api_key` vào vault;
   - client thôi gửi key trong `options`;
   - gộp ba chỗ chọn key thành `llm/endpoints.py`. Snapshot request theo nhà cung cấp phải giữ nguyên.
5. Registry prompt bỏ `judge.*` và `translator.*`. Bốn override `translator.*` trong `data/prompts_custom.json`
   thành mồ côi; registry bỏ qua id lạ. Chỉ xóa chúng khỏi file khi bạn đồng ý.

**Xong khi:** test xanh. Test của tính năng đã xóa thì xóa theo. Snapshot chỉ khác ở các khóa state đã bỏ.

**Tiến độ (2026-12-17): xong, chưa commit, chưa deploy.**
- Module mới tạm đặt trong package hiện có, GĐ2/GĐ3 mới đổi tên package: `rplab/storage/settings.py`
  (sau là `store/`), `rplab/providers/endpoints.py` (sau là `llm/`), `rplab/world/state.py`.
- Prompt Studio nằm ở tab Thế giới, chỉ vault chủ thấy; `POST /api/prompts` từ vault khác trả 403. Danh sách
  phiên có đổi tên và xóa (xóa có bước xác nhận).
- Bỏ luôn: `group_mode`, client gửi lorebook kèm lượt (`lorebooks`, `lore4`), Gate/Dịch trong Debug.
  Lượt luôn đọc lorebook của vault, kể cả khi chạy qua `scene_runner`.
- Diff snapshot ngoài các khóa state đã bỏ, đều có chủ đích:
  - nhắn riêng / gọi điện: Decision nhận "Địa điểm: ?" thay vì địa điểm đầu tiên của thế giới (trước đây là
    giá trị dự phòng sai);
  - P03: Logic dùng `LOGIC_API_KEY` trong vault thay cho `extract_api_key` trong settings.
- Chưa làm (cần bạn OK): đọc DB trên VPS (GĐ0 mục 5), xóa bốn override `translator.*` mồ côi trong
  `data/prompts_custom.json`.

### GĐ2. Một server (lớn)

1. Dựng `rplab/api/` (FastAPI routers) và chuyển từng endpoint ra khỏi `Handler`. Xóa `web/server.py` và cầu
   `run_legacy`.
2. `_group_turn` (khoảng 550 dòng) thành `turn/service.py`: các bước có tên, dùng chung `TurnContext`. SSE chỉ
   còn là lớp chuyển sự kiện ra ngoài.
3. `turn/jobs.py` gom mọi việc chạy nền (tóm tắt cảnh, memory atoms, offscreen, consolidation) vào một hàng
   đợi. Hàng đợi này thay cho thread tự sinh trong `Handler` và `v3_pipeline._in_background`, và kiểm
   revision trước khi ghi.
4. Server là nguồn sự thật (4.3): client thôi gửi `pack` / `state` / `history`, xóa đoạn hòa giải.
5. Đổi URL theo tài nguyên, bỏ tiền tố `/v4` và `/group` (ví dụ `POST /api/sessions/{id}/turn`,
   `PATCH /api/sessions/{id}/messages/{index}`, `POST /api/vault/unlock`). Sửa `webapp/src/api.ts` trong cùng
   commit, vì React app là client duy nhất. Sau khi deploy, tab nào đang mở cần tải lại trang.
6. Entry point mới là `python -m rplab.api` (kèm lệnh `vault create`). Sửa `deploy/rplab.service`,
   `update.sh` và `run.bat`. Trên VPS phải sửa unit systemd: việc này cần bạn OK lúc deploy.

**Xong khi:** snapshot SSE giống hệt, test API viết lại bằng `TestClient`, chơi thử qua trình duyệt trên DB
nháp.

### GĐ3. Sắp lại lõi theo vai trò (lớn, chia nhiều commit theo package)

1. Làm từ dưới lên theo thứ tự `text → world → memory → formats → store → llm → roles → turn → tools`, mỗi
   bước test xanh. Dùng `git mv` để giữ lịch sử file.
2. Bỏ facade `group.py` và `rpformat`: mọi nơi import thẳng module thật.
3. Gộp hàm trùng (đồng hồ, tên nhân vật, `co_located_npcs`, `location_breadcrumb`, kích hoạt lore, client LLM).
4. Tách các hàm và file quá to: `compile_context_4zones` theo zone, `v3_pipeline`, `location_tracker`,
   `continuity`, `db.py` (xem bảng 4.4).
5. Đổi tên định danh không còn số thế hệ (`v3_meta` → `turn_meta`…). Hàm đọc trace cũ vẫn hiểu khóa cũ, vì
   bảng `traces` là dữ liệu cho ý tưởng train SLM (ROADMAP §10).
6. Test kiến trúc chuyển từ chốt chặn sang luật cứng (4.2), thêm test cấm tên `v2` / `v3` / `v4`.

**Xong khi:** test xanh, snapshot không đổi, luật tầng xanh, không còn vòng phụ thuộc.

### GĐ4. Kiểu dữ liệu rõ ràng (vừa)

1. `TypedDict` cho `State`, `Settings`, `Entity`, `Clock`, `Edge`, `AgendaItem`, `ScriptQueue`, `Pack`, `Character`. Chỉ
   là định nghĩa, runtime không đổi.
2. Dataclass vào/ra cho mỗi việc LLM (Logic, Director, Decision, yêu cầu Writer, Archivist, Offscreen):
   parse và kiểm ở đúng một chỗ. Việc này đã có trong kế hoạch V4 (GĐ1 mục 4) nhưng chưa làm.
3. Bật type check (pyright) cho `text/`, `world/` và `memory/` trước.

**Xong khi:** type check sạch trên các package đã bật, snapshot không đổi.

### GĐ5. Test, tài liệu, định dạng (nhỏ)

1. `tests/` chia theo package; bỏ các thư mục `v3/`, `v4/`, `webui/`.
2. Viết `docs/ARCHITECTURE.md` mới thay cho `ARCHITECTURE_CURRENT.md`, cập nhật README. Gộp phần còn đúng của
   `WORLD_SIMULATOR_V3_PLAN.md` và `V4_MODERNIZATION_PLAN.md` vào đó, rồi xóa hai file này cùng
   `CLEANUP_REPORT.md` và `MERGE_READINESS.md`. Lịch sử git vẫn giữ bản cũ.
3. Định dạng và skill theo D6. `docs/RPLAB_CREATOR_SKILL.md` được sinh từ skill bằng script, không sửa tay hai
   nơi nữa.
4. `st_presets/` chuyển vào `docs/reference/` hoặc xóa.

---

## 8. Luật an toàn suốt quá trình

- **Id prompt giữ nguyên,** để 6 override `writer.*` và 2 override `scene_vibe` của bạn tiếp tục có hiệu lực.
- **Không sửa `data/prompts_custom.json`** khi chưa hỏi.
- **DB:**
  - không đổi tên bảng;
  - state được nâng cấp lười qua `migrate_state` khi đọc;
  - không chạy script ghi lên dữ liệu thật;
  - `update.sh` sao lưu DB trước mỗi lần deploy.
- **Trace cũ vẫn đọc được.**
- **Mỗi commit:** `pytest`, snapshot lượt và `npm run build`.
- **Không xây tính năng mới** trong lúc refactor. Sandbox GĐ3 (hooks) và Event Engine làm sau, trên kiến trúc
  mới.
- **Chi phí:** refactor không gọi model thật. Snapshot dùng model giả. Chỉ chạy `logic_eval` (miễn phí qua
  agy_byom) sau GĐ3, để chắc prompt Logic không đổi.

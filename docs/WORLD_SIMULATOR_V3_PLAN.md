# Kế hoạch Kiến trúc Tổng quát RP Lab World Simulator (V3 — Đã chốt thiết kế)

> **Trạng thái:** `LOCKED (v1.0)` — Đã chốt 6/6 quyết định kiến trúc, sẵn sàng tạo nhánh `v3/world-simulator` từ `ec10a6f` và triển khai lần lượt theo từng bản (`Bản 0 → Bản 4`).
>
> **Tham chiếu:** Mốc V2 gốc [`ec10a6f`](../docs/WORLD_SIMULATOR_ROADMAP.md) · Bản đối chiếu `ac07082` · [Kiến trúc WebUI hiện tại](ARCHITECTURE_CURRENT.md) · [Hành vi nhập vai cần giữ](ROLEPLAY_BEHAVIORAL_CORE.md)

---

## 1. Bối cảnh & Bài học từ lần triển khai `ec10a6f → ac07082`

Chuỗi commit từ `ec10a6f` đến `ac07082` (50 tệp, +10.907 dòng trong `webui/` và `iso_engine/`) đã chứng minh những phần hạ tầng có giá trị, đồng thời bộc lộ rõ vì sao phần hiểu ngữ cảnh lại hụt khi chơi thật:

### Những gì đã làm tốt (sẽ port có chọn lọc)
- **Cách ly quyền biết (Epistemic Isolation):** Cơ chế lọc lịch sử, `hard_memory`, `lorebook` theo `witnesses` và `known_by` đảm bảo 0% lộ bí mật sang prompt của người vắng mặt hoặc người chỉ đứng quan sát.
- **Giao dịch & Lưu trữ SQLite:** Lưu atomic theo revision, chống ghi trùng (`idempotency`), hỗ trợ checkpoint, khôi phục và tạo nhánh độc lập (`Timeline`).
- **Bộ công cụ vận hành & kiểm tra:** Trang `Player`, bảng `Director` (Debug, X-Ray, ép người nói, theo dõi sự kiện trong lượt), `God Mode` (xem trước diff rồi áp dụng), Sửa/Xóa/Tạo lại tin nhắn mô phỏng, `RequestBudget`, và công cụ Chấm A/B (`quality.html`).

### Những gì bị lệch & cần xây lại từ gốc
- **Lệ thuộc regex đơn lẻ không nhớ ngữ cảnh (Stateless):** `perception.py`, `event_memory.py` và `agenda.py` chỉ soi từng câu độc lập, mất `active_interaction_frame` qua lượt kế tiếp.
- **Tầng `turn_logic` bị bóp nghẹt:** Bị nhốt sau `three_request_mode` + điều kiện `>= 2` vế ngoài ngoặc kép, không nhận `history`, và bị `refine()` vứt bỏ mọi phán đoán vượt regex.
- **Đạo diễn bị "mù" ở lượt riêng tư:** Ép góc nhìn `SCENE_SPEAKER` khiến các lượt nói nhỏ biến mất khỏi ngữ cảnh Đạo diễn.
- **Chọn người phản ứng (`reactions.py`) thiếu tính tiếp diễn mạch hội thoại:** Không bảo toàn mạch nói chuyện 1-1 đang mở, để `im_lang` + thứ tự `cast` cướp lời.

---

## 2. Tư duy thiết kế cốt lõi (Không vá lỗ — Tổng quát & Data-Driven)

### Trụ cột 1 · Domain State Pools (Catalog dữ liệu động & định lượng)
Mọi khía cạnh động của thế giới (**Thời gian & thời lượng**, **Không gian & độ kề cận**, **Hiện diện & di chuyển**, **Trạng thái tương tác & phạm vi tiếp nhận**, **Tâm lý & quan hệ**, **Ký ức & lịch hẹn**) được khai báo thành **Pool có cấu trúc** (schema, giới hạn định lượng, điều kiện vào/ra, chính sách tiếp nhận, tags truy xuất), thay cho `if/elif` rải rác.

### Trụ cột 2 · Unified State Pool RAG + Continuity Question Pool
Trước mỗi lượt xử lý đầu vào của người chơi:
1. **State Pool Retriever** kết hợp trạng thái đang mở (`active_state`) với **Top-K trạng thái ứng viên** phù hợp nhất từ các Pool bằng OpenRouter Multilingual Embedding + từ khóa tiếng Việt.
2. **Continuity Question Pool** sinh bộ câu hỏi chuẩn hóa kiểm tra **tính tiếp diễn trạng thái** (`continue` / `exit_to_default` / `switch_state` / `split_events`), dùng chung cho cả **Logic LLM** và **Decision Model**.
3. **Engine Physical Boundary Validator** kiểm định đầu ra theo bất biến vật lý (chặn rò rỉ, chặn dịch chuyển ảo, kẹp định lượng trong `[min, max]`) rồi mới chốt state.

### Trụ cột 3 · Tách đôi góc nhìn Stage 1 vs Stage 2 (0% leak, 100% bám mạch)

```mermaid
flowchart TD
    U["Input người chơi + Lịch sử góc nhìn User"] --> R1["State Pool Retriever (RAG trạng thái)<br/>Lọc Active State + Top-K trạng thái ứng viên"]
    R1 --> Q1["Continuity Question Pool<br/>Sinh câu hỏi: tiếp diễn hay đổi state?"]
    Q1 --> S1["Stage 1 · Logic LLM / Decision Continuity<br/>(Góc nhìn User — không lộ bí mật NPC)"]
    S1 --> V["Engine Physical Boundary Validator<br/>Chốt Interaction Frame, Events, Witnesses, Time & Space"]
    V --> R2["Memory & Belief RAG<br/>(Lọc chặt theo Witnesses trước khi xếp hạng)"]
    V --> S2["Stage 2 · Witness-Scoped Decision<br/>(Chỉ chạy trên góc nhìn chung của đúng tập Witnesses)"]
    R2 --> W["Stage 3 · Writer (Micro-Context Pack)<br/>Nhận mảnh gọn: Frame + Ký ức + Tâm lý + Ý định"]
```

- **Stage 1 (User-scoped):** User luôn biết mình vừa thì thầm với ai, đang đi tới đâu, hay vừa đưa màn hình cho ai xem — tuyệt đối không chứa bí mật nội tâm của NPC. Stage 1 có đủ ngữ cảnh để chốt chính xác `interaction_frame`, `events[]`, thời gian, không gian và `witnesses`.
- **Stage 2 (Witness-scoped):** Chỉ chạy **sau** khi Engine đã chốt `witnesses`, và chỉ nhìn thấy **lịch sử chung của đúng tập `witnesses` đó**. Nếu `witnesses = [user, Bình]`, Đạo diễn thấy trọn mạch của Bình; nếu User quay ra nói với cả phòng, Đạo diễn chỉ thấy phần công khai — **0% rò rỉ, 100% bám mạch**.

---

## 3. Đặc tả đã chốt cho 6 Miền Dữ Liệu Động & Định Lượng

### Miền 1 · Thời gian & Định lượng hành động (`ACTION_DURATION_POOL`)

- **Cơ chế định lượng đã chốt (`[min, max]`):** Mỗi nhóm hành động trong Pool định nghĩa `default_min`, `min`, `max`, `interruptible`, `tags`. Logic LLM được phép đề xuất **số phút cụ thể** phù hợp với sắc thái cảnh (VD: mua nước nhanh 5p vs xếp hàng đông 10p), sau đó Engine **kẹp cứng (clamp) trong `[min, max]`** và cộng tự động `travel_min` dọc đường đi nếu có di chuyển.

| Nhóm trong Pool | Mô tả & Ví dụ hành động | Dải `[min, max]` (phút) | Mặc định | Có thể ngắt giữa chừng? |
| :--- | :--- | :---: | :---: | :---: |
| `micro_beat` | Liếc mắt, gật đầu, thì thầm 1 câu, gửi 1 tin nhắn | `[0, 1]` | `1` | Có |
| `dialogue_turn` | Trao đổi ngắn tại chỗ | `[1, 4]` | `2` | Có |
| `deep_talk` | Tâm sự riêng, tranh luận kỹ, hỏi cung, giảng bài | `[5, 15]` | `8` | Có |
| `quick_errand` | Mua nước căn tin, đi vệ sinh, soạn đồ, in tài liệu gần | `[4, 12]` | `6` | Có |
| `transit_step` | Di chuyển giữa các node địa điểm | Tính theo cây/đồ thị | `sum(travel_min)` | Có (`in_transit`) |
| `meal_break` | Ăn vặt, uống cà phê, ăn bữa chính | `[15, 60]` | `30` | Có |
| `work_study_block` | Làm đồ án, ôn thi, sửa slide, chơi 1 trận game | `[25, 120]` | `45` | Có |
| `event_session` | Xem phim, một tiết học, họp lớp | `[60, 180]` | `100` | Hạn chế |
| `rest_sleep` | Chợp mắt, nghỉ trưa, ngủ qua đêm | `[20, 540]` | `60` | Có |

- **Continuity Checks (`time_continuity`):** `simultaneous` (+0p) | `sequential` (+minutes trong `[min, max]`) | `ongoing_activity` (phần thời gian trôi tiếp của việc đang làm dở) | `time_skip` (`explicit_time` / `next_morning`) | `future_mention_only` (chỉ nhắc giờ hẹn trong lời nói → **không tua đồng hồ**).
- **Hard Invariants:** Đồng hồ đơn điệu (không bao giờ tự lùi trừ God Mode / restore checkpoint); lời hẹn tương lai chỉ đi vào Agenda.

---

### Miền 2 · Địa điểm, Cây không gian, Kề cận & Mở rộng động

- **Cơ chế đã chốt:**
  1. **Tận dụng cây `parent` + `travel_min`:** Tính khoảng cách bằng đường đi qua nút cha chung gần nhất `LCA(A, B)` để ra tổng thời gian di chuyển và mức độ kề cận (`same_node`, `sibling_same_parent`, `same_branch`, `distant`).
  2. **Hỗ trợ cạnh kề trực tiếp (`adjacent`):** Cho phép nối trực tiếp hai phòng/khu vực thông cửa với nhau mà không phải vòng qua node cha, kèm thuộc tính rào cản âm thanh/tầm nhìn (`BARRIER_POOL`: `open_air`, `shared_room`, `door_ajar`, `closed_curtain_glass`, `soundproof_locked`).
  3. **Sub-zones trong cùng node:** `main_area`, `corner`, `doorway`, `window_balcony` hoặc nhãn phụ động để phân biệt vị trí tương đối trong cùng phòng.
  4. **Tự tạo thêm node địa điểm / `adjacent` / `sub_zone` mới trong quá trình chơi (Runtime Dynamic Spatial Expansion):**
     - Khi người chơi di chuyển hoặc mở ra một nơi hợp lý chưa khai báo trước trong world (VD: *"kéo nhau ra cầu thang bộ tầng 3"*, *"ghé tiệm tạp hóa đầu ngõ 14"*), Logic LLM đề xuất `new_location` gồm `{name, parent_id, adjacent_to, travel_min, tags, desc}`.
     - Engine kiểm tra hợp lệ (`parent_id` hoặc `adjacent_to` phải tồn tại trong đồ thị hiện tại, không trùng/ghi đè node gốc, `travel_min` hợp lệ) rồi gắn chính thức vào `state.locations` của phiên đó (lưu bền trong SQLite).

- **Continuity Checks (`spatial_continuity`):** `stay_same_spot` | `move_subzone` | `approach_door` | `depart_in_transit` | `continue_transit` | `arrive` | `relocate_or_create_place`.
- **Hard Invariants:** Khi `in_transit` trên đường từ A → B, chỉ tương tác trực tiếp được với `moving_companions` hoặc qua kênh điện thoại; rời `location_id` cũ tự động đóng các `sub_zone` / `door_barrier` gắn với phòng cũ.

---

### Miền 3 · Hiện diện, Ra/Vào & Sự kiện chứng kiến công khai

- **Trạng thái mỗi Entity:** `location_id`, `sub_zone`, `presence_mode` (`present` | `at_door` | `in_transit{from, to, eta_clock}` | `occupied_away`), `activity`, `activity_until`.
- **Cơ chế đã chốt (Witnessed Departure / Arrival Events):**
  - Mọi di chuyển tự chủ của NPC (do rời đi theo mục tiêu, hẹn gặp, hoặc chạy nền theo đồng hồ) **bắt buộc sinh ra sự kiện quan sát công khai**:
    - Tại điểm đi: ghi sự kiện `departure` với `witnesses` = những người đang `present` tại điểm đi (`"*Hiển cầm balo bước ra khỏi Phòng 302.*"`).
    - Tại điểm đến: ghi sự kiện `arrival` với `witnesses` = những người đang `present` tại điểm đến (`"*Minh Hiển đẩy cửa bước vào Phòng 302, tay xách hai lon nước tăng lực.*"`).
  - Nhờ đó, không có NPC nào biến mất hay xuất hiện "ma" không dấu vết, và người chơi lẫn NPC khác đều có bằng chứng rõ ràng trong lịch sử của mình về việc ai đang có mặt từ lúc nào.

- **Continuity Checks (`presence_continuity`):** `unchanged` | `companions_follow` | `npc_depart` | `npc_arrive_or_knock`.
- **Hard Invariants:** Nhắc tên ngôi thứ 3 tuyệt đối không đưa NPC tới phòng; không xuất hiện ở 2 nơi; NPC `at_door` không vào `present` khi chưa có hành động mở cửa/mời vào.

---

### Miền 4 · Trạng thái tương tác & Phạm vi tiếp nhận (`INTERACTION_STATE_POOL` — 15 trạng thái)

- **Quy tắc tiếp diễn đã chốt:** Mọi trạng thái có `sticky = True` **tự động giữ nguyên sang các lượt tiếp theo (`continue`)** nếu người chơi không có dấu hiệu thoát/chuyển rõ ràng (nói to, quay về nhóm, gọi tên công khai người khác, đổi kênh, rời phòng).

| # | State ID | Mô tả | Sticky | `witnesses` (Nhận nội dung) | `observers` (Thấy dấu hiệu ngoài) | Điều kiện thoát / ghi chú |
| :-: | :--- | :--- | :---: | :--- | :--- | :--- |
| 1 | `public_room` | Nói chuyện bình thường tại cùng địa điểm | Mặc định `in_person` | User + toàn bộ NPC `present` | Không | — |
| 2 | `private_whisper` | Thì thầm / nói nhỏ sát tai 1-1 | **Có** | User + `target_id` | NPC khác cùng phòng (`"Có người ghé tai nói nhỏ..."`) | Nói to, gọi người khác công khai, hướng về cả nhóm, rời phòng |
| 3 | `subgroup_aside` | Nhóm nhỏ tách góc nói riêng (2+ người) | **Có** | User + `target_ids` cùng sub-zone | NPC ở sub-zone khác (`"Nhóm góc phòng đang trao đổi riêng..."`) | Quay lại bàn chung, nói lớn, rời phòng |
| 4 | `inner_thought` | Độc thoại nội tâm / suy nghĩ thầm | **Không** | Chỉ `["user"]` hoặc `[speaker]` | Không | Tự quay về frame nền ngay lượt sau |
| 5 | `remote_dm` | Nhắn tin riêng 1-1 qua app | **Có** | User + 1 NPC trong kênh | Không (trừ khi kèm `screen_share`) | Cất máy / quay lại nói trực tiếp với người cùng phòng |
| 6 | `remote_group` | Nhắn trong nhóm chat chung | **Có** | User + các thành viên kênh | Không | Cất máy / quay lại nói trực tiếp |
| 7 | `voice_call` | Gọi thoại 1-1 (áp tai / tai nghe) | **Có** | User + đầu dây bên kia | Người cùng phòng thấy đang nghe điện thoại | Cúp máy (`hang_up`) |
| 8 | `speakerphone_call` | Gọi thoại bật loa ngoài | **Có** | User + đầu dây bên kia + NPC `present` tại chỗ | Không | Tắt loa ngoài / cúp máy |
| 9 | `screen_share` | Đưa màn hình điện thoại/laptop cho người cạnh xem | **Có** | User + NPC được đưa xem | Người đứng xa không đọc rõ chữ | Thu máy / cất màn hình |
| 10 | `door_barrier` | Nói chuyện qua cửa khép / đóng | **Có** | Theo `BARRIER_POOL` (`door_ajar` vs `soundproof`) | Phía ngoài nghe tiếng vọng hoặc chỉ thấy cửa đóng | Mở cửa / rời ngưỡng cửa |
| 11 | `written_note` *(mới)* | Truyền mẩu giấy / viết sổ đưa riêng giữa phòng đông người | **Không** | User + `target_id` | NPC cùng phòng thấy động tác đẩy/truyền giấy | Chỉ áp dụng cho đúng lượt truyền/đọc giấy đó |
| 12 | `nonverbal_signal` *(mới)* | Nháy mắt / hất hàm / ra hiệu kín bằng tay mắt | **Không** | User + `target_id` | Người khác nếu đang nhìn trực diện chỉ thấy cử chỉ mơ hồ | Dùng cho giao tiếp không lời giữa chốn đông người |
| 13 | `video_call` *(mới)* | Gọi video trực tiếp qua camera | **Có** | User + đầu dây bên kia (+ người lọt khung hình / bật loa) | Người cạnh thấy đang quay video | Tắt cam / cúp máy; có khả năng lộ bối cảnh phòng qua camera |
| 14 | `intimate_secluded` *(mới)* | Tương tác thân mật kín đáo ở góc khuất / phòng khóa cửa | **Có** | User + đối tác (`partner_ids`) | Người ngoài cửa chỉ thấy cửa đóng / không thấy bên trong | Mở cửa hoặc có người `at_door` gõ/bước vào (`dramatic`) |
| 15 | `eavesdrop_listen` *(mới)* | Lắng nghe thụ động từ bên ngoài (cửa hé / vách mỏng) | **Có** | Người nghe lén nhận nội dung một chiều (nếu `BARRIER_POOL` cho phép) | Người trong phòng **chưa biết** người nghe lén nằm trong `witnesses` cho tới khi phát hiện | Rời vị trí nghe lén hoặc bị phát hiện ở cửa |

- **Continuity Checks (`interaction_continuity` & `target_continuity`):** `continue` | `exit_to_default` | `switch_state` | `split_events` + kiểm tra giữ nguyên / đổi / mở rộng tập `target_id`.
- **Hard Invariants:** `witnesses` luôn là tập con hợp lệ theo không gian/kênh; `inner_thought`, `written_note`, `nonverbal_signal` không làm mất `sticky` frame nền trước đó; mọi lời đáp của NPC cũng đi qua cùng `reception_policy` để lưu đủ `witnesses` + `observers`.

---

### Miền 5 · Tâm lý, Quan hệ & Nhịp cảnh

- **Trục quan hệ có hướng `src → dst` đã chốt:**
  - `level` (`0–100`): Độ thân thiết nền tảng.
  - `trust` (`0–100`): Mức tin tưởng lời nói / bí mật.
  - `friction` (`0–100`): Độ căng thẳng / bực dọc / oán giận nhất thời (tách độc lập với `level`, giúp nhân vật thân vẫn có thể cọc/dỗi mà không hỏng quan hệ gốc).
  - `pronoun_lock`: Cặp xưng hô phân biệt ngữ cảnh `public` vs `private`.
- **Trạng thái cá nhân & Nhịp cảnh:** `mood` (`normal`, `happy`, `anxious`, `angry`, `sad`, `flustered`) + `mood_intensity` (giảm dần theo thời gian), `reaction_goal`, `scene_vibe` (8 trạng thái) & `tension` (`0–4`).
- **Continuity Checks:** `conversation_continuity` (bám tiếp mạch 1-1 vs câu hỏi mở cho nhóm vs người có trigger mạnh chen lời) | `emotional_continuity` (`steady` / `escalate` / `deescalate` / `trigger_hit`) | `relationship_shift`.
- **Hard Invariants:** Không kích hoạt trigger/cập nhật quan hệ từ sự kiện ngoài `witnesses`; bảo toàn các cạnh đã khóa (`lock == True` / `source in ("world", "manual")`); **NSFW pass-through** cho các cảnh `sensual` / `intimate` giữa nhân vật trưởng thành (tự route sang model Writer phù hợp theo cấu hình).

---

### Miền 6 · Ký ức, Niềm tin & Unified OpenRouter Embedding RAG

- **Phân tầng tri thức:** World Facts (`hard_memory`) · Episodic Events (gắn `witnesses` + `observers`) · Structured Claims & Beliefs (trích xuất bởi Logic LLM kèm `evidence_quote`, nguồn kể và độ tin cậy) · Agenda / Commitments (`due_clock`, `place_id`, `status`).
- **Cơ chế OpenRouter Embeddings API đã chốt (VI + EN):**
  - Gọi trực tiếp endpoint `POST https://openrouter.ai/api/v1/embeddings` bằng `OPENROUTER_API_KEY` sẵn có của người dùng.
  - **Model mặc định đề xuất (đã kiểm chứng trên OpenRouter catalog, hỗ trợ song ngữ Việt + Anh rất tốt):**
    - Mặc định khuyến nghị: `qwen/qwen3-embedding-8b` (**\$0.01 / 1M tokens**, context 40.960) hoặc `baai/bge-m3` (**\$0.01 / 1M tokens**, context 8.194, rất mạnh về cross-lingual Việt–Anh).
    - Tùy chọn cho người dùng đổi trong Settings: `openai/text-embedding-3-small` (\$0.02/1M), `google/gemini-embedding-001` (\$0.15/1M), `google/gemini-embedding-2` (\$0.20/1M), hoặc `nvidia/nemotron-3.5-embed-8b:free` (\$0 cho dev/test).
  - **Chiến lược cache 3 tầng (tối đa 1 request embedding mỗi lượt chơi):**
    1. **Catalog tĩnh (State Pools + Continuity Questions):** Embed **1 lần duy nhất** theo `(embed_model, catalog_hash)` và cache vĩnh viễn trong bảng `embedding_cache` của SQLite.
    2. **Sự kiện / Claim mới:** Embed **1 lần khi commit lượt** (có thể batch các sự kiện của lượt) và cache theo `(embed_model, session_id, turn_id, event_index)`. Tự xóa/cập nhật khi sửa, xóa tin hoặc rẽ nhánh.
    3. **Lúc xử lý lượt chơi:** Chỉ gọi OpenRouter Embeddings **1 lần cho câu query của user** → lấy vector đó chấm cosine song song với **State Pool** (để chọn Top-K trạng thái ứng viên cho Stage 1) và với **Episodic/Belief Memory đã lọc cứng `witnesses`** (để nạp cho Stage 2 & Writer). Khi mất mạng/thiếu key/lỗi API, tự fallback mượt về tìm kiếm từ khóa tiếng Việt có bỏ dấu (BM25/TF-IDF nhẹ).

---

## 4. Điểm xuất phát & Chiến lược Port từ `ec10a6f` (Phương án A)

- **Thao tác Git:** Giữ nguyên `main` tại `ac07082` để làm kho tham chiếu/port, tạo nhánh mới **`v3/world-simulator` xuất phát thẳng từ commit `ec10a6f`**.
- **Nguyên tắc rạch ròi:**

| Nhóm code tại `ac07082` | Quyết định | Chi tiết tệp / thành phần |
| :--- | :---: | :--- |
| **Hạ tầng DB, giao dịch & nhánh** | **Port có chọn lọc** | Schema SQLite WAL, revisions, `idempotency`, checkpoints/branches trong `webui/db.py` + `iso_engine/timeline.py` (gắn vào schema state V3). |
| **Hạ tầng ngân sách & UI công cụ** | **Port ở Bản 2–3** | `iso_engine/request_budget.py`, `webui/player.html`, `webui/quality.html`, các panel `God Mode`, `Debug / X-Ray`, `Sửa / Xóa / Tạo lại` trong `group.html` & `server.py`. |
| **Lõi mô phỏng cũ (regex/hack)** | **KHÔNG port — Viết mới hoàn toàn** | `perception.py`, `turn_logic.py`, `reactions.py`, `event_memory.py`, `agenda.py`, `_route_simulation` trong `turn_pipeline.py`, `_group_answer` trong `eecb983`. |

---

## 5. Lộ trình triển khai từng bản (`Bản 0 → Bản 4`)

### Bản 0 · Khởi tạo nhánh `v3/world-simulator` từ `ec10a6f` & Khung hạ tầng
- Tạo nhánh `v3/world-simulator` từ `ec10a6f` (giữ `docs/WORLD_SIMULATOR_V3_PLAN.md`).
- Thiết kế cấu trúc package lõi mới sạch sẽ (`sim_v3/`) với schema chuẩn cho 6 miền dữ liệu, port lớp persistence SQLite atomic/revision/checkpoint (`webui/db.py`) và `request_budget`, dựng bộ test harness nền tảng.
- **Đầu ra:** Server chạy được trên nhánh mới, dữ liệu session/revision/checkpoint ổn định, test harness pass 100%.

### Bản 1 · 6 Domain Pools, State Continuity Engine & OpenRouter Embedding Retriever
- Triển khai đầy đủ 6 Pool (`ACTION_DURATION_POOL [min, max]`, `SPATIAL_GRAPH` với `parent`/`adjacent`/`sub_zone` + dynamic place creation, `PRESENCE_POOL` với sự kiện ra/vào chứng kiến, `INTERACTION_STATE_POOL` đủ 15 trạng thái với `sticky` mặc định giữ mạch, `PSYCHOLOGY_AXES` tách `level`/`trust`/`friction`, `MEMORY_SCHEMA`).
- Triển khai `CONTINUITY_QUESTION_POOL`, **OpenRouter Embeddings client + SQLite vector cache** (hỗ trợ VI+EN, fallback từ khóa có dấu/không dấu), và **Engine Physical Boundary Validator**.
- Tích hợp giải quyết vocative trong ngoặc kép (`"Bình ơi, ..."`) và tách luồng Stage 1 / Stage 2 ở tầng Engine.
- **Đầu ra:** Kịch bản K25 4 lượt, test 15 interaction states, test dynamic location creation, test witnessed arrival/departure, test filter-before-rank RAG (cả VI & EN) và test mock OpenRouter Embeddings đều đạt 100%.

### Bản 2 · Nối Logic LLM & Decision API vào Dual-Stage Pipeline
- Kết nối Stage 1 (User-scoped): Logic LLM nhận `active_frame` + `Top-K State Pools` (từ Retriever) + `Continuity Questions` + lịch sử góc nhìn User → trả JSON cấu trúc (`events[]`, `state_transition`, `duration_min`, `new_location`, `spatial_move`) qua Validator.
- Hỗ trợ đẩy `Continuity Questions` sang **Decision API** (Microsoft Decision / TypeSafe Jev / GPT-6 Luna) khi cần routing xác suất; Stage 2 (Witness-scoped) chạy Decision trên đúng góc nhìn chung của `witnesses` đã chốt (không còn "Đạo diễn mù").
- Giữ nghiêm trần ngân sách **<= 3 request LLM chính** (`1 Logic + 1 Decision + 1 Writer`) khi bật chế độ tiết kiệm request, cộng tối đa 1 embedding call nhẹ có cache.
- **Đầu ra:** Nâng cấp UI cấu hình Embedding model + hiển thị Active Interaction Frame, Continuity Check và kết quả Validator trong Debug / X-Ray.

### Bản 3 · Natural Claims/Agenda RAG, Micro-Context Writer & Port UI Đầy đủ
- Gộp trích xuất `claims[]` (có `evidence_quote`) và `agenda[]` (lịch hẹn/dự định tự nhiên) vào cùng 1 lượt gọi Logic LLM (0 thêm request).
- Đóng gói **Micro-Context Pack** tối ưu cho model viết 26B/31B (Gemma 4 26B A4B / 31B): tách rạch ròi `[Trạng thái tương tác & người nghe]` + `[Ký ức liên quan đã lọc quyền]` + `[Tâm lý & ý định]`.
- Port hoàn chỉnh các giao diện tốt từ `ac07082`: **Player view**, **Timeline / Branching**, **God Mode (preview + apply)**, **Sửa / Xóa / Tạo lại** (kèm làm sạch cache embedding khi sửa/xóa) và **Chấm A/B**.

### Bản 4 · Living World Tự Chủ & Benchmark Dàn Model Mục Tiêu + NSFW
- Bật **Living World** vận hành theo đồng hồ & đồ thị địa điểm (NPC tự di chuyển theo `travel_min` thực tế, tự sinh sự kiện `departure` / `arrival` có `witnesses` tại điểm đi và điểm đến).
- Chạy **Benchmark đa lượt thật** (K25 + Bến Nghé + cảnh chuyển state/tạo địa điểm động/nhắn tin từ xa/nói lén/NSFW) trên đúng dàn model mục tiêu:
  - **Logic:** DeepSeek V4.1 Flash / GLM-5.3 Flash / Qwen 4 35B
  - **Decision:** Microsoft Decision / TypeSafe Jev / GPT-6 Luna
  - **Writer:** Gemma 4 26B A4B / Gemma 4 31B
  - **Embedding:** `qwen/qwen3-embedding-8b` / `baai/bge-m3`
- Báo cáo số liệu thực tế: tỷ lệ bám mạch & state continuity, 0% rò rỉ trái quyền, chi phí & độ trễ p50/p95, và xác nhận **0% từ chối nhầm ở cảnh NSFW hợp lệ**.

---

## 6. Bảng tổng hợp 6 quyết định đã khóa

| Mục | Quyết định đã chốt |
| :--- | :--- |
| **1. Điểm xuất phát** | **Phương án A** — Tạo nhánh mới từ `ec10a6f`, port có chọn lọc hạ tầng tốt từ `ac07082`, viết mới hoàn toàn lõi Engine V3. |
| **2. Miền Thời gian** | Logic LLM chọn số phút cụ thể trong **`[min, max]`** của Action Duration Pool, Engine kẹp cứng biên + cộng `travel_min` theo đồ thị địa điểm. |
| **3. Miền Địa điểm** | Cây `parent` + `travel_min` + cạnh kề `adjacent` + `sub_zone` + **tự tạo thêm địa điểm/khu vực mới khi đang chơi** (qua kiểm định Engine). |
| **4. Miền Hiện diện** | Tự động tạo **sự kiện quan sát công khai (`witnessed departure/arrival`)** khi NPC rời đi hoặc bước tới địa điểm. |
| **5. Miền Tương tác** | **15 trạng thái** trong `INTERACTION_STATE_POOL` (bổ sung `written_note`, `nonverbal_signal`, `video_call`, `intimate_secluded`, `eavesdrop_listen`); **giữ nguyên `sticky` state** nếu không có dấu hiệu thoát. |
| **6. Miền Tâm lý & RAG** | Tách `friction` khỏi `level` & `trust`; dùng **OpenRouter Embeddings API (hỗ trợ VI + EN)** kèm cache SQLite theo catalog & sự kiện. |

---

## 7. Domain 7 — Responder Role & Turn Handoff Pool (Mở rộng sau Bản 4)

Để giải quyết hiện tượng chọn sai người nói hoặc chỉ gọi cứng 1 người khi cảnh có nhiều chủ thể hợp lệ, đồng thời tuyệt đối không làm rò rỉ hành động kín, V3 chuẩn hóa **Domain 7** trong [pools.py](../sim_v3/pools.py) và [responder.py](../sim_v3/responder.py):

1. **`RESPONDER_ROLE_POOL` (7 vai trò tham gia):**
   - `direct_addressee`, `scene_co_actor`, `action_target`, `frame_partner`: hợp lệ ở Nhịp 1 và được xếp hàng nối tiếp khi trigger cho phép.
   - `intended_audience`: **cấm gọi ở Nhịp 1** khi mới chỉ có chỉ dẫn kín; chỉ nâng cấp lên `exposed_reactor` ở Nhịp 2 **nếu** câu trả lời của NPC #1 thật sự tạo ra sự kiện công khai mà khán giả này chứng kiến.
   - `bystander_witness`: ngưỡng tham gia cao (`decision_threshold = 0.78`), chỉ chen lời ở `open_group_prompt` / `social_disruption_or_shock`.
   - `mentioned_only`: chỉ bị nhắc ngôi thứ 3 hoặc ngoài phạm vi tiếp nhận → **cấm gọi**.
2. **`RESPONDER_TRIGGER_POOL` (8 mẫu kích hoạt, Hybrid RAG):**
   - `direct_address_single`, `direct_address_multi`, `observed_dyad_interaction`, `private_directive_to_public_act`, `open_group_prompt`, `npc_passes_ball`, `sticky_private_turn`, `social_disruption_or_shock`.
3. **3 Quyết định đã chốt cho Multi-Responder & Handoff:**
   - **Private directive → public act** (*nhắn Ngân làm trò cho Hiển coi*): Nhịp 1 chỉ gọi Ngân; Nhịp 2 tự động gọi Hiển nếu Ngân thật sự làm trò công khai, hoặc dừng (`no_public_exposure`) nếu Ngân từ chối/chỉ nhắn lại riêng.
   - **Multi-responder execution**: chạy nối tiếp từng lượt `npc_chain` riêng biệt để bảo toàn góc nhìn epistemic và micro-context từng nhân vật.
   - **Chain budget**: tuân theo `chain_max` trên UI (mỗi lượt `user` hay `npc_chain` độc lập đều giữ `<= 3` LLM call khi bật `three_request_mode`).

---

## 8. Domain 2B — Character Location Tracking, Question Pool & Occupied-Locations Map

Để theo dõi chính xác vị trí từng nhân vật trực tiếp từ diễn biến chat và hiển thị trực quan theo nguyên tắc **"địa điểm nào có người thì hiển thị ra"**, V3 bổ sung **Domain 2B**:

1. **`SPATIAL_TRANSITION_POOL` (7 trạng thái chuyển dịch vị trí trong [pools.py](../rplab/domains/pools.py)):**
   - `stay_here` (giữ nguyên — chặn đứng mọi trường hợp chỉ mới hỏi/rủ rê/hẹn tương lai trong lời thoại).
   - `shift_subzone` (đổi góc đứng trong cùng phòng).
   - `at_doorway` (đứng ngoài ngưỡng cửa / gõ cửa).
   - `depart_in_transit` (đang trên đường đi tới đích).
   - `arrive_known` (đã di chuyển tới địa điểm có sẵn trong cây không gian).
   - `arrive_new_place` (đã di chuyển tới địa điểm mới phát sinh từ chat → tự động mở rộng cây `state["locations"]`).
   - `depart_unspecified` (nhân vật tạm biệt rời khỏi phòng/ra về → chuyển sang node lối ra / `Bên Ngoài / Trên Đường Về`, không để `location_id = null`).
2. **Character Location Question Pool & Dual-Point Chat Tracker ([location_tracker.py](../rplab/domains/location_tracker.py)):**
   - `build_character_location_questions()`: sinh bộ câu hỏi chuẩn `loc_transition__<actor>` + `loc_destination__<actor>` cho cả Stage 1 và Decision API (`run_decision_location_check`).
   - `extract_chat_movements()` + `apply_tracked_movements()` chạy ở **cả 2 chiều**:
     - **Lượt người chơi (Stage 1):** bắt di chuyển của người chơi, bạn đồng hành đi cùng (`Tôi và Ánh đi về phòng trọ`), hoặc lời kể về NPC bước vào/rời đi (`Hiển đẩy cửa bước vào phòng 302`).
     - **Lượt phản hồi của NPC (`commit_v3_npc_reply`):** bắt di chuyển tự thân của NPC trong lời dẫn hành động (ví dụ *Ngân đeo balo mở cửa bước ra ngoài về ký túc xá*), tự động phát sự kiện chứng kiến (`departure` / `arrival`) và cập nhật `interaction_frame`.
3. **Bản đồ Địa điểm Đang Có Người (`occupied_locations_summary` & Sidebar UI trong [group.html](../web/pages/group.html)):**
   - Chỉ render những địa điểm hiện có `>= 1` thực thể (`present`, `at_door`, hoặc `in_transit`), ghim địa điểm của người chơi lên đầu (`Tại đây`), ẩn toàn bộ địa điểm trống, và hỗ trợ đổi/tạo nhanh địa điểm từng nhân vật ngay trên danh sách cast.

---

## 9. Trạng thái hoàn thành (`Bản 0 → Bản 4 + Domain 7 + Time Engine + Domain 2B + Phase 1-2 Cleanup`)

Toàn bộ kiến trúc V3 đã được mô-đun hóa vào `rplab/` và `web/`:

- **Lõi Engine (`rplab/`):**
  - `rplab/domains/`: [pools.py](../rplab/domains/pools.py), [spatial.py](../rplab/domains/spatial.py), [presence.py](../rplab/domains/presence.py), [location_tracker.py](../rplab/domains/location_tracker.py), [time_engine.py](../rplab/domains/time_engine.py), [living_world.py](../rplab/domains/living_world.py), [pronouns.py](../rplab/domains/pronouns.py), [relationships.py](../rplab/domains/relationships.py), [constants.py](../rplab/domains/constants.py).
  - `rplab/epistemic/`: [embeddings.py](../rplab/epistemic/embeddings.py), [lore.py](../rplab/epistemic/lore.py), [continuity.py](../rplab/epistemic/continuity.py), [memory.py](../rplab/epistemic/memory.py), [projection.py](../rplab/epistemic/projection.py).
  - `rplab/pipeline/`: [stage1_logic.py](../rplab/pipeline/stage1_logic.py), [stage2_responder.py](../rplab/pipeline/stage2_responder.py), [v3_pipeline.py](../rplab/pipeline/v3_pipeline.py), [compiler.py](../rplab/pipeline/compiler.py), [orchestrator.py](../rplab/pipeline/orchestrator.py), [writer.py](../rplab/pipeline/writer.py), [judge.py](../rplab/pipeline/judge.py), [translator.py](../rplab/pipeline/translator.py), [legacy_v2.py](../rplab/pipeline/legacy_v2.py), [group.py](../rplab/pipeline/group.py), [request_budget.py](../rplab/pipeline/request_budget.py), [benchmark.py](../rplab/pipeline/benchmark.py).
  - `rplab/storage/`: [db.py](../rplab/storage/db.py), [prompts.py](../rplab/storage/prompts.py), [timeline.py](../rplab/storage/timeline.py).
- **WebUI (`web/`):** [server.py](../web/server.py), [group.html](../web/pages/group.html), [player.html](../web/pages/player.html), [quality.html](../web/pages/quality.html), [occupied_map.js](../web/static/js/occupied_map.js), [xray_helpers.js](../web/static/js/xray_helpers.js).
- **Lệnh kiểm thử & đối chiếu:**
  ```powershell
  py -3 -B -m unittest discover -s tests/v3 -v
  py -3 -B -m unittest discover -s tests/webui -v
  py -3 -B -m rplab.pipeline.benchmark --offline
  ```

# RP Lab

RP Lab là một **trình mô phỏng thế giới để nhập vai nhóm bằng tiếng Việt**. Người chơi sống trong một thế giới có nhiều nhân vật (NPC). Mỗi lượt, engine tính xem bây giờ là mấy giờ, ai đang ở đâu, ai nghe được câu vừa nói và mỗi người nhớ gì. Chỉ sau đó model mới viết lời đáp, và chỉ cho đúng nhân vật cần đáp.

File này dành cho bất kỳ agent hay người nào tiếp quản dự án: để phát triển engine, tạo nhân vật và thế giới, hoặc chỉ để hiểu hệ thống. Đọc phần 1 trước, rồi nhảy tới phần hợp với việc bạn cần làm.

| Việc cần làm | Đọc |
| --- | --- |
| Hiểu dự án là gì, điều gì không được phá | Phần 1 |
| Chạy thử trên máy | Phần 2 |
| Sửa engine, prompt hoặc giao diện | Phần 3, 4, 7, 8 |
| Tạo nhân vật, thế giới, lorebook | Phần 5 |
| Deploy, xem dữ liệu phiên thật | Phần 6 |

---

## 1. Bản chất dự án

### Điều không được đánh mất (theo thứ tự ưu tiên của chủ dự án)

1. **Nhập vai hay là trên hết.** Nhân vật nói đúng giọng, đúng tính cách, đúng xưng hô. Mọi tính năng khác phục vụ điều này.
2. **Một dòng thời gian, nhân quả chỉ đi tới.** Không ai biết chuyện chưa xảy ra hoặc chuyện mình không chứng kiến. Không ai ở hai nơi cùng lúc.
3. **Nhiều nhân vật nhưng không ai nói chen.** Người được gọi tên mới đáp. Ai nghe thấy mà không được gọi thì gộp lại thành một dòng phản ứng xám không lời.
4. **Engine làm phần lớn việc, AI chỉ lấp chỗ trống.** Mỗi lượt chỉ có khoảng ba lần gọi model: Logic (JSON có cấu trúc), Decision (chọn nhãn, xác suất) và Writer (viết văn). Phần còn lại là luật, tra cứu, cơ sở dữ liệu và RAG.
5. **Nội dung 18+ phải đi qua được.** Engine không chủ động đẩy nội dung, nhưng không được chặn hay làm nhạt khi cảnh thật sự đi tới đó. Model Logic và Decision chỉ thấy nhãn và con số; chỉ Writer thấy chữ thật.

Thứ tự đánh đổi: **chất lượng trước, rồi mới tới chi phí.** Chủ dự án chấp nhận chờ khoảng 8–15 giây mỗi lượt nếu lời văn hay hơn. OpenRouter là nhà cung cấp chính. Writer và Logic cũng chạy được trên một server OpenAI-compatible tự host (llama.cpp, vLLM) qua provider `custom` (xem phần 6).

### Người dùng

Chủ dự án và vài người bạn. Mỗi người có một **vault** riêng: nhập khóa vault là mở đúng phiên chơi, thế giới, lorebook và API key của người đó. Không có tài khoản. Chơi trên cả máy tính lẫn điện thoại (PWA trên iPhone).

### Các thế hệ engine

| Tên | Là gì | Trạng thái |
| --- | --- | --- |
| V2 | Đạo diễn LLM + Writer, chưa có mô phỏng thế giới | Mã còn trong `rplab/pipeline/legacy_v2.py`. Bố cục prompt của Writer V2 vẫn là mặc định vì cho lời văn hay nhất. |
| V3 | Mô phỏng thế giới: nhân chứng, vị trí, đồng hồ, trí nhớ theo người | Lõi của mọi phiên hiện nay. State mang `state_version`; state cũ được nâng cấp lúc đọc (`rplab/world/state.py`). |
| V4 | Vỏ mới: FastAPI, vault, giao diện React, lorebook `rplab-lore-1`, Logic chạy DeepSeek | Bản đang chạy thật. |

Khi đọc code, "V3" thường là lõi mô phỏng, "V4" là lớp vỏ và các tính năng gắn trên lõi đó.

---

## 2. Chạy trên máy

Yêu cầu: Python 3.11+, Node 20+.

```powershell
py -3 -m pip install -r requirements.txt
cd webapp; npm ci; npm run build; cd ..
```

Tạo file `.env` ở gốc repo (không commit file này):

```
OPENROUTER_API_KEY=...        # bắt buộc: Writer, Logic, Decision, embedding
OPENROUTER_DEV_API_KEY=...    # tùy chọn: key riêng cho benchmark và eval, để tách khỏi chi phí chơi thật
GEMINI_API_KEY=...            # tùy chọn
VERTEX_API_KEY=...            # tùy chọn
VENICE_API_KEY=...            # tùy chọn
CUSTOM_API_KEY=...            # tùy chọn: server OpenAI-compatible tự host (Writer, Logic, danh sách model)
LOGIC_API_KEY=...             # tùy chọn: server Logic riêng; trống thì Logic dùng key của nhà cung cấp
AGY_BYOM_URL=...              # tùy chọn
```

Khi vault đã mở, các key lưu trong vault được dùng thay cho key trong `.env`. Settings không bao giờ chứa key: `rplab/providers/endpoints.py` là chỗ duy nhất chọn key cho mỗi lần gọi. Settings cũ còn giữ key sẽ được chuyển vào vault lúc mở khóa.

Tạo một vault rồi chạy server:

```powershell
py -3 web/v4_app.py vault create --name "Tên" --owner
py -3 web/v4_app.py --port 8800
```

Lệnh `vault create` in khóa vault **đúng một lần**. Mở `http://127.0.0.1:8800/app/` và nhập khóa đó.

- **Dữ liệu thử nằm riêng:** đặt biến `RPLAB_DB` trỏ tới một file SQLite khác để không đụng `data/rplab.db`.
- **Trên Windows:** `run.bat` chạy server ở cổng 7861 và mở `/app/`.
- **Sửa giao diện cho nhanh:** chạy `npm run dev` trong `webapp/`. Vite đọc `webapp/vite.config.ts` để chuyển `/api` và `/v4` sang server Python.

---

## 3. Kiến trúc

### Thư mục

```
web/v4_app.py        FastAPI: vault, /app/ (React build), /v4/*; chuyển /api/* sang web/server.py
web/server.py        Bộ xử lý HTTP của engine, chỉ chạy qua v4_app: lượt chơi (SSE), phiên, settings, lorebook, prompt
webapp/              Giao diện React 19 + Vite + TypeScript (Messenger-style, mobile-first)
rplab/
  pipeline/          Một lượt chơi chạy qua đây (xem 3.2)
  domains/           Luật của thế giới: thời gian, không gian, có mặt, quan hệ, xưng hô, ngân hàng nhãn
  epistemic/         Ai biết gì: nhân chứng, trí nhớ, cảnh, lorebook, embedding/RAG
  providers/         Gọi model: llm.py (Writer, streaming), decisions.py (Decision + Logic JSON), spend.py (sổ chi phí)
  schemas/           Định dạng card nhân vật, thế giới; chuyển đổi từ định dạng cũ
  storage/           SQLite (db.py), vault, settings (schema + nâng cấp), prompt registry, timeline / God Mode
  world/             state.py: tạo state mới, nâng cấp state cũ lúc đọc; commitments.py: việc đang nợ
  text/              Tên riêng, từ vựng tiếng Việt
prompts/prompts_default.json   Mọi đoạn prompt của engine, theo khóa (writer.*, director.*, logic.*...)
data/                Dữ liệu runtime: rplab.db, prompts_custom.json (đã commit), errors.log
tests/               v3/ (lõi mô phỏng), v4/ (Writer, đạo diễn, xưng hô, lorebook), webui/ (server, routing),
                     golden/ (snapshot cả lượt chơi, mọi lần gọi model được trả lời offline)
deploy/              rplab.service và update.sh cho VPS
docs/                Kế hoạch và ghi chú thiết kế (xem phần 9)
.agents/skills/rplab-v4-creator/   Skill tạo nội dung cho mọi AI (xem phần 5)
samples/, st_presets/              Thế giới mẫu, preset SillyTavern để tham khảo
```

Thư mục `archive/` chỉ có trên máy cũ và không được commit.

### Một lượt chơi (phiên mô phỏng)

Giao diện gửi `POST /api/group/turn` và nhận lại một luồng SSE. Server xử lý trong `web/server.py` (`_group_turn`), qua các bước sau:

1. **Phase 1, định tuyến** (`orchestrator.route_turn` → `v3_pipeline.route_v3_turn`):
   - **Logic** (`stage1_logic.py`, mặc định `deepseek/deepseek-v4.1-flash-1214`, JSON mode) đọc tin người chơi. Nó trả về: người chơi đi đâu, mất bao lâu, nói với ai, các câu hỏi cho tình huống kế tiếp. Prompt của Logic viết như một spec TypeScript.
   - **Logic kiêm đạo diễn** (`director.py`, tùy chọn `use_director`, mặc định bật). Cùng lần gọi đó, Logic trả thêm `direction`:
     - `world_events`: thế giới tự đổi gì vì lượt này, chỉ trong các loại cố định của `pools.WORLD_CHANGE_POOL` (`arrive`, `leave`, `move`, `mood`, `bond`, `happening`).
     - `steps`: các bước nối nhau sau lượt này, JSON chặt. Mỗi bước: `step_id`, `actor`, `location`, `via` (`in_person` / `aside` / `call` / `text`; `aside` là nói riêng tại chỗ, người xung quanh không nghe), `targets`, `mode` (`speak` / `act`), `action_type` (enum `pools.STEP_ACTIONS`: `reply`, `relay_order`, `call_someone`, `summon`, `react`, `escort`, `depart`, `observe`, `prepare`, `work_on`), `then_go`, `with`, `commitment` (mã việc đang nợ, chỉ cho `work_on`; xem "Những gì engine giữ qua nhiều lượt"). Không có trường ghi chú: đạo diễn chỉ điều phối ai làm gì, ở đâu, tới ai. Thái độ, lời lẽ, đồng ý hay từ chối do Writer quyết theo thẻ nhân vật và lorebook; Writer chỉ nhận một dòng việc cơ học dựng từ `action_type`. Một nhân vật có thể có nhiều bước. Bước ở nơi người chơi không có mặt là cảnh cắt. Ví dụ: sếp bảo thư ký cho người dẫn phạm nhân lên → thư ký đáp, gọi cai ngục; cai ngục đáp qua điện thoại; cai ngục vào buồng gọi phạm nhân ra; phạm nhân phản ứng rồi cả hai lên đường.

     Engine diễn lại kịch bản trên thế giới trước khi ai nói, từng bước một, và bỏ bước không thể xảy ra: người chưa nhận được tin (tin chỉ lan qua bước trước: nói trực tiếp thì cả phòng nghe, gọi/nhắn thì người nhận nghe), người đang ở chỗ khác hoặc đang trên đường (đi quá 3 phút là chưa tới kịp), người bị `/mute`. Người chơi gọi thẳng ai thì người đó luôn có bước; người bị ép nói (trích dẫn trả lời, `/say`) đi trước. Tối đa `pools.DIRECTOR_MAX_BEATS` (6) bước, chạy hết dù `chain_max` nhỏ hơn (`chain_max` = 0 thì tắt).

     Các bước hợp lệ thành **hàng đợi** `state.script_queue = {id, steps, cursor, status}` (`running` / `paused` / `done` / `cancelled`); mỗi bước có `label` do engine dựng ("Thảo Vy · gọi điện → truyền lệnh cho Hoàng Nhi"). Server phát SSE `queue_state` (các bước chưa xong, bước đang viết, trạng thái) khi bắt đầu và sau mỗi commit; chat hiện danh sách đó phía trên ô nhập, bước xong thì biến mất. Mỗi tin được lưu kèm state ngay trước nó, nên state đó giữ đúng `cursor` của bước:
       - **Dừng**: client gửi `POST /api/group/simulation/script {action: "stop", request_id}`; server không commit lượt đó (kể cả khi đã chạy gần xong) và để hàng đợi `paused` ở bước đang dở.
       - **Chạy tiếp**: chạy `steps[cursor]` mà không gọi lại Logic, rồi tiếp tới hết.
       - **Hủy hàng đợi** (`action: "cancel"`) hoặc gửi tin mới: bỏ phần còn lại.
       - **Làm lại** một tin bất kỳ trong chuỗi (bước k): quay về state trước bước k, xóa tin k trở đi, viết lại bước k rồi chạy tiếp k+1…. Làm lại tin đầu tiên sau lượt người chơi thì Logic lập lại các bước.

     Nhân vật chỉ đi tới `location` khi bước của họ được diễn, nên chuỗi bị ngắt giữa chừng không để lại dấu vết. Nhịp gọi/nhắn do engine giao tới đầu bên kia, không đoán từ văn. Nhịp bị bỏ ghi trong Debug/X-Ray ("Đạo diễn"). Không có `direction` hợp lệ thì lượt chạy y như trước.

     Ngoài người có mặt, tâm trạng và kế hoạch, đạo diễn còn thấy `bonds`: các cặp nhân vật thân hay đang căng với nhau ở cảnh này (tối đa 12 cặp). Thay đổi quan hệ chỉ được giữ khi hai người thật sự chạm nhau trong lượt; còn lại vào `dropped`. Lời nói riêng, cuộc gọi hay tin nhắn giữa hai nhân vật tới đúng người được nhắc tên, không rơi về người chơi.
   - **Các vòng Decision** (`decision_rounds.py`, với `stage2_director.direct` làm R2) hỏi Decision API các câu trắc nghiệm có xác suất:
     - ai nói tiếp;
     - nhịp cảnh (`scene_vibe`);
     - kênh nói chuyện;
     - module nào bật;
     - từng NPC cảm thấy gì (appraisal).
   - **Responder** (`stage2_responder.py`) chốt người đáp, hàng đợi các NPC nói tiếp, và các phản ứng xám.
   - Kết quả là `decision` cùng `state` mới. Nhịp cảnh của đạo diễn được ghi vào `state.scene_vibe` ngay ở bước này.
2. **Phase 2, dựng prompt** (`orchestrator.compile_turn` → `compiler.compile_context_4zones`):
   - Đầu tiên engine thu hẹp thế giới theo góc nhìn của người nói: chỉ những gì người đó đã chứng kiến (`scoped_pack`, `project_history`).
   - Sau đó lorebook V4 được kích hoạt theo người có mặt, địa điểm, kênh và nhịp cảnh.
   - Prompt chia thành 4 vùng (zone):
     - Zone 1–3: luật, thế giới, hội thoại. Chỉ được nối thêm, không sửa phần trước, để model giữ được prompt cache.
     - Zone 4: mọi thứ đổi theo lượt, xếp từ "để tra" tới "để làm ngay":
       1. Tham khảo: hồ sơ người nói, lore, lưu ý diễn xuất, bảng kiểm, văn phong.
       2. Sự thật lúc này: tránh lặp, giờ và nơi chốn, trang phục và cơ thể, trí nhớ, ký ức, mạch truyện, góc nhìn.
       3. Của riêng lượt này: việc đang nợ, chỉ đạo đạo diễn, tín hiệu người chơi, xưng hô.
       4. Tin cần đáp lại, rồi đúng một dòng nhắc (`writer.final_cue`). Không đặt thêm luật chung nào sau tin này.
     - Hội thoại ở Zone 3 có dòng `[Cảnh: nơi · giờ]` mỗi khi đổi chỗ hoặc cách từ 10 phút, vì người nói không chứng kiến mọi lượt.
3. **Writer** (`writer.render_turn`, mặc định Gemma 4 31B qua OpenRouter) viết lời đáp và stream về giao diện. Nếu model từ chối, Writer có đường lui sang model khác. Lời của nhân vật sau đó được kiểm tra lỗi xưng hô (`domains/pronoun_slip.py`); chỉ khi chắc chắn có lỗi thì mới gửi một yêu cầu sửa nhỏ.
4. **Commit** (`v3_pipeline.commit_v3_npc_reply` → `db.commit_simulation_turn`):
   - Ghi sự kiện, nhân chứng, trí nhớ và đồng hồ.
   - Lưu bản trạng thái *trước* lượt (`turn_snapshots`) để tạo lại câu đáp hoặc xoá tin.
   - Tăng `simulation_revision`. Mọi thao tác ghi đều so revision này để chặn ghi đè lẫn nhau.
5. Nếu còn NPC trong hàng đợi, các lượt `npc_chain` chạy tiếp, mỗi lượt một bong bóng, có hiệu ứng "đang gõ…".

### Những gì engine giữ qua nhiều lượt

Logic chỉ đọc 4 tin gần nhất, Writer chỉ có một cửa sổ hội thoại. Những gì phải sống lâu hơn thế do engine giữ trong `state`:

- **Việc đang nợ** (`rplab/world/commitments.py`, `state.commitments`). Người chơi nhờ một nhân vật làm một việc cụ thể ("lát đếm lại số ghế giúp mình"), hoặc tự hứa làm gì cho ai:
  - Logic ghi việc mới (`commitments`, op `new`) khi trích được đúng lời nhờ trong tin người chơi, và ghi `accepted` / `refused` / `done` / `cancelled` (op `update`) khi trích được lời của người làm hoặc của người chơi. Engine bỏ op nào không có bằng chứng (ghi trong X-Ray, mục "Việc đang nợ").
  - Mỗi lượt Logic nhận `open_commitments`, kể cả khi lời nhờ đã trôi khỏi 4 tin nó đọc. Việc chưa có trả lời kèm luôn câu đáp của người làm (`owner_said`).
  - Việc chỉ thành "xong" khi đạo diễn cho người làm một bước `work_on` và người đó làm thật trên màn hình; người chơi hỏi tới việc thì bước đầu tiên là `work_on`. Bước `reply` / `react` / `prepare` mang mã việc của chính người đó cũng được coi là `work_on`.
  - Writer của người biết việc đó nhận khối "[VIỆC ĐANG NỢ]" ở Zone 4: việc CHƯA LÀM không được tả như đã xong, không bịa kết quả, không giả vờ quên. Việc xong còn hiện thêm 20 lượt để kết quả được giữ.
  - Việc mở quá 24 giờ trong game (hoặc quá hẹn 12 giờ) thì hết hạn; tối đa 8 việc mở.
- **Lịch sinh hoạt và lịch hẹn.** `cast[].schedule_hint` của thế giới (sáng / chiều / tối / đêm ở đâu) đưa nhân vật đi đúng giờ. Kế hoạch có giờ và nơi chốn mà bộ tách ký ức đọc được trở thành lịch hẹn trong `state.agenda`; trước mỗi lần đồng hồ chạy, engine đưa các nhân vật có hẹn tới đó. Người chơi không bao giờ bị engine tự di chuyển.

### Các tùy chọn ảnh hưởng tới Writer

Tùy chọn được lưu trong settings của vault, scope `group`. Giao diện gửi chúng theo mỗi lượt.

- `writer_style`: `concise`, `neutral` (mặc định) hoặc `detailed`. Chọn ở tab **Thế giới → Văn phong**.
- `chain_max`: số NPC tối đa được nói nối nhau trong một lượt khi không có kịch bản đạo diễn. Kịch bản đạo diễn chạy hết các bước của nó (tối đa 6); `chain_max` = 0 thì tắt kịch bản.
- `director_script`: đạo diễn sinh hàng đợi nhiều bước (mặc định bật). Tắt thì Logic chỉ quyết thế giới tự đổi gì, engine tự chọn ai đáp như trước, Logic nhanh và rẻ hơn.
- `use_director`: Logic kiêm đạo diễn (mặc định bật). Đổi lại khoảng +4 giây và +$0.0006 mỗi lượt người chơi (lượt có kịch bản dài tới ~$0.003).
- `lore4_*`: độ sâu quét, ngân sách token, số mục lore tối đa.

---

## 4. Dữ liệu

### Bảng SQLite (`data/rplab.db`, chế độ WAL)

| Bảng | Nội dung |
| --- | --- |
| `sessions` | Mỗi phiên gồm `pack` (thế giới + nhân vật), `state` (trạng thái động) và `history` (tin nhắn). Có `vault_id`. |
| `turn_snapshots` | Trạng thái nén trước mỗi lượt, dùng để tạo lại và xoá. |
| `timeline_checkpoints` | Điểm lưu và nhánh rẽ (`/checkpoint`, God Mode). |
| `traces` | X-Ray của từng lượt: prompt, quyết định, chi phí. Dùng để gỡ lỗi phiên thật. |
| `memory_atoms`, `embedding_cache` | Trí nhớ dạng mảnh và vector cho RAG. |
| `settings`, `lorebooks` | Theo vault. Lorebook V4 nằm ở scope `lore4`. |
| `spend_ledger` | Mọi lần gọi model có tính tiền, gắn với vault, phiên và mục đích. |

### Prompt

`prompts/prompts_default.json` là bản gốc của engine. Còn `data/prompts_custom.json` là **các chỉnh sửa Prompt Studio của chủ dự án** (tab Thế giới của `/app/`, chỉ vault chủ thấy và sửa được): đã commit, chồng lên bản gốc theo từng khóa. **Không được sửa hay xoá nó nếu chủ dự án chưa đồng ý.** Muốn thay đổi hành vi thì sửa bản gốc, và nhớ kiểm tra xem khóa đó có đang bị bản custom đè không.

Khi sửa `prompts_default.json`, hãy chèn hoặc sửa đúng chỗ cần đổi. Đừng `json.dump` lại cả file, vì cách đó định dạng lại toàn bộ file và làm diff phình ra.

Mọi đoạn chữ engine gửi cho model đều nằm trong registry này, không đoạn nào viết cứng trong code: code chỉ gọi `prompts.get_text` / `render` / `compose` theo khóa. Mỗi mục có một trong ba loại (`kind`):

- `text` (mặc định): chỉnh tự do trong Studio.
- `rules`: luật hành vi nằm trong một khung (luật Logic, luật tách ký ức...). Chỉnh được, không được để trống.
- `frame`: khung cấu trúc engine đọc (vai trò, payload, kiểu JSON trả về). Studio chỉ cho xem; bản custom đè lên khung bị bỏ qua. `slots` chỉ ra mục `rules` nào lấp vào `{slot}` nào, `prompts.compose` ghép chúng lại.

`rplab/pipeline/prompt_catalog.py` ghép system prompt hoàn chỉnh của từng vai cố định (Logic ba chế độ, tách ký ức, tóm tắt cảnh, đời sống ngoài màn hình, thích nghi nhân vật, sửa bản đồ, quan hệ ban đầu, trợ lý soạn card) bằng đúng hàm engine gọi; Studio hiện chúng ở mục «Bản ghép gửi model». Prompt Writer và câu hỏi Decision đổi theo từng lượt nên xem ở X-Ray.

Bỏ một nhóm khóa khỏi engine thì thêm tiền tố của nó vào `retired` (kèm lý do): chỉnh sửa cũ còn nằm trong file custom sẽ hiện ở Studio là «không còn tác dụng» để chủ dự án tự xoá. Thêm khóa mới thì `tests/v4/test_prompt_registry.py` kiểm tra khóa có được code dùng, có thuộc nhóm, và khung với luật khớp nhau.

### Xoá, tạo lại và God Mode

- **Tạo lại một câu:** thay câu đó và mọi tin phía sau.
- **Xoá tin cuối:** đưa thế giới về bản trạng thái trước tin đó.
- **Xoá tin ở giữa:** chỉ xoá chữ, thế giới giữ nguyên.
- **Chỉnh thế giới trực tiếp** sau tin cuối (God Mode, lệnh đạo diễn, tua giờ, sắp lại vị trí, chốt cảnh): tin cuối bị đánh dấu `world_edited_after`. Khi đó xoá tin này không hoàn tác phần đã chỉnh.

Lệnh đạo diễn gõ thẳng trong ô chat:

| Lệnh | Tác dụng |
| --- | --- |
| `/skip` | Tua thời gian. |
| `/move` | Chuyển một nhân vật tới chỗ khác. |
| `/mood` | Đặt tâm trạng của nhân vật. |
| `/rel` | Chỉnh quan hệ giữa hai người. |
| `/fact` | Thêm một điều chỉ một số nhân vật biết. |
| `/mute`, `/unmute` | Cho nhân vật im lặng hoặc nói lại. |
| `/checkpoint` | Lưu một điểm để quay lại hoặc rẽ nhánh. |
| `/say` | Bắt một nhân vật nói tiếp, kèm hướng dẫn. |
| `/goto` | Cắt cảnh sang một nơi (`/goto thư viện`) hoặc chỗ một người (`/goto @Vy`). Để trống: camera về chỗ bạn. Viết thẳng trong tin nhắn cũng được: "Cắt cảnh sang thư viện". |
| `/event` | Chèn một biến cố tại chỗ camera đang ở. |

Danh sách đầy đủ ở đầu file `rplab/pipeline/director_commands.py`.

---

## 5. Tạo nhân vật, thế giới và lorebook

Dùng skill **`.agents/skills/rplab-v4-creator/`**. Agent nào cũng đọc được skill này, kể cả khi agent đó không hỗ trợ "skill": cứ đọc `SKILL.md` như một tài liệu hướng dẫn.

- Định dạng gồm `char-v2` (nhân vật), `world-v2` (thế giới) và `rplab-lore-1` (lorebook, xem `docs/LORE_SCHEMA.md`). Khung mẫu nằm trong `assets/`.
- Kiểm tra file: chạy `py -3 .agents/skills/rplab-v4-creator/scripts/validate.py <file.json>` từ gốc repo. Hãy sửa mọi cảnh báo về giọng nói, không chỉ lỗi cú pháp.
- Dùng trên một AI chat web (Venice…) không đọc được repo: dán `docs/RPLAB_CREATOR_SKILL.md` làm system prompt. File này gộp cả skill, mẫu và một danh sách tự kiểm thay cho validator. Sửa skill thì sửa luôn file này.
- **Nguyên tắc quan trọng nhất:** Writer bắt chước *theo nghĩa đen* mọi chữ trong card.
  - Viết phương ngữ bằng chính từ ngữ của vùng đó, không mô tả kiểu "giọng Nam Bộ".
  - Không dùng "..." trong câu mẫu, nếu không nhân vật sẽ ngập ngừng ở mọi câu.
  - Ít mà chắc: 5–15 địa điểm, 0–3 module, 2–6 mục lore.
- Giao diện nhập file ở tab **Thế giới**. Lorebook nhập ở **Thế giới → Lorebook**.

---

## 6. Vận hành bản đang chạy

- **Địa chỉ:** https://rplab.skai0o0.id.vn, qua Cloudflare Tunnel.
- **Máy chủ:** `vietrp-server` (Debian 12), truy cập qua Tailscale bằng `ssh root@vietrp-server`.
- **Dịch vụ:** `/opt/rplab`, chạy bằng systemd `rplab.service` tại `127.0.0.1:7861`, với môi trường Python `.venv-v4`.
- **Máy chủ chạy nhiều dịch vụ khác:** chỉ đụng tới `rplab`.

Deploy sau khi đã push lên `main`:

```powershell
ssh root@vietrp-server 'cd /opt/rplab && git pull --ff-only -q && bash deploy/update.sh'
```

`update.sh` làm lần lượt:
- sao lưu DB vào `/root/backups`;
- cài thư viện Python;
- build lại webapp;
- khởi động lại dịch vụ;
- kiểm tra `/v4/vault/status` và `/app/`.

Hướng dẫn cài từ đầu ở `docs/DEPLOY_VPS.md`.

- **Gỡ lỗi một phiên thật:** đọc dữ liệu từ DB *trên VPS*, bảng `sessions` và `traces`, chỉ đọc. DB trên máy cá nhân không có phiên thật. Trên VPS không có pytest; chạy test bằng `.venv-v4/bin/python -m unittest tests.v4.test_writer_scene_voice` (thay bằng module cần chạy).
- **Chi phí:** chạy `py -3 -m rplab.providers.spend --days 7`, hoặc xem thẻ "Chi phí" trong phần cài đặt model. Một câu đáp tốn khoảng $0.0012, trong đó Writer chiếm khoảng 75%. Khi chạy eval hay benchmark, dùng `OPENROUTER_DEV_API_KEY`.
- **Prompt cache:** chỉ tin con số `cached_tokens` mà nhà cung cấp trả về (xem trong X-Ray hoặc sổ chi phí). Không tin bảng giá. Nhà cung cấp NextBit không bao giờ cache. Inferact vLLM có cache. Với Venice, Writer gửi `prompt_cache_key` theo phiên để cache trúng.
- **Chọn endpoint OpenRouter** (`rplab/providers/or_routing.py`): mỗi loại việc (Logic, memory atoms…) được gửi tới 3 endpoint rẻ nhất cho đúng tỉ lệ token của nó, bỏ endpoint chậm hơn trung vị. Tắt bằng `RPLAB_OR_ROUTING=off`.
- **Model tự host** (provider `custom`): đặt Base URL (ví dụ `https://host/v1`) và model trong cài đặt; key là `CUSTOM_API_KEY` của vault. Logic dùng chung server và key với Writer nếu cùng Base URL. Những điều đã gặp với llama.cpp sau Cloudflare Tunnel: mọi request phải có User-Agent `RP-Lab/4` (Cloudflare chặn `Python-urllib`); tắt suy nghĩ phải gửi cả `enable_thinking`; Logic được stream để proxy không cắt kết nối sau khoảng 100 giây.

---

## 7. Kiểm thử và đánh giá

```powershell
py -3 -m pytest -q tests                  # toàn bộ, khoảng 460 test, chừng 1–2 phút
py -3 -m pytest -q tests/v4               # chỉ phần Writer, xưng hô, lorebook
cd webapp; npm run build                  # kiểm tra TypeScript và build giao diện
py -3 -m rplab.pipeline.logic_eval        # 31 tình huống có nhãn cho Logic (tốn tiền, dùng dev key)
py -3 -m rplab.pipeline.logic_eval --director   # cùng bộ đó, Logic kiêm đạo diễn
py -3 -m rplab.pipeline.logic_eval --suite sandbox   # 5 tình huống đạo diễn giữa các nhân vật (thế giới K25)
py -3 -m rplab.pipeline.sandbox_metrics  # đo phiên đã chơi: bao nhiêu chuyện xảy ra giữa các nhân vật
```

- Phải chạy `pytest` với đường dẫn `tests`. Gọi `pytest` trơn ở gốc repo sẽ lỗi import `tests.v3`.
- **Golden snapshot** (`tests/golden`): vài cảnh chơi trọn vẹn qua đúng handler của server, mọi lần gọi model được trả lời offline. Bản ghi (mọi request gửi model, SSE, phiên đã lưu) phải khớp `tests/golden/snapshots/`. Refactor không được làm đổi bản ghi; thay đổi hành vi có chủ ý thì xem diff kỹ rồi ghi lại bằng `RPLAB_UPDATE_SNAPSHOTS=1`.
- `logic_eval --provider agy_byom`, hoặc `--provider custom --base-url https://host/v1`, chạy bộ eval trên gateway miễn phí hoặc server tự host.
- Kiểm tra giao diện bằng cách chạy `web/v4_app.py` với `RPLAB_DB` trỏ vào một DB nháp, rồi tự thao tác trong trình duyệt.
- Mọi thay đổi về prompt hay model nên được so A/B trên lượt thật trước khi kết luận. Lấy prompt từ `traces` trên VPS và gửi lại cho model. Mỗi lần thử như vậy chỉ tốn vài phần nghìn đô.

---

## 8. Quy tắc khi làm việc trong repo này

- **Tìm nguyên nhân gốc.** Khi có lỗi, trước hết xác định thao tác đó lần nào cũng lỗi hay chỉ thỉnh thoảng, bằng dữ liệu thật (traces, DB). Sau đó sửa ở tầng gốc, không vá triệu chứng.
- **Giao diện:** không dùng emoji hay icon font. Mọi biểu tượng phải là SVG (xem `AGENTS.md`). Biểu tượng có sẵn nằm trong `webapp/src/components/Icons.tsx`.
- **Chỉ commit và push khi chủ dự án yêu cầu.** Câu "Deploy luôn" nghĩa là commit, push rồi deploy. Commit đúng các file mình sửa, liệt kê theo tên. Không commit `.claude/`, `.env` hay file của phiên làm việc khác.
- **Không đụng dữ liệu thật** của người chơi, cũng không đụng `data/prompts_custom.json`. Thử nghiệm thì dùng DB nháp.
- **Ngôn ngữ:** chủ dự án viết tiếng Việt. Hãy trả lời bằng tiếng Việt, ngắn gọn, rõ đã làm gì và đã kiểm chứng ra sao.
- **Ý tưởng đang để ngỏ:** chuỗi chỉ thị Gamemaster (`docs/GM_DIRECTIVES_PLAN.md`) mới đang ở giai đoạn bàn ý tưởng. Đừng tự xây khi chủ dự án chưa quyết.
- **Hướng thiết kế:** ưu tiên chuyển quyết định của AI thành luật trong ngân hàng nhãn (`rplab/domains/pools.py`), thay vì thêm một lần gọi model nữa.

### Những cái bẫy đã gặp

- **Nhịp cảnh đứng yên:** dữ liệu suy ra trong Phase 1 phải được ghi vào `state` thì Phase 2 mới thấy. Từng có lỗi `scene_vibe` của đạo diễn không bao giờ được ghi lại, khiến cảnh nào cũng ở nhịp "Sôi nổi / cà khịa" và lore cho cảnh thân mật không bao giờ bật.
- **Prompt đổi mà hành vi không đổi:** trước khi kết luận "prompt không có tác dụng", hãy xem khóa đó có bị `data/prompts_custom.json` đè không.
- **Câu ví dụ trong prompt thành khuôn:** Writer (Gemma) chép câu ví dụ trong prompt như một mẫu bắt buộc. Viết luật ở dạng điều kiện, và nói rõ cái gì là mặc định.
- **Kiểm tra xưng hô báo nhầm:** nếu báo nhầm, model sửa lỗi sẽ làm hỏng cả câu thoại vốn đúng. Phép kiểm tra phải ưu tiên độ chính xác, thà bỏ sót còn hơn báo sai.
- **Mất prompt cache:** Zone 1–3 chỉ được nối thêm. Đưa nội dung thay đổi theo lượt vào Zone 1–3 sẽ làm mất cache.

---

## 9. Tài liệu khác

| File | Nội dung |
| --- | --- |
| `docs/V4_MODERNIZATION_PLAN.md` | Kế hoạch V4 theo giai đoạn, các quyết định về giao diện, câu hỏi còn mở |
| `docs/WORLD_SIMULATOR_V3_PLAN.md` | Thiết kế lõi mô phỏng: nhân chứng, trí nhớ, thời gian |
| `docs/REFACTOR_PLAN.md` | Kế hoạch gộp V2/V3/V4 thành một kiến trúc (GĐ0–GĐ5), kèm tiến độ |
| `docs/SANDBOX_PLAN.md` | Quan hệ nhân vật với nhân vật, thế giới không xoay quanh người chơi |
| `docs/ARCHITECTURE_CURRENT.md` | Bản đồ module từ thời V3. Đã cũ; README là nguồn đúng |
| `docs/ROLEPLAY_BEHAVIORAL_CORE.md` | Hành vi nhập vai cốt lõi mà engine phải giữ |
| `docs/LORE_SCHEMA.md` | Định dạng lorebook `rplab-lore-1` |
| `docs/DEPLOY_VPS.md` | Cài và vận hành trên VPS |
| `docs/GM_DIRECTIVES_PLAN.md` | Ý tưởng dài hạn, chưa xây |
| `AGENTS.md` | Quy tắc giao diện bắt buộc |

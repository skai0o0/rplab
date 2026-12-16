# Kế hoạch: quan hệ NPC ↔ NPC và thế giới không xoay quanh người chơi (ghi 2026-12-16)

Gộp hai mục còn yếu trong bản đánh giá: **quan hệ NPC ↔ NPC (~50%)** và **sandbox, NPC không xoay quanh
user (~35%)**. Đây là bản chi tiết của ROADMAP §7 (mầm drama) và §8, xếp lại theo thứ tự làm được.

## 1. Gốc chung

Hai mục cùng ba gốc. Sửa từng gốc thì cả hai mục cùng lên.

| Gốc | Chỗ trong code | Hệ quả |
|---|---|---|
| A. Người quyết "ai làm gì" (director trong Logic) chỉ thấy quan hệ với người chơi | `director.payload_extras` chỉ có `rel_to_user` (`director.py:213`); luật D6 ghi bond "thường 'user'" (`director.py:111`) | Quan hệ NPC ↔ NPC có trong dữ liệu, Writer thấy qua khối góc nhìn, nhưng không bao giờ khiến ai hành động. Quan hệ giữa NPC gần như đứng yên |
| B. Thế giới chỉ chuyển khi người chơi gõ | Nút Tiếp (Enter trống) không gọi Logic, không đẩy đồng hồ (`v3_pipeline.py` nhánh `continuation`, `duration_minutes: 0`); đời sống ngoài màn hình cấm ai đi vào cảnh người chơi (`offscreen.py:25`) | Không có nhịp NPC tự khởi xướng. Cảnh lặng thì đứng im |
| C. Dữ liệu dùng để chủ động bị bỏ rơi | `schedule_hint` bị rơi lúc nạp world (`schemas/world.py:319-339`); `cast.goal` không tới director; lịch hẹn (`state.agenda`) chỉ được tạo từ lượt người chơi (`memory.ingest_stage1_extractions`); kế hoạch/lời hứa giữa các NPC chỉ nằm trong memory atoms, không ai đọc để hành động | Card và world có sẵn mục tiêu, lịch, hẹn, nhưng engine không dùng để cho NPC làm gì |

**Đã có, làm nền:**
- Cảnh riêng giữa các NPC (`side_scenes`, via `aside`).
- Thì thầm, gọi điện và nhắn tin giữa các NPC đi đúng người (sửa 2026-12-16).
- Nhịp sống ngoài màn hình mỗi 60 phút giờ truyện.
- Người lén nhìn.
- Memory atoms có `plan` / `promise` / `deception` kèm người chứng kiến (`atoms.open_threads`).

## 2. Nguyên tắc (giữ theo các quyết định trước)

- Thay dần, giữ lõi. Logic/director và suy luận sâu giữ nguyên.
- **Engine dựng dữ liệu có cấu trúc, director chỉ chọn.** Không dùng câu hỏi mở cho director: probes đã thử và bị bỏ (§7).
- Không thêm lời gọi LLM nối tiếp trên đường găng. Payload Logic tăng tối đa khoảng 600 token mỗi lượt.
- Con số không tới Writer. Writer chỉ nhận sự thật đã dịch thành lời, không nhận thái độ (D0).
- `cast.secrets` không vào payload Logic. Quan hệ do tác giả viết (`relationships.edges`) thì được, vì đó là thiết lập world, không phải bí mật.
- NSFW không xử lý riêng.

## 3. Các giai đoạn

### GĐ0. Đo nền (nhỏ, làm trước)

> **Đã làm (2026-12-16).** Script: `rplab/pipeline/sandbox_metrics.py` (chỉ thư viện chuẩn, mở DB read-only; chạy được qua pipe:
> `ssh vietrp-server 'python3 - --db /opt/rplab/data/rplab.db' < rplab/pipeline/sandbox_metrics.py`).
> Kịch bản: `python -m rplab.pipeline.logic_eval --suite sandbox --provider agy_byom --model gemma-4-31b-it --reasoning high`
> (tuần tự, cách 65 s; mỗi kịch bản ghi `phase` là GĐ mà sau đó nó phải đạt).
> **Số nền VPS (2026-12-16, trước GĐ1).** 36 phiên có ≥ 3 lượt người chơi. Chỉ 4 phiên chạy với director: 63 lượt người chơi, 124 tin NPC, 94 bước.
>
> | Chỉ số (4 phiên có director) | Số nền |
> |---|---|
> | Tin NPC nói với NPC / với người chơi / với cả phòng | 11.3% / 66.9% / 21.8% |
> | Bước của director nhắm vào NPC (không có người chơi) | 13.8% |
> | Bước do người không được gọi tự khởi xướng | 24.5% |
> | Bond được áp dụng, hướng tới NPC | 0/3 |
> | Lần NPC nói riêng với nhau (người chơi không nghe) | 7 |
> | Reaction 1-5 | cả DB chỉ có 2 lượt chấm: chưa dùng được |
>
> Đánh giá theo số đo này lại sau GĐ1–GĐ3. Muốn dùng reaction làm thước đo thì cần chấm nhiều hơn khi chơi.

- Script đo, chỉ đọc DB. Từ `history_json` và trace của từng phiên, tính:
  - tỉ lệ bước có người nhận không phải người chơi (NPC ↔ NPC);
  - số sự kiện `bond` hướng tới NPC;
  - số bước NPC tự khởi xướng (không đáp ai vừa nói);
  - số cảnh riêng giữa các NPC;
  - reaction 1-5 trung bình theo loại bước.
- DB local không có trace của director (đã kiểm, 0 bản ghi), nên số nền phải lấy trên VPS (chạy read-only).
- Thêm 5 kịch bản cố định vào `logic_eval`:
  1. bạn thân im lặng bất thường;
  2. hai người đang căng ngồi cùng phòng;
  3. NPC sắp tới giờ hẹn với NPC khác;
  4. người chơi chỉ ngồi quan sát;
  5. người chơi hỏi thẳng một người (kiểm không bị drama chen ngang).

  Chạy bằng agy_byom + gemma-4-31b-it qua tunnel, tuần tự, mỗi call cách nhau ≥ 65 s.

**Xong khi:** có số nền cho các chỉ số trên.

### GĐ1. Director thấy mạng quan hệ (gốc A)

1. `payload_extras` thêm `bonds`: những cặp đáng chú ý.
   - Phạm vi: giữa người đang ở cảnh, cộng người có hook hoặc lịch hẹn liên quan.
   - Lọc: `|level-50| ≥ 20`, hoặc `friction ≥ 40`, hoặc có `tag`.
   - Có hướng, tối đa 12 cặp, dạng `{a, b, level, trust, friction, tag}`.
   - Sửa `_PAYLOAD_LINE` cho khớp.
2. Luật D6: bỏ "thường 'user'". `bond.toward` là người vừa tác động tới actor trong lượt này, người chơi hay NPC đều được.
   - Engine kiểm theo nhân quả, ở `parse` hoặc `cast_script`: toward phải có một bước hoặc sự kiện tới được actor trong lượt. Không có thì bỏ, và ghi vào `dropped` cho X-Ray.
3. Đời sống ngoài màn hình đã gửi `bonds` dạng chữ, giữ nguyên.
4. (Phụ) Bảng nhân vật: xem quan hệ NPC ↔ NPC. Icon dùng SVG theo AGENTS.md.

**Đo:** bond hướng NPC > 0 trong phiên dài; kịch bản 2 có bước NPC ↔ NPC; kịch bản 5 không bị chen ngang.
**Chi phí:** khoảng +300 token input mỗi lượt Logic.

> **Đã làm (2026-12-16).**
> - `director.notable_bonds`: cặp có hướng, người `from` đang ở cảnh; cặp cùng có mặt xếp trước, rồi theo độ nổi; tối đa 12; bond tới người chơi không đưa (đã có `rel_to_user`).
> - D5 thêm một câu nói bonds dùng để làm gì; D6 bỏ "thường 'user'".
> - `parse` kiểm bond theo tiếp xúc (`_bond_contact`): actor nghe/thấy người chơi, hoặc nghe/thấy chuyện có toward, hoặc một trong hai có bước tới người kia. Không có thì vào `dropped`.
> - Bảng nhân vật xem quan hệ NPC ↔ NPC: chưa làm.
>
> **Kết quả kịch bản (gemma-4-31b-it, mỗi kịch bản 1 lần, cùng runner):**
>
> | Kịch bản | Tắt GĐ1 | Bật GĐ1 |
> |---|---|---|
> | 1 bạn thân im lặng | trượt: cả 3 đáp người chơi | trượt: như cũ |
> | 2 cặp căng cùng phòng | trượt: cả 2 đáp người chơi | trượt: như cũ |
> | 3 NPC có hẹn | trượt | trượt |
> | 4 người chơi chỉ quan sát (cặp Ánh–Bình đang cãi) | trượt: Ánh nói với cả phòng, Ngân đáp Ánh | **đạt**: Ánh → Bình, Bình → Ánh |
> | 5 hỏi thẳng Bình | đạt | đạt |
>
> Rút ra:
> - Khi người chơi không kéo ai, director dùng bonds để chọn đúng cặp.
> - Khi người chơi nói hay làm với nhiều người, D3 ("người nhận trực tiếp luôn có bước") thắng: mọi bước quay về người chơi.
> - Đẩy thêm bằng lời trong prompt là hướng đã bị loại (probes, 2026-12-15). Vì vậy kịch bản 1 và 2 chuyển sang thước đo của GĐ3 (hook `concern` và `tension`).
> - Kịch bản 3: director không thấy hẹn riêng của NPC (`open_plans` chỉ gồm việc người chơi biết). Khi hẹn đã vào `agenda`, engine tự đưa người đi (`living_world`), không cần director (GĐ2). Bước "xin phép đi trước" cần hook `schedule` (GĐ3).

### GĐ2. Nối lại dữ liệu chủ động đã có (gốc C)

1. `schemas/world.py`: giữ `schedule_hint` trong `cast_entry` (đúng chỗ đang làm rơi).
   - Thêm vào skill template (`rplab-v4-creator`) và editor.
   - Test: tới giờ thì `living_world` đưa người đi.
2. Lịch hẹn giữa các NPC: chuyển memory atom `plan`/`promise` có giờ và nơi thành mục `agenda` (witnesses = người chứng kiến).
   - Khi đó `living_world._import_agenda_appointments` tự đưa họ tới điểm hẹn.
   - Atom không có giờ hoặc nơi thì chỉ làm nguồn hook (GĐ3).
3. `cast.goal` và agenda riêng của NPC: không đưa thẳng vào payload (goal là "mục tiêu ngầm"), chỉ làm nguồn hook ở GĐ3.

**Đo:** test đơn vị cho lịch sinh hoạt và cho hẹn giữa NPC; kịch bản 3 có người rời đi đúng giờ.

> **Đã làm (2026-12-16).**
> - `schedule_hint` không còn bị rơi khi chuẩn hóa world. Buổi hoặc địa điểm sai thì bị bỏ, kèm cảnh báo.
>   - Skill `rplab-v4-creator` có thêm tài liệu, ví dụ và phần kiểm tra cho trường này.
>   - Editor có 4 ô Sáng/Chiều/Tối/Đêm. Đổi tên hoặc xóa địa điểm thì lịch đi theo.
> - Bộ tách ký ức (atomizer) giờ đọc được hẹn: `plan`/`promise` có thêm `time` ("HH:MM", tính theo giờ của unit), `day_offset`, `place` (id trong `places`) và `with`.
>   - Engine tự tính `due_clock` và kiểm `place_id`. Giờ đã qua hoặc nơi không có thì bỏ.
> - `memory.sync_atom_appointments` chạy trước mỗi lần thế giới đổi giờ (lượt chơi, `/skip`, tua giờ).
>   - Hẹn có giờ và nơi vào `agenda`, `witnesses` là người nghe được. Người đi là các nhân vật trong actor/target/with, không bao giờ là người chơi.
>   - Tin nguồn bị sửa hoặc tạo lại thì hẹn thành `cancelled`; có tin sau khép mạch thì thành `done`.
>   - Hẹn trùng với một kế hoạch người chơi đã tạo (cùng nơi, lệch ≤ 30 phút, có người chung) thì không thêm lần nữa.
>   - Đọc atom lỗi thì không đổi gì.
> - Mạch `plan`/`promise` có giờ mở tới hết giờ hẹn + 60 phút, thay cho hạn cố định 2 giờ.
> - Test: `tests/v3/test_npc_appointments.py`. Bao gồm kịch bản 3 ở mức engine: tới 14:10, Ngân tự xuống căn tin.
> - Chạy thật bộ tách ký ức trên gemma (1 lần, 4 câu): đọc đúng 3/3 giờ (kể cả "8 giờ sáng mai" → ngày +1). Có 2 nơi khớp với `places`. Nơi thứ ba ("hành lang tầng 3") không có trong world thử nên được để null, đúng như mong muốn.
> - Không đụng prompt Logic hay payload của director, nên kịch bản `logic_eval --suite sandbox` không đổi.

### GĐ3. Móc chuyện do engine dựng (hooks)

Module mới `rplab/domains/hooks.py`: tất định, 0 LLM, chạy mỗi lượt trước Logic.

**Nguồn (bản 1, chỉ dùng dữ liệu đã có):**

| Loại | Điều kiện | Ví dụ |
|---|---|---|
| `off_baseline` | mood khác `normal` kéo dài ≥ N lượt, hoặc `silence_turns` cao | Bình im từ sáng |
| `concern` | người thân (`level ≥ 70`) của người đang `off_baseline`, cùng chỗ | Ngân để ý Bình lạ |
| `tension` | cặp có `friction ≥ 60` ở cùng chỗ, hoặc bond vừa tụt | Ánh và Ngân vừa cãi |
| `gossip` | X chứng kiến chuyện về Y (X là witness, Y là actor, X không phải target) và X thân với Z | Hiển kể Bình chuyện vừa thấy |
| `open_thread` | atom `plan` / `promise` / `deception` mà actor biết, liên quan người đang có mặt | Ngân nhắc Bình vụ hẹn tối |
| `goal` | `cast.goal` nhắc tới người hoặc nơi đang có mặt | Ánh giục chốt giải pháp |
| `schedule` | `living_world` sắp đưa ai đi | Hiển xin về sớm |

**Mỗi hook có dạng:** `{id, kind, actor, toward[], via_hint, fact, score, source_ids}`.
- `fact` là một câu sự thật ngắn, không thái độ.

**Kiểm và xếp hạng:**
- Kiểm nhận thức: actor phải là người chứng kiến nguồn của `fact`.
- Điểm theo độ thân × độ căng × độ mới. Có cooldown theo cặp và theo nguồn để không lặp lại.
- Tối đa 3 hook vào payload (`hooks`).

**Director:**
- `Step` thêm trường tùy chọn `hook: string`.
- Luật D7: hook là chuyện engine đã kiểm, dùng khi hợp cảnh, không bắt buộc. Mỗi lượt tối đa một bước dùng hook, đặt sau các bước đáp người chơi (D3 giữ nguyên).
- Engine bỏ hook id không có thật.

**Writer:** `writer_note` thêm `fact` của hook cho actor (vd. "Ngân để ý Bình im lặng khác thường từ sáng"). Không kèm thái độ.

**Đo:** số hook đưa ra / được dùng; reaction 1-5 của bước có hook so với không; kịch bản 1 có người hỏi han; kịch bản 2 có bước NPC ↔ NPC; kịch bản 3 có bước xin đi trước.

### GĐ4. Thế giới chạy khi người chơi không gõ (gốc B)

1. **Nút Tiếp khi không còn hàng đợi:**
   - Engine lấy hook điểm cao nhất ở cảnh người chơi và dựng một bước tất định (actor, toward, via từ hook), không gọi Logic.
   - Writer viết bước đó. Mỗi nhịp đẩy đồng hồ vài phút, để lịch sinh hoạt và đời sống ngoài màn hình chạy được.
   - Thời gian chờ chỉ bằng một lần Writer.
2. **Lượt người chơi chỉ quan sát** (không hỏi ai, không ra lệnh): payload có `scene_idle: true`, director được dùng hook ngay trong lượt đó.
3. **Đời sống ngoài màn hình:**
   - Cho phép đi vào cảnh người chơi khi engine kiểm được lý do: lịch, hẹn, hoặc hook có `toward` đang ở cảnh người chơi. Tối đa 1 người mỗi nhịp.
   - Mỗi nhịp trả thêm `together`: hai người làm chung việc, kèm bond nhỏ và một ký ức chỉ hai người biết. Ký ức đó thành nguồn `gossip` / `open_thread` về sau.

**Đo:** số nhịp NPC tự khởi xướng trên mỗi 5 lượt người chơi, ở cảnh có ≥ 3 NPC; thời gian nhịp Tiếp bằng thời gian Writer.

### GĐ5. Nền tính cách và biến cố đời tư (ROADMAP §7.1-7.2)

- Sáu trục 1-5, chấm một lần lúc tạo hoặc nhập card. Có hai lớp: nền (cố định) và hôm nay (nền cộng ảnh hưởng biến cố).
- Khi có, lệch nền thay cho heuristic `off_baseline` ở GĐ3.
- Biến cố theo ngày trong game, gieo bằng luật, không gọi LLM.
- Chỉ làm khi GĐ3–GĐ4 cho thấy hook có giá trị (reaction của bước có hook cao hơn).

## 4. Thứ tự, chi phí, kỳ vọng

| GĐ | Độ lớn | LLM thêm | NPC ↔ NPC | Sandbox |
|---|---|---|---|---|
| 0 Đo nền | nhỏ | 0 (eval dùng gateway test) | (đo) | (đo) |
| 1 Director thấy mạng quan hệ | nhỏ | +~300 token input / lượt Logic | 50 → 65% | 35 → 40% |
| 2 Nối lại dữ liệu chủ động | nhỏ–vừa | 0 | 65 → 70% | 40 → 50% |
| 3 Hooks | vừa | +~300 token input | 70 → 80% | 50 → 60% |
| 4 Thế giới tự chạy | vừa | 0 trên đường găng (nhịp Tiếp chỉ có Writer) | – | 60 → 70% |
| 5 Nền tính cách | lớn | 1 call mỗi card lúc nhập | 80 → 85% | 70 → 75% |

- Các con số % là ước lượng, không phải số đo. GĐ0 sẽ thay chúng bằng số thật.
- Chi phí mỗi lượt Logic tăng khoảng +$0.0001 sau GĐ1 + GĐ3. Thời gian gần như không đổi: input token rẻ và nhanh; thứ chậm là suy luận.

## 5. Test

- Đơn vị:
  - `hooks.py` (tất định, đủ từng nguồn, kiểm nhận thức, cooldown);
  - kiểm `bond.toward` theo nhân quả;
  - giữ `schedule_hint`;
  - atom có giờ và nơi thành agenda;
  - nhịp Tiếp dựng bước từ hook.
- Hành vi: các kịch bản GĐ0 trong `logic_eval`, chạy lại sau mỗi GĐ.

## 6. Ngoài phạm vi kế hoạch này

- Ai thuộc nhóm chat nào: hiện engine coi người chơi luôn ở trong nhóm.
- Các mức nghe/thấy theo âm lượng và khoảng cách (§8.3).
- Gặp người dọc đường (§8.5).

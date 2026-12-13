# Kế hoạch dọn dẹp và hiện đại hóa RP Lab (V4)

Soạn ngày 13/12/2026 từ phần hỏi đáp với chủ dự án. Kế hoạch này **không viết lại từ đầu**. Nó thay dần phần vỏ (server, giao diện) và dọn phần lõi engine phía sau bộ test.

## 1. Những điều không được đánh mất

Mọi bước bên dưới đều phải giữ được bốn điều này, theo đúng thứ tự ưu tiên:

1. **Hồn nhập vai:** nhân vật đúng giọng, đúng xưng hô, chỉ biết điều mình đã chứng kiến.
2. **Bối cảnh tuyến tính:** chỉ có một dòng thời gian chính. Nhân quả chỉ đi tới: không ai biết chuyện chưa xảy ra, không ai ở hai nơi cùng lúc. Người chơi vẫn cắt cảnh được theo ý thích.
3. **Nhiều nhân vật nhưng không dồn dập.**
4. **Engine kết hợp Decision API**, cân bằng giữa chi phí và độ hứng thú khi dùng với LLM nhỏ. Nội dung NSFW đi qua được.

Khi phải đánh đổi: **chất lượng trước, rồi đến chi phí**. Chấp nhận chờ khoảng 8–15 giây nếu nhập vai hay hơn. Chỉ dùng API trả tiền (OpenRouter…), không chạy model trên máy.

## 2. Hiện trạng (đo ngày 13/12/2026)

- Khoảng 31.700 dòng mã: Python ở `rplab/` và `web/server.py`, cộng các trang HTML có JS viết thẳng bên trong.
- 191 test: 135 test V3 và 56 test WebUI. Có benchmark offline và bộ cảnh mẫu `samples/quality_scenes.json`.
- Có 22 hàm dài trên 150 dòng. Lớn nhất:

| Hàm | Số dòng |
|---|---|
| `legacy_v2.direct` (thực chất là Stage 2 của V3) | 744 |
| `compile_context_4zones` | 530 |
| `execute_command` | 445 |
| `route_v3_turn` | 437 |
| `legacy_v2.update_state` | 392 |
| `extract_chat_movements` | 342 |

- Có 23 chỗ gọi hàm nội bộ (tên bắt đầu bằng `_`) xuyên module, chủ yếu là `continuity._find_names`, `_char_aliases` và `_strip_quotes`. File `group.py` làm lối gọi tắt tới các hàm nội bộ.
- Server là `http.server` tự viết, dài 1.757 dòng, chạy việc nền bằng thread.
- `group.html` dài gần 3.000 dòng, `index.html` dài khoảng 2.200 dòng.
- Skill `rplab-v2-creator`, dùng để AI bên ngoài tạo card và world, từng nằm ở `.agents/skills/rplab-v2-creator/SKILL.md` (commit `60956e5`) nhưng đã bị xóa sau đó.

## 3. Các giai đoạn

Mỗi giai đoạn kết thúc khi đạt đủ ba điều kiện:

- toàn bộ test xanh;
- benchmark offline không có kịch bản nào fail;
- **bộ cảnh mẫu chạy với model thật được chấm mù trên `quality.html` không kém bản trước**.

Điều kiện thứ ba là cách giữ "hồn" cho các giai đoạn có đổi hành vi, tức Giai đoạn 2 và 3. Giai đoạn 1 chỉ đổi cấu trúc, nên chỉ cần test và benchmark.

### Giai đoạn 0 — Lưới an toàn và lấy mốc

1. Chạy bộ cảnh mẫu với các model đang dùng. Lưu bản xuất làm **mốc chất lượng**, kèm chi phí, độ trễ và số lệnh gọi của từng vai (logic, decision, writer, chạy nền). Dữ liệu này đã có trong trace của từng lượt.
2. Thêm "cảnh vàng" cho bốn điều không được đánh mất. Mỗi cảnh là một chuỗi câu người chơi cố định, có kiểm tra tự động không cần model:
   - ai nghe được;
   - ai được đáp;
   - vị trí và đồng hồ;
   - không lộ ký ức của người không chứng kiến.
3. Khôi phục skill `rplab-v2-creator`, cập nhật theo schema hiện tại:
   - quy mô địa điểm (`scale`) và tuyến đường (`routes`);
   - một node gốc chung để mọi nơi trong thế giới đều tính được đường đi.

   Đặt skill trong repo để mọi dịch vụ AI đều dùng được.

### Giai đoạn 1 — Dọn lõi, không đổi hành vi

1. **Tiện ích văn bản công khai:** chuyển `_find_names`, `_char_aliases`, `_strip_quotes` sang `rplab/text/` và bỏ dần các lối gọi tắt qua `group.py`.
2. **Stage 2 có tên thật:** tách `legacy_v2.direct` thành `rplab/pipeline/stage2_director.py` gồm các bước dựng trạng thái, dựng câu hỏi, gọi Decision, đọc kết quả. `legacy_v2.py` chỉ còn giữ phần V2 thật sự cũ.
3. **Vòng đời lượt rõ ràng:** tách `route_v3_turn` thành các hàm theo giai đoạn, dùng chung một đối tượng `TurnContext`:
   - Stage 1;
   - phạm vi người chứng kiến;
   - appraisal và các vòng decision;
   - chọn người nói;
   - dựng ngữ cảnh cho người viết;
   - commit.
4. **Định nghĩa rõ dữ liệu vào/ra của từng vai LLM:** đề xuất của logic, câu hỏi và trả lời của decision, yêu cầu gửi người viết. Dùng dataclass hoặc Pydantic để kiểm tra một chỗ thay vì rải rác khắp nơi.
5. **Tách bộ từ vựng tiếng Việt:**
   - Gom các regex di chuyển và địa điểm vào `rplab/text/vi_lexicon.py`, mỗi mẫu có test.
   - `location_tracker` chỉ còn logic.
   - Hướng lâu dài: để Logic LLM hiểu câu, regex chỉ làm đường dự phòng cho các mẫu câu thật chắc.

### Giai đoạn 2 — Cân bằng chi phí và chất lượng

1. **Trung tính hóa cho decision/logic (NSFW):**
   - Engine gắn nhãn nội dung cho từng sự kiện, ví dụ `thân mật`, `bạo lực`, kèm cường độ 0–3.
   - Decision chỉ nhận nhãn và số đo.
   - Logic nhận bản văn đã thay các đoạn nhạy cảm bằng nhãn trung tính.
   - Chỉ người viết thấy nội dung thật.
   - Giữ đường dự phòng khi model bị từ chối. *Cần quyết định:* hiện nay logic phải trích nguyên văn (`evidence_quote`) để chứng minh nhân vật có di chuyển. Bản văn đã che phải được khớp ngược lại về câu gốc.
2. **Sắp xếp prompt cho prompt cache:** đặt phần ổn định ở đầu prompt của người viết (luật, hồ sơ nhân vật, xưng hô cố định), phần thay đổi theo lượt ở cuối. Đo tỷ lệ cache hit trên OpenRouter.
3. **Chi phí trong X-Ray:** mỗi lượt hiện chi phí và độ trễ từng vai. Thêm bảng tổng theo phiên.
4. **So sánh A/B 1 vòng và 3 vòng decision** trên bộ cảnh mẫu, rồi chọn mặc định. Vì ưu tiên chất lượng, chấp nhận 3 vòng nếu thắng rõ.
5. **Việc chạy nền dùng model rẻ,** ví dụ tách ký ức thành mẩu. Model này cấu hình riêng.
6. **Sửa Logic hỏng âm thầm, giữ suy luận sâu (ưu tiên cao, làm trước mục 1–5):**
   - *Hiện trạng đo được:* phiên chơi 13/12 (12:54–14:16) có **12/26 lượt người chơi (46%) Logic hỏng**. Nguyên nhân: ở mức suy luận `medium`, DeepSeek V4.1 Flash dùng hết 3.200 token cho phần suy luận rồi trả về nội dung rỗng. Trước đây engine coi `{}` là câu trả lời. Từ commit `8f62296` lỗi này đã được ghi rõ vào `logic_error`. A/B trên 6 cảnh vàng: `off` mất 2,2 s, không lần nào hỏng, bỏ sót 1 cảnh "quay lại"; `medium` mất khoảng 10 s và hỏng thường xuyên.
   - *Mong muốn của người dùng:* **không tắt suy luận.** Logic phải suy luận sâu từ điều kiện trong tin nhắn của người chơi, rồi **đặt ra các câu hỏi để sinh tình huống tiếp theo** nối tiếp tin nhắn đó: ai có lý do phản ứng, điều gì sắp xảy ra, điều kiện nào vừa thay đổi. Các câu hỏi này đưa cho Decision trả lời.
   - *Hướng sửa:*
     - Tách giới hạn token cho phần suy luận và phần trả lời: dùng `reasoning.max_tokens` của OpenRouter, ví dụ 4.000–6.000 token cho suy luận, và nâng `max_tokens` tổng để luôn còn chỗ cho JSON.
     - Khi vẫn hết token (`finish_reason=length` với nội dung rỗng): gọi lại một lần với suy luận thấp hơn, thay vì rơi về đoán bằng mẫu câu. Lần gọi lại tính vào trần thời gian của lượt.
     - Rút gọn dữ liệu đầu vào (khoảng 3.700 token) để model không tốn suy luận vào phần thừa.
     - Thêm vào đầu ra của Logic một trường `next_questions`: các câu hỏi chọn/xác suất cho tình huống kế tiếp, dựng từ ngân hàng định lượng. Engine kiểm tra rồi ghép vào lệnh gọi Decision R2. Câu hỏi nào không hợp lệ thì bỏ.
     - Đo lại tỷ lệ hỏng, thời gian và chi phí trên bộ cảnh vàng cùng một phiên chơi thật trước khi chốt mặc định.

### Giai đoạn 3 — Hành vi nhóm và cắt cảnh

1. **Mật độ NPC tự động theo câu của người chơi:**
   - Người được gọi tên thì đáp, ví dụ "Tôi về nha Ngân, Ánh!".
   - Câu gọi cả nhóm ("mọi người", "cả nhà") thì gọi tất cả những ai nghe được.
   - Những người nghe được còn lại gom vào **một khối phản ứng không lời, chữ xám**, ví dụ *"Hiển và Bình liếc qua, mặt khinh khỉnh…"*. Khối này do người viết sinh **trong cùng lệnh gọi** để không tốn thêm request. Hồ sơ appraisal cho biết ai trong số đó có lý do để phản ứng.
2. **Cắt cảnh trên một dòng thời gian chính:**
   - nhảy thời gian, kèm cập nhật ai đi đâu trong khoảng đó;
   - chuyển camera sang nơi khác;
   - cảnh riêng của NPC mà người chơi không chứng kiến, nên người chơi không biết;
   - tua lại hoặc rẽ nhánh. Nhánh chỉ là bản thử; chọn xong thì các nhánh còn lại bị bỏ, kèm ký ức, mẩu ký ức và vị trí của chúng.

   Rà lại các lệnh hiện có trong `commands.py` và cảnh off-screen của đạo diễn, rồi gom vào một bộ lệnh thống nhất.
3. **Kiểm tra nhân quả** trước khi commit mỗi lượt:
   - ký ức và niềm tin chỉ được dùng nếu có dấu thời gian không muộn hơn hiện tại và người đó có chứng kiến;
   - mỗi nhân vật chỉ ở một nơi tại một thời điểm.
4. **Director/God Mode đủ bốn quyền:**
   - sửa trạng thái thế giới (vị trí, giờ, quan hệ, tâm trạng, ký ức);
   - ra lệnh cho NPC (ai nói, nói theo hướng nào, ai im lặng);
   - chèn sự kiện;
   - X-Ray nội tâm và chi phí.

### Giai đoạn 4 — Vỏ mới: FastAPI và giao diện dùng được trên điện thoại

1. **FastAPI chạy song song server cũ,** dùng chung engine và DB:
   - streaming bằng SSE;
   - hàng đợi việc nền thay cho các thread rời rạc.
2. **Nhiều người dùng bằng khóa vault.** Bạn bè vào qua domain `rplab.skai0o0.id.vn`, nối về máy chủ bằng Cloudflare Tunnel. Không có tài khoản hay mật khẩu riêng: **ai nhập khóa vault nào thì vào đúng không gian của người đó.**
   - Mỗi vault có phiên, thế giới, card, cài đặt và **key API riêng** do chính người đó nhập.
   - Server chỉ lưu bản băm chậm (scrypt hoặc Argon2) của khóa vault, không lưu khóa gốc.
   - Key API được mã hóa bằng khóa sinh ra từ khóa vault. Khi chưa có ai mở vault, server cũng không đọc được key.
   - Sau khi mở vault, trình duyệt giữ một cookie phiên có hạn (HttpOnly, Secure). Có nút khóa lại vault.
   - Vì domain công khai trên Internet: giới hạn số lần thử khóa theo IP và theo thời gian, bắt khóa vault đủ dài, và đọc IP thật từ header của Cloudflare. Nên cân nhắc thêm Cloudflare Access làm lớp chặn phía trước.
   - Dữ liệu tách theo vault: thêm `vault_id` vào các bảng SQLite. Dữ liệu hiện có được chuyển vào vault của chủ dự án.
   - Quên khóa vault thì không lấy lại được key API đã lưu, chỉ cần nhập lại key. Dữ liệu phiên vẫn còn nếu chủ dự án cấp lại khóa mới cho vault đó.
3. **Giao diện mới, ưu tiên điện thoại**, viết bằng **React + Vite + TypeScript**:
   - màn chat nhóm;
   - Director và X-Ray dạng ngăn kéo;
   - bản đồ địa điểm;
   - nhập và sửa thế giới.

   Chuyển `group.html` trước. Các trang cũ vẫn chạy cho tới khi trang mới làm được đủ những gì trang cũ làm.

   **Thiết kế giao diện (người dùng chốt 14/12/2026):**
   - Màn chat kiểu **bong bóng như Messenger**: avatar từng nhân vật, người chơi bên phải.
   - Màu **theo hệ thống**: có cả sáng và tối, trung tính, ít trang trí.
   - Thông tin cảnh nằm ở **dải mỏng trên đầu** (ví dụ "14:05 · Căn tin · Vy, Khánh"), chạm vào để xem chi tiết: ai có mặt, ai nghe được.
   - Director / God Mode dùng **lệnh gõ trong ô chat** (`/…`), có gợi ý tự hoàn thành.
   - Nhiều NPC đáp nối tiếp thì **hiện lần lượt, kèm dấu "đang gõ…"** như nhóm chat thật.
   - Phản ứng không lời của người không được gọi: **dòng chữ nghiêng, màu xám, căn giữa màn**, không có khung, giống dòng hệ thống.
   - Trên điện thoại dùng **thanh tab dưới đáy** để chuyển giữa phiên, chat, bản đồ và thế giới.
   - Bản đồ: **dạng cây** (thư mục địa điểm, mỗi nơi ghi ai đang ở đó). Sơ đồ trực quan làm sau.

   **Chuyển động và hiệu ứng (người dùng chốt 14/12/2026):** sinh động **vừa phải, mượt**.
   - Thời lượng 150–250ms, có nảy nhẹ (spring), dùng thư viện **Motion (Framer Motion)**.
   - Tôn trọng cài đặt `prefers-reduced-motion`: khi người dùng bật giảm chuyển động thì chỉ còn mờ dần.
   - **Bong bóng mới:** trượt lên và phóng nhẹ. Dấu "đang gõ…" là 3 chấm nhấp nháy.
   - **Cắt cảnh / nhảy giờ:** màn mờ tối chốc lát kiểu phim, dải cảnh đổi giờ và địa điểm với số chạy.
   - **Ai vào / ai ra:** avatar trên dải cảnh trượt vào hoặc ra.
   - **Chuyển tab / trang:** hiệu ứng trượt (View Transitions).
   - **Rê chuột** (máy tính) hoặc **nhấn giữ** (điện thoại) vào bong bóng: nâng nhẹ bong bóng và hiện thanh thao tác nhỏ (Tạo lại, Sửa, X-Ray lượt này).

   **Quy tắc UX cho nút "Tạo lại":** hiện nay bấm tạo lại phải chờ tin mới sinh xong rồi mới xóa các tin cũ từ lượt đó trở đi, nên trong lúc chờ màn hình vẫn hiện nội dung sắp bị thay. Ở giao diện mới:
   - Bấm là **ẩn ngay** các tin từ lượt được tạo lại trở đi và hiện ô đang sinh ở đúng vị trí đó.
   - Phía máy chủ vẫn chỉ ghi đè lịch sử khi lượt mới **commit thành công**, để dữ liệu không mất khi gọi model lỗi.
   - Nếu lỗi hoặc người dùng bấm hủy: hiện lại các tin cũ, kèm thông báo ngắn.
   - Có thể cho xem lại bản cũ (dạng "phiên bản 1/2") thay vì xóa hẳn. Đây là tùy chọn, làm sau.

### Giai đoạn 5 — Gỡ phần cũ

Khi tất cả trang đã chuyển xong, gỡ server và trang cũ, gỡ phần V2 không còn được dùng, rồi cập nhật `ARCHITECTURE_CURRENT.md`.

## 4. Câu hỏi còn mở

- **Che nội dung cho Logic:** che theo đoạn hay theo câu, và khớp lại `evidence_quote` thế nào. Chủ dự án sẽ định hướng sau. Chốt trước khi làm mục 1 của Giai đoạn 2.

Đã chốt ngày 13/12/2026:

- Truy cập qua `rplab.skai0o0.id.vn` bằng Cloudflare Tunnel, mỗi người một khóa vault.
- Giao diện dùng React + Vite + TypeScript.

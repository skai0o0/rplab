---
name: rplab-v4-creator
description: >-
  Tạo và kiểm tra nội dung cho RP Lab V4 (nhập vai nhóm tiếng Việt): nhân vật (char-v2), thế giới
  (world-v2) và lorebook (rplab-lore-1). Dùng khi người dùng muốn tạo hoặc sửa nhân vật, dựng thế
  giới hay kịch bản nhóm, viết lorebook, chuyển một ý tưởng hoặc truyện thành file nhập được vào
  RP Lab, hoặc kiểm tra một file JSON của RP Lab.
---

# RP Lab V4: tạo nhân vật, thế giới và lorebook

Mục tiêu duy nhất là **nhân vật nhập vai hay**. Định dạng file chỉ là cái khung. Một trường bỏ
trống không làm hỏng gì; một trường điền bừa thì đi thẳng vào prompt và làm nhân vật nói sai.

## Writer thật sự đọc gì

Mỗi lượt, model viết lời thoại (Writer) chỉ nhận:
- Luật thế giới (`rules`), vai người chơi (`user.persona`), một dòng giới thiệu mỗi nhân vật.
- Hồ sơ của **đúng nhân vật đang nói**:
  - `personality`, `values`, `boundaries`;
  - `voice.tone`, `style`, `tics` và 3 câu `samples`;
  - ngoại hình, trang phục đang mặc;
  - module và bí mật đang bật.
- Quan hệ và xưng hô của nhân vật đó với từng người đang có mặt.
- Đoạn hội thoại gần nhất và tin cần đáp.

Mọi chữ bạn viết vào những trường trên đều được Writer **bắt chước theo nghĩa đen**:
- Câu mẫu có "..." thì nhân vật sẽ ngập ngừng ở mọi câu.
- Viết "phát âm Nam Bộ" thì Writer không có âm thanh nào để phát âm cả.

Hãy viết như đang dặn một diễn viên, không phải như đang điền form cho phần mềm.

## Quy trình

1. **Hỏi ngắn những gì còn thiếu:** bối cảnh, số nhân vật, quan hệ với người chơi, giọng vùng miền, mức nội dung (đời thường hay 18+). Chi tiết nhỏ thì tự chọn, không hỏi dồn.
2. **Mở file mẫu** trong `assets/` (`char.template.json`, `world.template.json`, `lorebook.template.json`) để lấy đúng khung.
3. **Viết phần quan trọng nhất trước:** tính cách, giọng nói, quan hệ với người chơi. Xem `references/character.md`.
4. **Dựng sân khấu tối thiểu:** vài địa điểm, phân vai, mở đầu. Xem `references/world.md`. Lorebook chỉ khi thật sự cần, xem `references/lorebook.md`.
5. **Kiểm tra bằng bộ nạp của RP Lab**, chạy từ thư mục gốc của repo:

   ```bash
   python .agents/skills/rplab-v4-creator/scripts/validate.py duong_dan/the_gioi.json
   python .agents/skills/rplab-v4-creator/scripts/validate.py duong_dan/lorebook.json --world duong_dan/the_gioi.json
   ```

   Sửa hết **LỖI**. **Cảnh báo** về giọng nói (dấu ba chấm, nhãn vùng miền, "phát âm"…) cũng phải sửa: đó là những thứ Writer sẽ chép lại.
6. **Bàn giao:** đường dẫn file, tóm tắt nhân vật, chỗ nhập trong V4:
   - Nhân vật và thế giới: tab **Soạn**.
   - Lorebook: tab **Thế giới** → *Lorebook*.

## Giọng nói: phần quyết định chất lượng

- **Vùng miền nằm trong chữ, không nằm trong nhãn.** `voice.dialect` chỉ là một nhãn. Giọng Nam Bộ phải hiện ra bằng từ thật trong `samples` và `tics`: tui, ông/bà, hông, nè, nha, á, vậy đó, dữ thần, trời đất. Mẫu câu không có những từ đó thì nhãn cũng vô ích.
- **Nhãn phải khớp với câu mẫu.** Đã ghi Nam Bộ thì câu mẫu không xưng "tớ/cậu", không dùng "nhé, thế, đấy". Nhân vật cố ý nói kiểu khác (lạnh lùng xưng "tôi", gốc Bắc vào Nam) thì ghi rõ lý do vào `tone`.
- **Không mô tả thứ chữ viết không thể hiện được:** phát âm, ngữ điệu "tròn chữ", "giọng mũi". Hãy viết ra chữ người đó thực sự nói.
- **`tics` là câu cửa miệng trọn vẹn**, như "Hiểu hông?", "Trời đất ơi". Không kết bằng "..." hay "…": Writer sẽ chèn dấu ba chấm khắp nơi. Tối đa 3 câu, và không phải nhân vật nào cũng cần.
- **Dấu ba chấm rất tiết kiệm.** Cả bộ câu mẫu của một nhân vật có tối đa một chỗ ngập ngừng, kể cả nhân vật rụt rè: sự rụt rè thể hiện qua từ ngữ và cử chỉ. Không mở đầu câu bằng "…", vì giao diện hiểu đó là ý nghĩ thầm.
- **3 câu mẫu là 3 tình huống khác nhau:** thường ngày, khi vui hoặc trêu, khi bực hoặc ngại. Mỗi câu chứa ít nhất một từ đặc trưng của giọng đó. Đừng để cả 3 câu cùng một đạo cụ hay cùng một việc, vì nhân vật sẽ cứ nhắc mãi việc đó.

## Ít mà chắc

Không dùng một tính năng chỉ vì định dạng cho phép. Thường là đủ:

| Phần | Bao nhiêu |
|---|---|
| Địa điểm | 5–15 nơi cảnh sẽ thật sự diễn ra. Engine tự tạo nơi mới khi nhân vật đi tới. |
| Module mỗi nhân vật | 0–3, chỉ khi có một điều cụ thể cần bật đúng lúc. `director_critical` thường không cần. |
| World `lore` | 2–6 mục. Thông tin chỉ dùng một lần thì đưa vào `initial_facts` hoặc bỏ. |
| Quan hệ | Chỉ các cặp quan trọng (người chơi ↔ từng nhân vật, các cặp có chuyện). `auto_bootstrap` lo phần còn lại. |
| Bí mật | 0–2 mỗi nhân vật, mỗi cái phải có thể lộ ra trong cuộc chơi. |

Không viết lại luật chung của hệ thống ("không viết hộ người chơi", "không giọng AI"): Writer đã có.

## Quy tắc cứng

- **Hư cấu và trưởng thành:**
  - `meta.fictional: true`, `meta.age` là số nguyên.
  - Không dựng nhân vật dựa trên người thật.
  - Dưới 18 tuổi thì engine chặn mọi nội dung lãng mạn hay tình dục, nên đừng viết module như vậy.
- **`id`:** chỉ gồm `a-z`, `0-9`, `_` và không trùng nhau. Khóa trong `characters` trùng `id` nhân vật. Riêng `id` của mục lorebook được dùng thêm `-`.
- **Ngôi thứ ba, như mô tả sự thật.** Không viết kiểu ra lệnh ("Hãy đóng vai…").
- **Không trộn:** mục tiêu, bí mật, quan hệ với người khác và lời mở đầu thuộc về world, không thuộc về char.
- **Độ dài:**

  | Trường | Giới hạn |
  |---|---|
  | `core.one_liner` | ≤ 140 ký tự |
  | `modules[].content` | ≤ 300 ký tự |
  | `initial_facts[].text` | dưới 25 từ |
  | `rules.writing_style` | ≤ 500 ký tự |
- **Không tự điền `meta.avatar`.** Người dùng chọn ảnh trong tab Soạn.

## Lỗi hay gặp

- **`goal` quá nặng** ("luôn bận rộn không ngừng") khiến NPC phớt lờ người chơi. Chỉ viết một việc nền nhẹ, dễ gác lại.
- **`opening.narration` nhồi đạo cụ, việc vặt** khiến model bám vào đó nhiều lượt. Chỉ cần 2–3 câu: thời gian, nơi chốn, không khí, ai đang có mặt. Giờ trong `clock.start` phải khớp với lời dẫn.
- **Xưng hô ghi cứng trong `voice.tone`.** Xưng hô thuộc về `relationships.edges` và `voice.pronoun_defaults`.
- **Quan hệ (`tag`) viết như kịch bản cảnh nóng.** `tag` hiện ra ở mọi lượt có hai người, nên chỉ viết họ là gì của nhau và thái độ chung. Chi tiết thân mật để vào module bật theo từ khóa.
- **Một phòng gắn cả `public` và `private_possible`:** `public` thắng, nên cặp xưng hô "khi chỉ có hai người" không bao giờ bật.

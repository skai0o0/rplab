---
name: rplab-v4-creator
description: >-
  Tạo và kiểm tra nội dung cho RP Lab V4 (world simulator nhập vai nhóm tiếng Việt): nhân vật
  (char-v2), thế giới (world-v2) và lorebook (rplab-lore-1). Dùng khi người dùng muốn tạo hoặc sửa
  nhân vật, dựng thế giới hay kịch bản nhóm, viết lorebook, chuyển một ý tưởng hoặc truyện thành
  file nhập được vào RP Lab, hoặc kiểm tra một file JSON của RP Lab có hợp lệ không.
---

# RP Lab V4: tạo nhân vật, thế giới và lorebook

RP Lab V4 tách nội dung thành **3 loại file**, mỗi loại nhập ở một chỗ khác nhau:

| Loại | `format` | Chứa gì | Nhập ở đâu trong V4 |
|---|---|---|---|
| Nhân vật | `char-v2` | Diễn viên: tính cách, giọng nói, ngoại hình, module. Dùng lại được ở nhiều thế giới. | Tab **Soạn** → *Nhập card nhân vật* |
| Thế giới | `world-v2` | Sân khấu: luật, đồng hồ, cây địa điểm, phân vai, bí mật, quan hệ, sự kiện nền, mở đầu. Thường nhúng luôn các nhân vật. | Tab **Soạn** → nhập file `.json`, rồi *Chơi ngay* |
| Lorebook | `rplab-lore-1` | Kiến thức bật theo ngữ cảnh, dùng chung cho **mọi phiên trong vault**. | Tab **Thế giới** → *Lorebook* → *Nhập lorebook* |

Không trộn: mục tiêu, bí mật, tên nhân vật khác và lời mở đầu thuộc về **world**, không thuộc về **char**.

## Quy trình

1. **Hỏi ngắn gọn những gì còn thiếu** nếu người dùng chưa nói: bối cảnh, số nhân vật, quan hệ giữa họ với người chơi, giọng vùng miền, mức nội dung (đời thường hay 18+). Thiếu chi tiết nhỏ thì tự chọn hợp lý, không hỏi dồn.
2. **Bắt đầu từ file mẫu** trong `assets/`. Đây là một bộ hoàn chỉnh, đã qua kiểm tra và dùng chung một thế giới (Chung cư Hoa Sữa):
   - `assets/char.template.json`: một nhân vật đứng riêng.
   - `assets/world.template.json`: thế giới nhúng 2 nhân vật, có phòng sát vách, tuyến đường, bí mật, quan hệ và mở đầu.
   - `assets/lorebook.template.json`: lorebook dùng đủ các kiểu bật.
3. **Đọc tài liệu chi tiết** của loại file đang làm. Mỗi file giải thích từng trường và cách engine dùng trường đó:
   - Nhân vật: `references/character.md`
   - Thế giới: `references/world.md`
   - Lorebook: `references/lorebook.md`
4. **Viết file**, giữ nguyên tên khóa tiếng Anh, chỉ viết giá trị bằng tiếng Việt.
5. **Kiểm tra bằng chính bộ nạp của RP Lab**, không kiểm bằng mắt. Chạy từ thư mục gốc của repo:

   ```bash
   python .agents/skills/rplab-v4-creator/scripts/validate.py duong_dan/the_gioi.json duong_dan/nhan_vat.json
   python .agents/skills/rplab-v4-creator/scripts/validate.py duong_dan/lorebook.json --world duong_dan/the_gioi.json
   ```

   Sửa hết **LỖI** (lệnh thoát với mã 1). **Cảnh báo** không chặn việc nhập, nhưng nên sửa trừ khi có lý do.
6. **Bàn giao:** đường dẫn từng file, tóm tắt nhân vật và địa điểm, nơi nhập file trong V4 (xem bảng trên), và cảnh báo nào còn lại cùng lý do giữ lại.

## Quy tắc cứng

- **Mọi nhân vật hư cấu:** `meta.fictional: true`. Không dựng nhân vật dựa trên người thật. Ghi `meta.age` bằng số nguyên. Nhân vật dưới 18 tuổi thì engine tự chặn mọi nội dung lãng mạn hay tình dục khi họ có mặt, nên đừng viết những module như vậy cho họ.
- **`id`:** chỉ gồm `a-z`, `0-9`, `_` và không trùng nhau. Khóa trong `characters` phải trùng `id` của nhân vật. Riêng `id` của mục lorebook được dùng thêm dấu `-`.
- **Viết ở ngôi thứ ba, như mô tả sự thật.** Không viết kiểu ra lệnh ("Hãy đóng vai…"). Không lặp lại luật chung của hệ thống ("không viết hộ người chơi", "không giọng AI"), vì Zone 1 đã có sẵn.
- **Ngắn để rẻ và đúng:**
  - `core.one_liner` ≤ 140 ký tự. Dòng này nằm trong danh sách nhân vật ở mọi lượt.
  - `modules[].content` ≤ 300 ký tự.
  - `initial_facts[].text` dưới 25 từ.
  - `rules.writing_style` ≤ 500 ký tự.
  - Mỗi nhân vật có tối đa 2 module `director_critical`.
- **Ai biết gì:** bí mật luôn có `known_by`. Engine mô phỏng góc nhìn từng người: NPC chỉ biết những gì đã tận mắt thấy, tận tai nghe, hoặc có tên trong `known_by`.
- **Ảnh đại diện:** không tự điền `meta.avatar`. Người dùng chọn và cắt ảnh trong tab Soạn, ảnh được lưu riêng theo vault.

## Engine V4 dùng nội dung thế nào (để viết đúng chỗ)

Mỗi lượt chơi đi qua các bước:
1. **Logic** đọc tin của người chơi: ai làm gì, ở đâu, bao lâu.
2. **Decision** hỏi từng NPC có muốn phản ứng không. NPC đang làm dở việc ở lượt trước thì được làm tiếp.
3. **Writer** viết lời cho người được chọn.

Prompt của Writer chia 4 vùng:
- **Zone 1 (không đổi giữa các lượt, được cache):**
  - Luật cốt lõi, `rules`, `user.persona`.
  - Danh sách nhân vật: `one_liner` và `role_in_world` của từng người.
  - Lore `constant` của world.
  - Mục lorebook `always` không có điều kiện.

  Vì vậy chỉ đặt ở đây những gì thật sự đúng ở mọi lượt, và giữ nó ngắn.
- **Zone 2 và 3:** tóm tắt các cảnh đã chứng kiến và đoạn hội thoại gần nhất, tự sinh ra trong lúc chơi.
- **Zone 4 (đổi mỗi lượt):**
  - Trạng thái thế giới.
  - Lore và lorebook đang bật.
  - Hồ sơ đầy đủ của nhân vật đang nói: tính cách, giọng nói theo kênh `in_person` hoặc `texting`, module đang bật.
  - Xưng hô đang dùng và chỉ dẫn diễn xuất.

**Kênh:** `in_person` là gặp trực tiếp, `dm_text` là nhắn riêng, `group_text` là nhóm chat. Khi người chơi nhắn tin, Writer dùng `voice.modes.texting`, nên phải viết đủ cả hai chế độ giọng.

**Địa điểm là một cây có một gốc duy nhất:**
- `travel_min` cộng vào đồng hồ khi di chuyển.
- `adjacent` kèm `barrier` quyết định ai ở phòng bên nghe lỏm được.
- Nhân vật đi tới nơi chưa có trên bản đồ thì engine tự tạo địa điểm, nên chỉ cần khai báo những nơi quan trọng với câu chuyện.

## Khi nào dùng world `lore`, khi nào dùng lorebook

- **World `lore`** đi kèm file thế giới. Dùng cho sự thật của riêng thế giới đó: nội quy, lịch sử nơi chốn, sự kiện. Có thể gắn vào địa điểm qua `lore_ids`, hoặc để Decision tự bật qua `activation: "director"`.
- **Lorebook** áp dụng cho **mọi phiên trong vault**. Dùng cho:
  - Kiến thức dùng chung giữa nhiều thế giới, như văn phong, thuật ngữ, bộ quy tắc nội dung.
  - Mục cần điều kiện mà world lore không có: chỉ bật khi nhân vật có mặt (`about`), chỉ khi nhắn tin hoặc khi cảnh ở nhịp nhất định (`require`), giữ thêm vài tin (`sticky`), kéo mục khác theo (`links`).

  Mục có `about` trỏ tới `char:`/`loc:` không có trong thế giới đang chơi thì không bao giờ bật, nên một lorebook dùng chung không làm hỏng thế giới khác.

## Tránh các lỗi hay gặp

- **Mục tiêu (`goal`) quá nặng** như "luôn bận rộn không ngừng" khiến NPC phớt lờ người chơi. Chỉ viết một việc nền nhẹ, dễ gác lại.
- **`opening.narration` nhồi đạo cụ và việc vặt** khiến model bám vào đó suốt nhiều lượt. Chỉ cần 2–3 câu nêu thời gian, nơi chốn, không khí và ai đang có mặt. Đồng hồ `clock.start` phải khớp với lời dẫn.
- **Gắn cả `public` và `private_possible` cho một phòng:** `public` thắng, nên xưng hô riêng tư không bao giờ bật.
- **Ghi cứng cặp xưng hô trong `voice.tone`.** Xưng hô thuộc về `relationships.edges` (có hướng, khác nhau theo từng cặp) và `voice.pronoun_defaults`.
- **Lorebook có mục `always` dài:** mục này tốn token ở mọi lượt. Ngân sách lorebook là 1500 token và 8 mục mỗi lượt.

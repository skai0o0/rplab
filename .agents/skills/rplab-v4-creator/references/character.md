# Nhân vật `char-v2`

Mẫu đầy đủ: `assets/char.template.json`. Bộ kiểm tra: `rplab/schemas/cards.py` (`validate_char_v2`).

## Trường bắt buộc

| Trường | Ghi chú |
|---|---|
| `format` | `"char-v2"` |
| `id` | `a-z0-9_`, ví dụ `tran_ngoc_lan` |
| `meta.name` | Tên đầy đủ, có dấu |
| `meta.fictional` | Phải là `true` |
| `core.one_liner` | Một câu, tối đa 140 ký tự. Nằm trong danh sách nhân vật ở Zone 1 mọi lượt, và là thứ Decision dùng để nhận ra nhân vật. |
| `core.personality` | Danh sách, ít nhất 1 dòng |

## Từng phần

### `meta`
- `aliases`: liệt kê đủ tên gọi tắt, biệt danh, chức danh ("Lan", "bà Lan", "chị Lan"). Engine dựa vào đây để biết người chơi đang nhắc tới ai và để khớp từ khóa. Thiếu thì nhân vật dễ bị bỏ qua khi được gọi.
- `age`: số nguyên. Dưới 18 thì engine tự chặn nội dung lãng mạn hay tình dục khi nhân vật có mặt.
- `gender`: `nữ`, `nam` hoặc `khác`.
- `avatar`: **không tự điền.** Người dùng chọn ảnh trong tab Soạn.

### `core`
- `personality`: viết thành **gạch đầu dòng dạng "Hoàn cảnh → phản ứng"**, không viết đoạn văn kể lể. Dòng đầu là lớp vỏ thường ngày; các dòng sau là phản ứng khi gặp từng tác nhân cụ thể (bị khen, bị ép, ghen, áp lực…), cả lời nói lẫn cơ thể.
- `values`: một câu, là nguyên tắc sống.
- `boundaries`: những việc nhân vật không bao giờ làm.
- Có thể thêm `character_sheet` (chuỗi hoặc danh sách) cho chi tiết nền không phải tính cách.

### `voice`
- `dialect`: `Nam Bộ`, `Bắc Bộ`, `Trung Bộ` hoặc `Trung tính`.
- `tone`: nhịp nói và sắc thái. **Không** ghi cặp xưng hô ở đây.
- `pronoun_defaults`: 4 mức dự phòng (`close_peer`, `acquaintance`, `elder_formal`, `angry`), mỗi mức có `{self, call}`. Chỉ được dùng khi world không khai báo quan hệ cho cặp đó.
- `modes.in_person`: cách nói khi gặp trực tiếp.
  - `style`: cử chỉ đi kèm lời nói.
  - `tics`: 1–3 câu cửa miệng.
  - `samples`: **đúng 3 câu thoại mẫu**, đặt trong ngoặc kép, đậm khẩu ngữ. Đây là "mỏ neo" giọng văn quan trọng nhất cho Writer.
- `modes.texting`: cách nhắn tin.
  - `style`: thói quen gõ (viết hoa hay không, teencode, emoji, tách nhiều tin ngắn).
  - `samples`: 3 tin mẫu, xuống dòng bằng `\n`.

### `appearance`
- `summary`: gạch đầu dòng giàu chi tiết thấy và chạm được: dáng, tóc, mắt, dấu hiệu nhận ra, mùi.
- `outfits`: từ điển tên → mô tả. Nên có ít nhất `default` và `casual`. `cast[].start_outfit` của world chọn theo khóa trong từ điển này.

### `modules`
Mỗi module là một mảnh kiến thức hoặc trạng thái chỉ bật khi cần, để hồ sơ ở Zone 4 không phình to.

| Trường | Ghi chú |
|---|---|
| `id` | `a-z0-9_`, không trùng trong nhân vật |
| `type` | `backstory`, `habit`, `skill`, `secret` |
| `activation` | `keyword` (mặc định nên dùng) hoặc `director_critical` |
| `keywords` | Bắt buộc khi `keyword`. Dùng từ hoặc cụm 2–3 từ mà người chơi hay gõ. Khớp nguyên từ, không phân biệt hoa thường. |
| `when` | Mô tả khi nào nên bật. Với `director_critical`, đây là câu Decision dùng để đánh giá. |
| `content` | Tối đa 300 ký tự. Viết dạng "Hoàn cảnh → phản ứng". |

- Tách các trạng thái nhạy cảm (ghen, giận, thân mật, 18+) thành module `keyword` riêng. Các module này còn tự bật khi nhịp cảnh lên `sensual`, `intimate` hoặc `dramatic`.
- `director_critical` **tối đa 2 mục** mỗi nhân vật, chỉ dành cho góc khuất trừu tượng mà từ khóa khó bắt được. Mỗi mục là thêm một câu hỏi cho Decision ở mỗi lượt.

## Không đặt vào char

Những thứ sau thuộc về world:
- Mục tiêu theo kịch bản, đặt ở `cast[].goal`.
- Bí mật có người biết và người không biết, đặt ở `cast[].secrets`.
- Tên và quan hệ với nhân vật cụ thể khác, đặt ở `relationships.edges`.
- Lời mở đầu, đặt ở `opening`.

Nhờ vậy một nhân vật dùng lại được ở thế giới khác.

## Nhập vào V4

Tab **Soạn** → *Nhập card nhân vật*. Nhận `char-v2`, hoặc card SillyTavern (`.json` hay `.png`), sẽ được chuyển sang `char-v2`. Sau khi nhập, hãy đặt nhân vật vào `cast` của thế giới.

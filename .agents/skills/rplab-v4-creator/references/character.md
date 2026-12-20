# Nhân vật `char-v2`

Mẫu đầy đủ: `assets/char.template.json`. Bộ kiểm tra: `rplab/schemas/cards.py` (`validate_char_v2`).

## Trường bắt buộc

| Trường | Ghi chú |
|---|---|
| `format` | `"char-v2"` |
| `id` | `a-z0-9_`, ví dụ `tran_ngoc_lan` |
| `meta.name` | Tên đầy đủ, có dấu |
| `meta.fictional` | Phải là `true` |
| `core.one_liner` | Một câu, tối đa 140 ký tự. Hiện trong danh sách nhân vật ở mọi lượt. |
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
Đây là phần Writer bắt chước sát nhất. Mọi chữ ở đây sẽ xuất hiện lại trong lời nhân vật.

- `dialect`: `Nam Bộ`, `Bắc Bộ`, `Trung Bộ` hoặc `Trung tính`. Đây **chỉ là nhãn**: Writer thấy nó trong ngoặc, cạnh `tone`. Giọng vùng miền thật phải nằm trong `samples` và `tics` bằng từ ngữ cụ thể. Nhãn và câu mẫu phải khớp nhau.

  | Giọng | Từ nên thấy trong câu mẫu | Không dùng |
  |---|---|---|
  | Nam Bộ | tui, ông/bà, mấy bà, hông, nè, nha, á, vậy/dị, dữ, ghê, trời đất, chi | tớ/cậu, nhé, thế, đấy, ạ (trừ khi lễ phép) |
  | Bắc Bộ | tớ/cậu, mình, nhé, thế, đấy, cơ, à, chứ lị | hông, nè, nha, dữ vậy |
  | Trung Bộ | tau/mi, chi, rứa, răng, mô, tê, hỉ | trộn với từ Nam hay Bắc |
  | Trung tính | tôi/bạn, mình, nhé | từ địa phương đậm |

- `tone`: nhịp nói và sắc thái (nhanh hay chậm, cụt hay dài dòng, khi bực thì sao). **Không** ghi cặp xưng hô. **Không** mô tả phát âm hay ngữ điệu ("phát âm tròn chữ", "giọng mũi"): chữ viết không thể hiện được, Writer sẽ bỏ qua hoặc làm quá.
- `pronoun_defaults`: 2 mức dự phòng theo người nghe: `close_peer` (người ngang hàng), `elder_formal` (người lớn hơn từ 3 tuổi), mỗi mức `{self, call}`. Chỉ dùng khi world không khai báo quan hệ cho cặp đó.
- `modes.in_person`: cách nói khi gặp trực tiếp.
  - `style`: cử chỉ đi kèm lời nói (hất cằm, gõ bút, kéo tai nghe). Chỉ cử chỉ, không viết về giọng.
  - `tics`: 0–3 câu cửa miệng **trọn vẹn**, như `"Hiểu hông?"`, `"Trời đất ơi"`. Không kết bằng `...` hay `…`, không mở đầu bằng `…`.
  - `samples`: **đúng 3 câu thoại mẫu**, trong ngoặc kép, ở 3 tình huống khác nhau (thường ngày, vui hoặc trêu, bực hoặc ngại). Mỗi câu có ít nhất một từ đặc trưng của giọng. Cả bộ có tối đa một chỗ `…`. Đừng để cả 3 câu xoay quanh cùng một đạo cụ hay một việc.
- `modes.texting`: cách nhắn tin.
  - `style`: thói quen gõ (viết hoa hay không, teencode, emoji, tách nhiều tin ngắn).
  - `samples`: 3 tin mẫu, xuống dòng bằng `\n`.

### `appearance`
- `summary`: gạch đầu dòng giàu chi tiết thấy và chạm được: dáng, tóc, mắt, dấu hiệu nhận ra, mùi.
- `outfits`: từ điển tên → mô tả. Nên có ít nhất `default` và `casual`. `cast[].start_outfit` của world chọn theo khóa trong từ điển này.

### `modules`
Mỗi module là một mảnh kiến thức hoặc trạng thái chỉ bật khi cần. **Không bắt buộc:** 0–3 module mỗi nhân vật là bình thường. Chỉ viết module khi có một điều cụ thể (một thói quen, một kỹ năng, một phản ứng riêng) cần hiện ra đúng lúc.

| Trường | Ghi chú |
|---|---|
| `id` | `a-z0-9_`, không trùng trong nhân vật |
| `type` | `backstory`, `habit`, `skill`, `secret` |
| `activation` | `keyword` (mặc định nên dùng) hoặc `director_critical` |
| `keywords` | Bắt buộc khi `keyword`. Dùng từ hoặc cụm 2–3 từ mà người chơi hay gõ. Khớp nguyên từ, không phân biệt hoa thường. |
| `when` | Mô tả khi nào nên bật. Với `director_critical`, đây là câu Decision dùng để đánh giá. |
| `content` | Tối đa 300 ký tự. Viết dạng "Hoàn cảnh → phản ứng". |

- Tách các trạng thái nhạy cảm (ghen, giận, thân mật, 18+) thành module `keyword` riêng. Các module này còn tự bật khi nhịp cảnh lên `sensual`, `intimate` hoặc `dramatic`.
- `director_critical` thường **không cần**. Chỉ dùng cho tối đa 1–2 góc khuất trừu tượng mà từ khóa không bắt được.

## Không đặt vào char

Những thứ sau thuộc về world:
- Mục tiêu theo kịch bản, đặt ở `cast[].goal`.
- Lịch sinh hoạt (sáng ở đâu, tối ở đâu), đặt ở `cast[].schedule_hint`.
- Bí mật có người biết và người không biết, đặt ở `cast[].secrets`.
- Tên và quan hệ với nhân vật cụ thể khác, đặt ở `relationships.edges`.
- Lời mở đầu, đặt ở `opening`.

Nhờ vậy một nhân vật dùng lại được ở thế giới khác.

## Nhập vào V4

Tab **Soạn** → *Nhập card nhân vật*. Nhận `char-v2`, hoặc card SillyTavern (`.json` hay `.png`), sẽ được chuyển sang `char-v2`. Sau khi nhập, hãy đặt nhân vật vào `cast` của thế giới.

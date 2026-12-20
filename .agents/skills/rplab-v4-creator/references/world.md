# Thế giới `world-v2`

Mẫu đầy đủ: `assets/world.template.json`. Bộ nạp: `rplab/schemas/world.py` (`load_world`, `bootstrap_session`).

## Khung

```
format, id, meta, rules, user, clock, locations, lore, characters, cast,
relationships, initial_facts, opening
```

## `meta`, `rules`, `user`
- `meta.name`: tên thế giới. `meta.genre`: thể loại.
- `rules.writing_style`: tối đa 500 ký tự. Mô tả thẳng gu văn: câu dài hay ngắn, mức khẩu ngữ, cách đặt thoại.
- `rules.world_rules`: 3–6 luật ngắn, lượt nào cũng có. Nên giữ luật "mọi nhân vật hư cấu và đã trưởng thành" nếu thế giới đúng như vậy.
- `user`: `id` luôn là `"user"`, kèm `name`, `aliases` và `persona` (vai của người chơi trong thế giới này).

## `clock`
Ví dụ: `{"mode": "calendar", "start": {"year", "month", "day", "hour", "minute"}}`. Đồng hồ tự chạy theo hành động và di chuyển. Phải khớp với thời điểm mô tả trong `opening.narration`.

## `locations`: mạng lưới địa điểm
Lưu dạng từ điển phẳng, mỗi khóa là `id` của một địa điểm.

| Trường | Ghi chú |
|---|---|
| `name`, `desc` | Tên và mô tả ngắn (tối đa 400 ký tự) |
| `parent` | `id` của địa điểm cha. **Cả cây có đúng 1 gốc** với `parent: null`, ví dụ cả khu phố hay cả trường. Hai gốc tách rời thì engine không tính được đường đi giữa chúng. |
| `tags` | `public` (nơi đông người), `private_possible` (phòng riêng), `indoor`, `outdoor`. **Không** gắn `public` cùng `private_possible`. |
| `travel_min` | Số phút đi từ nơi này lên nơi cha, thường 1–15 |
| `lore_ids` | `id` các mục world `lore` bật khi đứng ở đây. Địa điểm con kế thừa của địa điểm cha. |
| `adjacent` | Nơi thông cửa hoặc sát vách: `[{"to", "travel_min", "barrier"}]` |
| `routes` | Nơi xa nhưng đi tới được: `[{"to", "travel_min"}]`, tối đa 180 phút |
| `aliases` | Tên người chơi hay gọi nơi này: `["quán cô Năm", "quán cũ"]` |
| `owners` | Phòng hoặc nhà của ai: `id` nhân vật, `"user"` là người chơi. Bỏ trống thì engine đọc từ tên ("Phòng của Ánh") |
| `level` | Tầng, số nguyên: 0 là tầng trệt, 1 là lầu 1. Bỏ trống thì engine đọc từ tên và mô tả ("Hành lang lầu 1") |

Bản đồ là một mạng lưới. `parent` chỉ nói nơi này **thuộc về** đâu; `adjacent` và `routes` mới là lối đi, và một nơi nối được với nhiều nơi. Engine đi theo đường ngắn nhất trong cả ba loại. Hai phòng thông cửa hay hai quán gần nhau thì khai báo lối nối, đừng để engine đi vòng qua nơi cha.

`aliases`, `owners` và `level` giúp engine hiểu "ghé quán cô Năm", "sang phòng Ánh", "về phòng mình", "xuống lầu".

Các giá trị `barrier`, quyết định phòng bên nghe được gì:

| `barrier` | Ý nghĩa | Âm thanh lọt qua |
|---|---|---|
| `open_air` | Không gian mở | Rõ |
| `shared_room` | Cùng một phòng | Rõ |
| `door_ajar` | Cửa khép hờ | Lõm bõm |
| `closed_curtain_glass` | Kính kéo rèm, vách ngăn mỏng | Lõm bõm |
| `soundproof_locked` | Đóng kín, cách âm | Không |

Chỉ khai báo **5–15 nơi** cảnh sẽ thật sự diễn ra. Khi nhân vật đi tới nơi chưa có trên bản đồ, engine tự tạo địa điểm mới và đặt vào cây. Bản đồ dài không làm nhân vật nhập vai hay hơn; Writer chỉ thấy tên nơi đang đứng.

## `lore`: kiến thức đi kèm thế giới

Thường 2–6 mục là đủ. Mỗi mục là điều nhân vật cần biết để nói đúng, không phải bài giới thiệu địa danh.

| Trường | Ghi chú |
|---|---|
| `id`, `title`, `content` | `content` là sự thật khách quan, ngắn |
| `activation` | Một trong ba kiểu:<br>`constant`: lượt nào cũng có. Chỉ 1–3 mục thật sự nền tảng.<br>`keyword`: bật khi có từ khóa trong vài tin gần nhất, hoặc khi đứng ở địa điểm có `lore_ids` trỏ tới.<br>`director`: Decision tự quyết định bật dựa vào `when`. |
| `keys` | Bắt buộc khi `keyword`, khớp nguyên từ |
| `when` | Câu điều kiện cho kiểu `director` |
| `known_by` | Tùy chọn. Chỉ những ai có tên mới thấy mục này. Bỏ trống nghĩa là ai cũng biết. |

Lore cần điều kiện tinh hơn (chỉ khi nhân vật có mặt, chỉ khi nhắn tin, giữ thêm vài tin) thì viết thành **lorebook**, xem `lorebook.md`.

## `characters` và `cast`
- `characters`: từ điển `id` → nhân vật `char-v2` đầy đủ, xem `character.md`. Nhúng vào để file thế giới tự chơi được.
- `cast[]`: vai của từng nhân vật trong thế giới này.

| Trường | Ghi chú |
|---|---|
| `char_id` | Phải có trong `characters` |
| `role_in_world` | Một câu, hiện cạnh `one_liner` trong danh sách nhân vật ở mọi lượt |
| `start_location` | `id` có thật trong `locations` |
| `start_outfit` | Khóa trong `appearance.outfits` của nhân vật |
| `goal` | **Một việc nền nhẹ**, dễ gác lại khi người chơi tương tác ("đang vẽ nốt bản vẽ"). Mục tiêu nặng khiến NPC phớt lờ người chơi. |
| `schedule_hint` | Tùy chọn. Lịch sinh hoạt: `{buổi: id địa điểm}`, buổi là `morning` (7h), `afternoon` (13h), `evening` (18h), `night` (22h). Tới giờ đó engine tự đưa nhân vật tới nơi ấy, kể cả khi đang đứng cạnh người chơi (họ chào rồi đi). Chỉ ghi những nơi nhân vật thật sự hay tới; buổi nào bỏ trống thì nhân vật ở yên. |
| `secrets[]` | `{id, text, known_by, reveal_when, keywords}`. `known_by` thường là `[char_id]`. Engine giấu bí mật khỏi những người không có tên trong danh sách cho tới khi bí mật lộ trong cốt truyện. |

## `relationships`
- `auto_bootstrap: true`: engine tự điền quan hệ cho những cặp không khai báo. Vì vậy chỉ cần viết người chơi ↔ từng nhân vật và các cặp có chuyện với nhau.
- `edges[A][B]`: cách A nhìn và xưng hô với B. Quan hệ **có hướng**: `edges[A][B]` độc lập với `edges[B][A]`. Người chơi dùng khóa `"user"`.
  - `tag`: họ là gì của nhau và thái độ chung, một câu ngắn. Hiện ra ở mọi lượt hai người có mặt, nên đừng nhồi chi tiết cảnh nóng hay kịch bản vào đây. `level`: mức thân thiết, 0–100.
  - `default`: `{self, call, ref_3rd}`, trong đó `ref_3rd` là cách A gọi B khi B vắng mặt. Luôn điền trường này.
  - `default` là cặp dùng ở mọi nơi, mọi tâm trạng: ngoài đời hai người chỉ có một cách xưng hô với nhau. `overrides.private` (`{self, call}`, tùy chọn) chỉ dành cho hai người giấu chuyện thân thiết: engine dùng nó khi không ai khác nghe thấy (nhắn riêng, hoặc ở riêng tại nơi không gắn `public`). Không còn mức nào khác.

## `initial_facts`
Sự việc đã có trước lượt 1: lịch hẹn, hạn chót, tin đồn.

| Trường | Ghi chú |
|---|---|
| `id`, `time` | `time` ghi kiểu "trước mở đầu" |
| `text` | Dưới 25 từ, một sự thật duy nhất |
| `entities` | Những ai liên quan |
| `known_by` | `["all"]`, hoặc danh sách `id` (có thể gồm `"user"`) |
| `keywords`, `status` | `status` để `active` |

## `opening`
- `user_start_location`: `id` có thật trong `locations`.
- `tension`: 0–4, mặc định 1.
- `channel_type`: `in_person`, `dm_text` hoặc `group_text`.
- `narration`: tùy chọn, 2–3 câu nêu thời gian, nơi chốn, không khí và **những ai đang có mặt** ở chỗ người chơi. Đừng nhồi đạo cụ hay việc vặt. Để `""` nếu người chơi muốn tự mở cảnh.

## Nhập vào V4
Tab **Soạn** → nhập file `.json` (nhận `world-v2`). Sửa thêm tại chỗ nếu cần, chọn ảnh đại diện cho nhân vật, rồi bấm **Chơi ngay**. Phiên đã tạo giữ bản sao thế giới lúc tạo, nên sửa thế giới xong phải tạo phiên mới mới dùng được bản sửa.

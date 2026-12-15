# Lorebook `rplab-lore-1`

Mẫu: `assets/lorebook.template.json`. Đặc tả đầy đủ trong repo: `docs/LORE_SCHEMA.md`. Bộ đọc: `rplab/epistemic/lorebook.py` (`parse_book`, `activate`).

V4 **không** nhận World Info của SillyTavern. Muốn dùng lại nội dung từ đó thì viết lại theo định dạng này.

## Khung

```json
{
  "format": "rplab-lore-1",
  "name": "Tên lorebook (nhập lại cùng tên sẽ thay bản cũ)",
  "description": "Tùy chọn",
  "entries": [ { ...mục... } ]
}
```

## Một mục

| Trường | Bắt buộc | Mặc định | Ghi chú |
|---|---|---|---|
| `id` | không | tạo từ `title` | `a-z0-9_-`, không trùng |
| `title` | có | | Hiện trong prompt và trong Debug |
| `content` | có | | Viết ngắn, là sự thật. Dùng được `{{user}}` và `{{char}}`. Nên dưới khoảng 600 ký tự. |
| `kind` | không | `fact` | `fact`, `place`, `character`, `rule`, `style`, `situational` |
| `activate.on` | không | `mention` | `always`, `mention` hoặc `scene` |
| `activate.keys` | khi `mention` | | Khớp nguyên từ, không phân biệt hoa thường. Regex viết dạng `/mẫu/i`. |
| `activate.require.channel` | không | | `in_person` hoặc `texting` |
| `activate.require.vibe` | không | | Danh sách trong: `relaxed`, `lively`, `awkward`, `sensual`, `dramatic`, `conflict`, `intimate`, `shock` |
| `about` | không | | `char:<id>` (mọi nhân vật liệt kê phải có mặt), `loc:<id>` (cảnh ở một trong các nơi này, tính cả nơi cha) |
| `known_by` | không | `["all"]` | Chỉ gửi cho Writer khi nhân vật đang nói có tên ở đây |
| `priority` | không | 50 | 0–100, giữ mục quan trọng khi vượt ngân sách |
| `sticky` | không | 0 | 0–10, giữ mục thêm N tin sau lần nhắc cuối |
| `links` | không | | `id` các mục đi kèm, chỉ đi 1 bước |
| `enabled` | không | `true` | |

## Chọn kiểu bật

- `always`: lượt nào cũng có. Nếu không có `about`/`require` và ai cũng biết, mục nằm ở phần đầu prompt và được cache. Chỉ dùng cho văn phong, thuật ngữ và quy tắc thật sự chung. Giữ tổng các mục `always` dưới nửa ngân sách (khoảng 750 token).
- `mention`: kiểu mặc định cho sự thật về người, nơi chốn, đồ vật. Chọn `keys` là từ người chơi hay gõ, gồm cả biệt danh. Thêm `sticky: 2` cho chủ đề có thể kéo dài vài tin.
- `scene`: cho thứ phụ thuộc hoàn cảnh chứ không phụ thuộc lời nói. Ví dụ: cách một nhân vật nhắn tin (`about: char:x`, `require.channel: texting`), hay quy tắc chỉ đúng khi cảnh lên `intimate`.

## Chống tốn token

- **Không đệ quy:** engine chỉ quét 2 tin gần nhất (cộng thêm `sticky`), không quét nội dung lore. Muốn hai mục đi cùng nhau thì dùng `links`.
- **Ngân sách mỗi lượt:** 1500 token và 8 mục. Thứ tự giữ lại khi vượt ngân sách: `always`, rồi mục được nhắc ở tin gần nhất, rồi `sticky`, rồi `scene`, rồi mục được kéo qua `links`. Cùng một nhóm thì `priority` cao được giữ trước.
- Chia nhỏ: một mục một ý. Một mục dài 2000 ký tự sẽ chiếm gần nửa ngân sách mỗi khi bật.

## Lorebook dùng chung giữa nhiều thế giới

Lorebook áp dụng cho mọi phiên trong vault. Mục gắn `char:`/`loc:` không có trong thế giới đang chơi thì không bao giờ bật. Vì vậy có thể gộp lore của nhiều thế giới vào một lorebook mà không lo bị lẫn. Kiểm tra id với từng thế giới bằng:

```bash
python .agents/skills/rplab-v4-creator/scripts/validate.py lorebook.json --world the_gioi.json
```

## Nhập vào V4

Tab **Thế giới** → *Lorebook* → *Nhập lorebook* (chọn được nhiều file). Mỗi lỗi được báo kèm đường dẫn tới đúng trường. Bật Debug để xem mục nào đã bật ở từng lượt và vì sao.

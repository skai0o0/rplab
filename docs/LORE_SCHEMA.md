# Lorebook V4: định dạng `rplab-lore-1`

Lorebook của RP Lab V4. Nhập ở tab **Thế giới → Lorebook**. Mỗi vault có danh sách lorebook riêng, dùng cho mọi phiên trong vault đó. Nhập lại một file **cùng `name`** sẽ thay bản cũ và giữ trạng thái bật/tắt.

V4 không nhận World Info của SillyTavern.

## Ví dụ

```json
{
  "format": "rplab-lore-1",
  "name": "Ký túc xá Lonton",
  "description": "Tùy chọn",
  "entries": [
    {
      "id": "noi_quy",
      "title": "Nội quy ký túc xá",
      "kind": "rule",
      "content": "Sau 22h cổng khóa; ai về muộn phải ký sổ với bảo vệ.",
      "activate": { "on": "always" }
    },
    {
      "id": "phong_302",
      "title": "Phòng 302 của Ngân",
      "kind": "place",
      "content": "Phòng góc tầng 3, cửa kính nhìn ra sân bóng.",
      "about": ["char:ngan"],
      "activate": { "on": "mention", "keys": ["phòng 302", "302"] },
      "sticky": 2,
      "links": ["thoi_quen_ngan"]
    },
    {
      "id": "thoi_quen_ngan",
      "title": "Thói quen của Ngân khi ở phòng",
      "kind": "character",
      "content": "Về phòng là Ngân bật nhạc nhỏ và kéo hờ rèm.",
      "about": ["char:ngan"],
      "activate": { "on": "mention", "keys": ["Ngân về phòng"] }
    },
    {
      "id": "nhan_tin_ngan",
      "title": "Cách Ngân nhắn tin",
      "kind": "style",
      "content": "Nhắn ngắn, nhiều tin liên tiếp, hay dùng \"hmm\" và \"ờ\".",
      "about": ["char:ngan"],
      "activate": { "on": "scene", "require": { "channel": "texting" } }
    },
    {
      "id": "la_thu",
      "title": "Lá thư trong giáo trình",
      "kind": "fact",
      "content": "Ngân kẹp một lá thư viết tay chưa gửi trong cuốn giáo trình.",
      "activate": { "on": "mention", "keys": ["lá thư", "giáo trình"] },
      "known_by": ["ngan"]
    }
  ]
}
```

## Các trường của một mục

| Trường | Bắt buộc | Mặc định | Ý nghĩa |
|---|---|---|---|
| `id` | không | tạo từ `title` | a-z, 0-9, `_`, `-`. Không được trùng trong cùng file. |
| `title` | có | | Tên ngắn, hiện trong prompt và trong Debug. |
| `content` | có | | Nội dung gửi cho Writer. Dùng được `{{user}}` và `{{char}}`. Nên dưới 4000 ký tự. |
| `kind` | không | `fact` | `fact`, `place`, `character`, `rule`, `style`, `situational`. Hiện chỉ để phân loại. |
| `activate.on` | không | `mention` | Khi nào bật (xem bên dưới). |
| `activate.keys` | khi `mention` | | Từ khóa. Khớp nguyên từ, không phân biệt hoa thường: "Hân" không khớp vào "nhân vật". Regex viết dạng `/mẫu/i`. |
| `activate.require.channel` | không | | `in_person` (gặp trực tiếp) hoặc `texting` (nhắn tin). |
| `activate.require.vibe` | không | | Danh sách nhịp cảnh: `relaxed`, `lively`, `awkward`, `sensual`, `dramatic`, `conflict`, `intimate`, `shock`. |
| `about` | không | | `char:<id>` hoặc `loc:<id>`. Mục chỉ bật khi **mọi** nhân vật liệt kê đang có mặt trong cảnh, và cảnh đang ở **một trong** các địa điểm liệt kê (tính cả địa điểm cha). |
| `known_by` | không | `["all"]` | Ai biết điều này. Chỉ gửi cho Writer khi nhân vật đang nói nằm trong danh sách. |
| `priority` | không | 50 | 0–100. Khi vượt ngân sách, mục ưu tiên cao được giữ. |
| `sticky` | không | 0 | 0–10. Giữ mục thêm N tin sau lần cuối được nhắc. |
| `links` | không | | `id` các mục bật theo mục này (chỉ 1 bước, xem bên dưới). |
| `enabled` | không | `true` | `false` để tắt riêng mục này. |

## Khi nào một mục bật

- `always`: lượt nào cũng bật. Nếu không có `about`, `require` và `known_by` là `["all"]`, mục được đặt ở **Zone 1** của prompt, là phần không đổi giữa các lượt, nên nhà cung cấp cache được.
- `mention`: bật khi có từ khóa trong **2 tin gần nhất**, hoặc trong `2 + sticky` tin nếu có `sticky`.
- `scene`: bật mỗi khi thỏa `about` và `require`, không cần từ khóa.

Mọi kiểu bật đều phải qua `about`, `require` và `known_by` trước.

## Tiết kiệm token

- **Không đệ quy.** Engine chỉ quét lời thoại, không bao giờ quét nội dung lore. Một mục nhắc tới từ khóa của mục khác không tự kéo mục đó vào.
- Muốn hai mục luôn đi cùng nhau thì khai báo `links`. Mục được kéo vẫn phải thỏa điều kiện của chính nó, và không kéo tiếp các `links` của nó.
- **Ngân sách mỗi lượt:** tối đa 1500 token và 8 mục. Thứ tự giữ lại khi vượt ngân sách:
  1. Mục `always`.
  2. Mục được nhắc ở tin gần nhất.
  3. Mục được giữ nhờ `sticky`.
  4. Mục `scene`.
  5. Mục được kéo qua `links`.

  Cùng một nhóm thì `priority` cao được giữ trước. Có thể đổi giới hạn bằng các tùy chọn `lore4_budget`, `lore4_max_entries` và `lore4_scan_depth`.
- Các mục được chọn được ghép vào prompt theo thứ tự trong file, không theo điểm. Prompt nhờ vậy ít thay đổi giữa các lượt.

Mục nào bật, mục nào bị bỏ qua và vì sao: bật Debug (tab Thế giới), xem phần **Lorebook** dưới mỗi tin nhân vật.

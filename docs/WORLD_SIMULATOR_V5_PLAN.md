# Kế hoạch World Simulator V5 (Luật thế giới, Tự trị, Thích nghi NPC)

Tài liệu theo dõi tiến độ 5 giai đoạn nâng cấp RP Lab theo hướng: **thế giới vận hành theo luật riêng, thêm/bớt NPC tự adapt, và trật tự thế giới không xoay quanh người chơi**.

---

## Tổng quan 5 giai đoạn

| Giai đoạn | Tên | Trạng thái | Ghi chú |
|---|---|---|---|
| **GĐ1** | Luật thế giới vào Logic/Director/Offscreen & Bộ luật cứng (`world/laws.py`) | `done` | Đã hoàn thành: `world/laws.py`, `world_order` cho Logic/Director/Offscreen, `world_first_mode`, mặc định `living_world=True`, Studio & ModelSettings UI, unit + pipeline tests |
| **GĐ2** | Động cơ mầm sự kiện (`hooks.py`) & việc nợ NPC↔NPC | `done` | Đã hoàn thành: `domains/hooks.py` (8 nguồn mầm sự kiện, lọc nhận thức, cooldown), `commitments.py` hỗ trợ NPC↔NPC, nối vào `director.py` (luật `D9`), `stage1_logic.py`, `v3_pipeline.py` |
| **GĐ3** | Vòng lặp thế giới tự chạy (Autonomous World Loop) | `done` | Đã hoàn thành: nút Tiếp (`source="continue"`) tự đẩy đồng hồ, tick `living_world`, lấy hook tự diễn không cần Logic LLM; `offscreen.py` hỗ trợ `entry_candidates`, `goal` và `together` tạo ký ức + đổi bond; `side_scenes` giữ độc lập khi người chơi rời phòng |
| **GĐ4** | Thêm/bớt NPC động & Tự thích nghi sâu (`npc_adapt.py`) | `done` | Đã hoàn thành: `npc_adapt.py` thích nghi vai vế/vị trí/lịch/quan hệ/ghi chú nhập vai theo luật; hỗ trợ `depart` & `purge` đồng bộ trên toàn engine; `db.mutate_session_cast`, API `/v4/session/npc/*`, và UI trong `CastDashboard.tsx` |
| **GĐ5** | Nền tính cách 6 trục, biến cố đời tư & bộ đo chuẩn | `done` | Đã hoàn thành: `world/baseline.py` (6 trục, suy luận từ card, biến cố theo ngày + phai dần, lệch nền không truyền số thô vào Writer), nối vào `living_world.py`, `hooks.py`, `pov.py`; mở rộng `sandbox_metrics.py` và `logic_eval.py --suite world_sim` |

---

## Tóm tắt kiến trúc V5 đã hoàn thành

1. **Luật thế giới & Cưỡng chế (`rplab/world/laws.py`):**
   - `world_rules` và `world_laws` (`roles`, `location_access`, `curfew`, `channel_ban`) đi vào `world_order` của Stage 1 Logic, Director (`D8`), và Offscreen Life.
   - Mức `block` chặn cứng nước đi phạm luật; mức `violation` ghi nhận vào `state["law_violations"]` để enforcer xử lý; `causality.py` kiểm tra tính nhất quán vị trí.
   - Tùy chọn `world_first_mode` trong `settings.py` tắt bẻ hướng theo đánh giá 1–5 sao ở cả Logic và Writer; tạo phiên mới mặc định bật `living_world_enabled = True`.
2. **Mầm sự kiện từ dưới lên (`rplab/domains/hooks.py` & `rplab/world/commitments.py`):**
   - Sinh hook tất định ($0) từ vi phạm luật, nghĩa vụ giữ trật tự, lệch nền/quan tâm, căng thẳng, tin đồn ngoài màn hình, mạch truyện mở, `cast.goal`, và lịch sắp tới.
   - Việc nợ (`commitments`) hỗ trợ đầy đủ giữa NPC ↔ NPC kèm ranh giới nhận thức (`witnesses`).
3. **Thế giới tự vận hành (`v3_pipeline.py` & `offscreen.py`):**
   - Nhịp Tiếp tự đẩy 3 phút giờ truyện, chạy `living_world.tick` và diễn hook cao điểm nhất chỉ bằng 1 lượt Writer.
   - Offscreen Life cho phép tối đa 1 nhân vật có lý do hợp lệ tự bước vào cảnh người chơi và cho các cặp vắng mặt tương tác (`together`) tạo ký ức + đổi bond.
4. **Thêm/bớt NPC nóng & Thích nghi (`rplab/pipeline/npc_adapt.py`, `v4_app.py`, `CastDashboard.tsx`):**
   - Có thể xem trước bản thích nghi ($0 hoặc AI) và thả nhân vật từ Thư viện vào thẳng phiên đang chạy theo CAS `simulation_revision`, hoặc cho nhân vật rời đi (`depart` giữ ký ức / `purge` gỡ hẳn).
5. **Nền tính cách 6 trục & Bộ đo (`rplab/world/baseline.py`, `sandbox_metrics.py`, `logic_eval.py`):**
   - Mạng 6 trục (`talkative`, `energy`, `warmth`, `impulsive`, `guarded`, `volatile`), biến cố đời tư theo ngày trong game, và phát hiện lệch nền bằng ngôn ngữ tự nhiên cho `hooks.py` và `pov.py`.

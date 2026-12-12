# Ranh giới tích hợp với Chronicle Engine

Khảo sát hợp đồng hiện tại của RP Lab V2 dựa trên commit `0762e82`. Phần Chronicle cần được đối chiếu trong một giai đoạn có checkout và bộ scenario của engine đó.

## Ranh giới có thể dùng để đánh giá

| Ranh giới | Hợp đồng RP Lab V2 hiện có | Phụ thuộc cần giữ khi thử nghiệm |
| --- | --- | --- |
| Lượt vào và kết quả | `server.Handler._group_turn` nhận world pack, snapshot state, history, options, lorebook, input người chơi và metadata định tuyến. Phát SSE phase, nội dung tạm, usage/debug và `commit` chứa turn cuối cùng, state, info. | Browser phân biệt preview và commit, xử lý rollback và thực hiện save riêng. Replay dùng trace để dựng lại pipeline. |
| Character và world | `rpformat.load_world`, `ccv3_to_char`, `build_single_world_pack` xử lý định dạng v2 với meta, rules, user, cast/characters, locations, opening, lore và knowledge. Card có core, speech, modules và các dữ liệu tác giả. | Có normalize và nâng v1. Mã world/cast, placeholder, ID địa điểm và cạnh authored là ngữ nghĩa dữ liệu, phải kiểm trên fixture nhập thật. |
| Decision | `turn_pipeline.route_turn` trả decision, state pre-render và cost. `group.direct` kết hợp question/answer xác suất với rule và fallback. | Registry `director.*`, taxonomy semantic, threshold, world state và speaker/channel ID cùng định nghĩa hành vi. Decision và Extractor là vai trò độc lập. |
| Prompt assembly | `turn_pipeline.compile_turn` trả messages có thứ tự, lore đã chọn, mục debug, ước tính token và cờ dùng Translator. | Cần đúng registry/override, history có witnesses, lorebooks, world pack, decision và state chính xác. Có thể dùng hàm này để đối chiếu replay offline. |
| Memory | `_filter_hard_memory`, `turn_state.validated_memory`, `summary_*` hoạt động trên facts, known-by, arc, scene summaries và history có nhân chứng. | Scope của tri thức theo channel và nhân chứng thuộc cùng hợp đồng với state. Chu kỳ tóm tắt hiện có job RAM do handler sở hữu. |
| Model provider | Bên Writer, callable streaming nhận messages/options và tạo content, thought, usage, notice hoặc error. Decision trả kết quả xác suất, Extractor trả JSON có kiểm tra. | Adapter, payload, provider fallback, retry và quy đổi role khác nhau. Giữ metric, thông báo lỗi và xử lý stream reset. |
| NPC orchestration | Decision chọn speaker/channel/owed. Hậu xử lý có thể đề cử `next_speaker`. UI mở request tiếp theo với `turn_source=npc_chain`. | Chain phụ thuộc state và lịch sử đã commit. `scene` có thể viết nhiều NPC trong một lượt khác với chuỗi nhiều request. |
| Persistence và trace | `webui.db` đọc/ghi snapshot JSON, settings, lorebooks, editor worlds và trace. `prompts` có đọc file trace tương thích. ISO có DB campaign/checkpoint/cache riêng. | Schema, version, scope session/single/group và quyền sở hữu write cần được thỏa thuận trước khi dùng chung persistence. |

## Phần có thể thử độc lập

- Card/world normalizer, các hàm thời gian, vị trí, xưng hô và bộ lọc lore là ứng viên thử với input fixture và kiểm đầu ra. Kiểm rõ path resolution và lựa chọn fallback trước khi nhúng.
- Context compiler là điểm so sánh prompt có độ bao phủ cao. Dùng snapshot và khóa registry để thấy khác biệt từ data, Decision và chính nội dung prompt.
- Rule cập nhật quan hệ, nhân vật và memory có thể chạy với đáp án mock. Bảo toàn evidence, khóa cạnh và nguyên tắc cập nhật từ văn bản đã commit.
- ISO compiler và prefetch là mô-đun thử riêng cho world có floorplan, campaign và scene cache. Phải đánh giá với runtime ISO đầy đủ nếu đưa pipeline này vào phạm vi sử dụng.

## Coupling và rủi ro

- Hai trang chat giữ buffer UI, payload options, snapshot phiên và logic mở lượt NPC. Giao dịch phục hồi hiện nằm một phần ở browser và một phần ở stream server.
- Host HTTP gắn env, chọn adapter, dựng trace, điều phối summary job và đóng gói hợp đồng SSE. Tóm tắt chạy nền trong tiến trình, còn snapshot nằm ở SQLite do browser ghi.
- Key registry và các đoạn nội tuyến ở builder cùng quyết định prompt. Prompt Studio override có quyền thay nội dung đang hoạt động. So sánh file mặc định đơn lẻ sẽ thiếu phần này.
- Chat đơn có tuyến dựa trên world-v2 và các route tương thích cũ có builder khác. Cần xác định bên sử dụng và nhu cầu chuyển đổi trước khi bỏ route.
- ISO và WebUI đều có chức năng LLM, normalize và persistence với hợp đồng khác nhau. Kiểm riêng conversion và semantics trước khi dùng chung.
- Các khả năng về xử lý đồng thời nhiều tab, đối chiếu turn generation với một session revision và job đang chạy khi tiến trình restart cần được kiểm thử nếu Chronicle thay đổi state ownership.

## Câu hỏi cần giải đáp trước khi tích hợp

1. Engine nào sở hữu snapshot, ID lượt và việc commit, retry hoặc phục hồi giữa stream?
2. Dữ liệu card/world/session cũ được chuyển ở ranh giới nào, có thông tin nào phải mang nguyên qua adapter?
3. Hai bên chuẩn hóa kênh, nhân chứng, facts và quyền biết bí mật theo mô hình nào?
4. Kết quả Decision là score, choice hay state patch? Những ngưỡng và fallback nào cần bảo toàn trên case chung?
5. Ai lập lịch chain và summary, với thứ tự và bảo đảm về persistence ra sao?
6. Thế nào là prompt parity đủ dùng? Bộ scenario nào có thể chạy offline và tiêu chí nào cần chạy model thật qua nhiều lượt?

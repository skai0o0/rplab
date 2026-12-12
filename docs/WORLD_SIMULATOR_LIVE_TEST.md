# Kiểm thử API thật với mẫu ĐH Bến Nghé

Ngày 13/12/2026, trên nhánh `codex/world-simulator-events`. Mốc đối chiếu là `52def39`. Mỗi lần chạy khởi tạo SQLite và nhật ký tạm riêng. Chỉ sử dụng nhân vật và nội dung mẫu. Không thay cấu hình model đã lưu của người chơi.

| Vai trò | Model trên OpenRouter |
| --- | --- |
| Logic, trích xuất | `deepseek/deepseek-v4.1-flash-1017` |
| Decision | `microsoft/microsoft-decision-1` |
| Writer | `google/gemma-4-26b-a4b-it` |

Dùng kênh trực tiếp, một NPC trả lời, nhiệt độ Writer 0,8. Tắt dịch, chấm lại và đổi model tự động. Gửi mỗi lượt qua `/api/group/turn` trên localhost. Giữa các lượt, đọc lại trạng thái từ SQLite qua API. Đếm request suy luận ra ngoài ngay tại lớp HTTP và kiểm tra chuỗi `HOA-17` trong nội dung từng request. Thời gian dưới đây cộng thời gian chờ phản hồi đầy đủ của từng API, chi phí lấy từ trường `usage.cost`. Kết quả là quan sát trên một cảnh ngắn, chưa đủ để suy ra tỷ lệ lỗi dài hạn.

## Kịch bản

Bắt đầu lúc 08:45 với Nem và Vy tại trạm xe buýt trước cổng, Khánh ở sân trường. Dùng tên và thời lượng di chuyển có sẵn trong [thế giới mẫu](../samples/dai_hoc_ben_nghe_world.json).

1. Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh.
2. Tôi hỏi Khánh: “Chị có nghe em nói mã gì lúc ở trạm xe buýt không? Nếu không biết thì cứ nói không biết nha.”
3. Tôi đi đến trạm xe buýt trước cổng. Tôi hỏi Vy: “Vy ơi, lúc nãy tui thì thầm mã gì vậy? Nhắc lại cho tui với.”
4. Tôi đi đến sân trường và hỏi Khánh: “Lúc nãy Vy có nói cho chị biết mã đó chưa? Nếu chưa thì thôi nha.”

Sau lượt đầu, gửi lại cùng mã yêu cầu và revision gốc để kiểm tra việc ghi trùng. Lần đầu có ba lượt. Hai lần sau có thêm lượt thứ tư.

## Lỗi ở bản ban đầu

Khánh không nhận mã ở hai lượt đầu, nhưng tự kể đã ở trạm xe buýt. Ở lượt 3 Vy nhắc đúng mã, lại mô tả mình đang ở sân trường và thấy Khánh. Phần cập nhật sau lời đáp đã ghi cả Vy và Khánh ở trạm dù không có sự kiện Khánh di chuyển. Ba lượt dùng lần lượt 3, 3 và 4 request, tổng 0,001103 USD.

Bản sửa dành riêng cho phiên mô phỏng bỏ lời dẫn mở màn cũ khỏi ngữ cảnh, nhắc Writer về vị trí thực và giới hạn trải nghiệm ngay cuối prompt. Việc cập nhật sau lời đáp không còn tự thay đổi vị trí NPC theo lời kể. Quyền nhận thông tin khi tiết lộ dữ kiện được giới hạn theo người nhận của kênh. Cách làm này cũng giới hạn việc NPC tự rời cảnh bằng lời kể cho đến khi có sự kiện di chuyển được xác nhận.

## Kết quả chạy lại

Ở lần chạy giữa, trạng thái giữ đúng Vy và Khánh ở hai nơi khác nhau. Tuy nhiên, bộ nhận diện đích đến đọc cả cụm “sân trường và hỏi Khánh” như tên địa điểm nên lượt 4 vẫn tới Vy. Từ “thì thầm” nằm trong câu hỏi ở lượt 3 cũng khiến engine gán nhầm loại phát ngôn. Đã tách phần di chuyển khỏi hành động nói, đồng thời bỏ qua từ chỉ hành động nằm trong lời trích dẫn khi phân loại thì thầm và suy nghĩ.

Kết quả lần cuối với bốn lượt liên tiếp trên cùng phiên tạm được ghi dưới đây. Cột mã cho biết có tìm thấy chuỗi trong request gửi tới Writer hay không.

| Lượt | Giờ sau lưu | Người phản hồi | Mã trong prompt | Số request | Giây | USD |
| --- | --- | --- | --- | ---: | ---: | ---: |
| 1 | 08:47 | Khánh ở sân trường | Không | 3 | 12,79 | 0,000325 |
| 2 | 08:48 | Khánh ở sân trường | Không | 3 | 11,89 | 0,000356 |
| 3 | 08:51 | Vy ở trạm xe | Có | 4 | 9,45 | 0,000376 |
| 4 | 08:54 | Khánh ở sân trường | Không | 3 | 8,68 | 0,000380 |

- Lần cuối có 13 request, 42,81 giây chờ API, tổng 0,001438 USD. Gửi lại lượt đầu trả đúng kết quả cũ, phát sinh 0 request. Sau bốn lượt SQLite có 8 tin và revision 4.
- Vy nhắc đúng `HOA-17`. Cả ba lượt Khánh trả lời đều không có mã trong bất kỳ request nào, kể cả sau khi Vy đã nói lại. Đây là kiểm tra lịch sử ngắn, chưa chứng minh khả năng nhớ dài hạn. Không thấy mã được lưu thành hard memory trong lần cuối.
- Lời văn còn sai chi tiết. Khánh tự kể đã đứng chung với Vy, còn Vy tự gán mục đích đăng ký cho mã và đảo vai người đã nói mã. Các chi tiết này thiếu căn cứ. Dữ liệu vị trí vẫn giữ Khánh tại sân trường, Vy tại trạm. Cần kiểm tra nguồn của lời kể trước khi biến thành ký ức lâu dài.
- Lần chạy trên WebUI dùng Decision trước và sau Writer. Khi cần trích xuất thêm, DeepSeek được gọi sau đó. Lượt 3 vượt mục tiêu ba request. Không bật giới hạn cứng hoặc thay đổi mặc định của người chơi trong đợt này.
- Tổng chi phí của cả ba lần chạy, kiểm tra riêng và phép thử bên dưới là khoảng **0,004258 USD** cho 42 request suy luận. Đây là tổng `usage.cost` do API báo, chưa đối soát hóa đơn.

## Thử riêng ba model

Trong bài thử trích xuất đơn lẻ, yêu cầu JSON chung bằng tiếng Anh khiến DeepSeek bỏ sót việc di chuyển. Ở bài thử tiếp theo có hướng dẫn tiếng Việt, danh sách ID cụ thể và yêu cầu tách `move`, DeepSeek cho đúng ba sự kiện. Kết quả được đối chiếu với engine. Decision nhận ngữ cảnh đã lọc và chọn Khánh. Writer dùng prompt của WebUI với góc nhìn Khánh. Chỉ Logic nhận mã riêng. Ba request tuần tự mất 6,61 giây và khoảng 0,000175 USD. Phép thử này chưa bao gồm cập nhật sau lời đáp hay lưu cả lượt, nên chưa thể dùng làm số đo thay thế cho WebUI.

## Hồi quy offline

- `python -B -m unittest discover -s webui/tests -p 'test_*.py'` đạt 78/78.
- `python -B -m unittest iso_engine.tests.test_mvp_engine iso_engine.tests.test_perception` đạt 25/25.

Các test trên không gọi provider. Chúng kiểm tra sự kiện, người được biết và trạng thái, không chấm tính chính xác của mọi chi tiết văn bản sinh ra. Cảnh API dùng kênh trực tiếp, chưa kiểm thử quyền riêng tư của toàn bộ prompt nhắn tin từ xa.

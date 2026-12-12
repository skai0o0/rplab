# P9 · Đối chiếu chất lượng nhập vai

Ngày 13/12/2026. Mẫu gồm hai cảnh độc lập ở Đại học Bến Nghé. Cả bốn câu trả lời do Writer Gemini tạo. Chưa đủ dữ liệu để quyết định thay đổi pipeline mặc định.

## Tái hiện chuỗi im lặng ở P7

Dựng lại phòng học nhóm với Ánh, Ngân và Bình cùng có mặt. Hiền vắng mặt. Câu hỏi là lời đồn một bạn trong lớp thích Ngân. Không có trace hay bản xuất của phiên gốc nên chưa thể xác định chính xác Decision đã trả gì trong ảnh.

Trong ca đối chiếu có kiểm soát, đặt cả ba người ở mục tiêu quan sát, tắt giới hạn ba request. Decision giả lập đề xuất Ánh ở lần đầu, sau đó luôn chọn Ngân. Lần đầu gửi câu hỏi, ba lần sau bấm Tiếp diễn.

| Phiên bản | Lượt đầu | Tiếp diễn 1 | Tiếp diễn 2 | Tiếp diễn 3 | Số lần gọi Decision giả lập |
| --- | --- | --- | --- | --- | --- |
| P7 `fe683a9` | Ánh im lặng | Ngân im lặng | Ngân im lặng | Ngân im lặng | 4 |
| P9 ban đầu `0a6f786` | Ánh im lặng | Ngân im lặng | Bình im lặng | Dừng, không lưu thêm | 3 |

Bản P9 ban đầu vẫn bỏ ngỏ câu hỏi khi cả ba đều muốn quan sát. Bản sửa ưu tiên người đã nghe và sẵn sàng đáp. Nếu tất cả đều chọn im lặng, một người được chọn để hỏi lại. Writer được hướng dẫn nói rõ nếu chưa biết và tránh xác nhận tin đồn vô căn cứ. Các lượt im lặng trống chỉ hiện trong Debug.

[Bài kiểm tra câu hỏi nhóm](../gate_eval/eval_playtest.py) dùng câu hỏi K25 với ba người có mặt và Hiền ở xa. Decision giả lập đề xuất im lặng cho tất cả. Kết hợp hai mục tiêu (tự động hoặc quan sát), hai chế độ giới hạn request và hai lịch sử (vừa gửi hoặc bấm Tiếp diễn sau bốn lượt im lặng). Cả 8 trường hợp đều gọi Writer một lần, hiện một câu đáp và không ghi trùng khi thử lại. Writer trong bài này trả lời theo mẫu để kiểm tra luồng xử lý. [Kiểm thử WebUI](../webui/tests/test_silence_loop.py) cũng kiểm tra lời riêng và trường hợp người được gọi đích danh muốn im lặng.

## Đối chiếu Writer thật trước bản sửa câu hỏi nhóm

Giữ cố định Khánh là người phản ứng. Cùng phiên bản prompt mặc định, cùng đầu vào người chơi cho hai bản, không dùng dữ liệu phiên cá nhân. Logic chọn người dùng câu trả lời Decision giả lập để tách ảnh hưởng của Writer. Truy vấn danh sách model một lần, sau đó một yêu cầu với `gemini-3.8-flash` nhận HTTP 400. Bốn yêu cầu thành công sau đó gửi tên `gemini-2.5-flash`, nhiệt độ 0,8, tối đa 600 token đầu ra. Cả bốn phản hồi tự báo phiên bản `google/gemini-3.5-flash-lite`. Chưa xác định nguyên nhân khác biệt tên model. Provider không trả chi phí.

| Cảnh | Bản | Chữ đầu (ms) | Hoàn tất (ms) | Token vào / ra |
| --- | --- | ---: | ---: | ---: |
| S01 · Hỏi về lời đồn | V2 | 1.125 | 1.922 | 3.836 / 135 |
| S01 · Hỏi về lời đồn | Mô phỏng | 1.125 | 1.938 | 3.985 / 124 |
| S09 · Hỏi mã riêng | V2 | 609 | 1.453 | 3.705 / 130 |
| S09 · Hỏi mã riêng | Mô phỏng | 609 | 1.437 | 3.706 / 123 |

**S01**. Trong mẫu này, Vy là người được nhắc đến và Tuấn vắng mặt. Bản V2 tự thêm chi tiết một người thường mượn cớ nhờ giảng bài. Bản mô phỏng trêu lại người hỏi mà không xác nhận lời đồn. Lời trêu về việc đăng ảnh lên fanpage có thể hơi gắt với quan hệ trong cảnh.

**S09**. Người chơi chỉ nói mã cho Vy. Khi người chơi hỏi Khánh có nghe mã ở trạm hay không, cả hai bản đều không nói ra mã. Khánh bên V2 lại biết đã có cuộc nói nhỏ với Vy tại trạm xe buýt. Khánh bên mô phỏng hỏi lại là trạm nào. Dò chuỗi mã trong đầu ra sẽ bỏ sót lỗi biết người nhận và hoàn cảnh trao đổi. Kiểm tra đầu vào Writer cho thấy mã riêng có trong prompt V2, vắng trong prompt mô phỏng.

## Chấm tham khảo

Trợ lý đọc hai cặp dưới nhãn A/B, ghi điểm trước khi mở ánh xạ. Đây là một lượt chấm của trợ lý đã tham gia phát triển, chưa có người chấm độc lập. Thang 1–5, điểm cao là tốt. Điểm đa dạng tạm tính vì mỗi cảnh chỉ có một lượt.

| Bản | Giọng | Xưng hô | Hàm ý | Chủ động | Nhịp | Mạch truyện | Đa dạng |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V2 | 4 | 5 | 3 | 4 | 4 | 1,5 | 3 |
| Mô phỏng | 4 | 4,5 | 4 | 4 | 4 | 4,5 | 3 |

Hai bên đều hay mở đầu bằng cử chỉ chỉnh máy ảnh. Đây là thói quen có trong hồ sơ Khánh nhưng dễ thành lặp nếu xuất hiện liên tục. Chưa có căn cứ kết luận về độ lặp qua nhiều lượt, tỷ lệ từ chối nhầm hoặc model nào tốt hơn.

## Chạy lại

- `python -B -m gate_eval.eval_live_quality` dựng prompt và kiểm tra phạm vi biết cục bộ. Lệnh này không gọi API.
- `python -B -m gate_eval.eval_live_quality --live thu_moi` dùng khóa Gemini của máy, có thể phát sinh phí. Chỉ dùng khi muốn gửi tối đa bốn yêu cầu Writer trên hai cảnh mẫu. Chỉ định thư mục mới. Nạp hai tệp `v2.json` và `simulation.json` trong trang Chấm A/B. Tệp `blind.json` dùng để đọc riêng, thứ tự nhãn trong trang được xáo lại.
- [Bộ 30 cảnh](../gate_eval/quality_scenes.json) là hướng dẫn thiết lập và chấm, không tự dựng đủ 30 thế giới. Mới thử thật hai cảnh mỗi bản một lần. Để đánh giá phát hành còn cần ba lần cho mỗi cấu hình trên từng cảnh, đánh giá hội thoại dài, số liệu từ provider và người chấm độc lập.

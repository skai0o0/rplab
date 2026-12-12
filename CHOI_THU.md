# Chơi thử RP Lab tại Đại học Bến Nghé

Trên Windows có Python 3.11, mở **Choi_thu_RPLab.bat**. Trình duyệt sẽ mở [phiên Bến Nghé](http://127.0.0.1:7878/group?session_id=playtest_ben_nghe). Giữ cửa sổ máy chủ mở trong khi chơi. Nhấn Ctrl+C trong cửa sổ đó khi muốn dừng. Nếu cổng 7878 đang bận, chạy `python -B -m webui.playtest --port 7879` từ thư mục này.

Bản thử dùng `webui/data/playtest.db` riêng. Lần khởi động đầu tạo phiên mô phỏng có Vy và Khánh ở sân trường, bật sẵn giới hạn ba lần gọi. Mở lại sẽ giữ tiến độ. Để quay về một nhánh khác, dùng danh sách phiên lưu. Các thao tác xem cảnh, đặt lịch, tua giờ, tạo checkpoint, chỉnh trạng thái và tạo nhánh chạy cục bộ.

**Trước khi gửi lời thoại**, chọn provider và model trong phần cấu hình của giao diện nhóm. Có thể dùng `python -B -m webui.playtest --env-file "đường-dẫn-tới-file.env"` nếu đã lưu thông tin provider trong tệp riêng. Bản thử không chứa API key và không sao chép cấu hình phiên chính. Gửi hoặc bấm Tiếp diễn có thể phát sinh phí theo provider. Bản thử chỉ lắng nghe trên máy này.

## Một vòng chơi thử

1. Vào **God Mode → Timeline**, tạo checkpoint “Sân trường”. Mở **Director**, đặt mục tiêu phản ứng cho Vy và Khánh. Gửi “Vy ơi, chào bạn. Khánh ơi, bạn khỏe không?” rồi bấm **Tiếp diễn**. Kiểm tra người đáp, cách xưng hô, trường hợp im lặng và số lần gọi. Logic chỉ thử tách khi cấu hình Extractor dùng được.
2. Nói nhỏ với Vy một mã tự chọn. Mở phần sự kiện để xem ai nghe và ai chỉ quan sát. Hỏi riêng Khánh về mã. Trong Director, bật Debug để xem X-Ray. Ghi lại nếu Khánh nói được mã khi chưa nghe ai kể.
3. Chọn **Player**, nhắn một câu rồi quay về Director. Kiểm tra nhật ký người chơi chỉ có những điều được phép thấy. Nút **xoá** ở góc phải tin của bạn và NPC. Xoá trong mô phỏng giữ các tin sau và trạng thái thế giới, có xác nhận trước khi xoá.
4. Mở **Thế giới ngoài cảnh**. Cho Khánh đi đến trạm xe buýt sau 15 phút, Vy đi sau 60 phút. Đặt một lời nhắn cho Vy nói khi đến. Bấm **+3 giờ**, kiểm tra ai nghe lời nhắn rồi chuyển sang Player để đối chiếu.
5. Trong God Mode, chọn một nhân vật, thử đổi mức quan hệ với người khác và thêm một dữ kiện riêng. **Xem trước thay đổi** rồi **Áp dụng**. Chọn checkpoint “Sân trường”, đặt tên “Lối khác” và **Tạo nhánh**. Chơi tiếp, đổi qua lại giữa hai phiên rồi mở lại ứng dụng. Nhánh mới phải giữ sự kiện và lịch của mốc cũ. Nhánh ban đầu vẫn có các thay đổi sau mốc.

Nếu muốn bỏ một thay đổi lớn, chọn checkpoint tự lưu ngay trước lần can thiệp rồi **Khôi phục**. Đổi giờ trong God Mode có thể bỏ qua tác vụ đến hạn. Dùng Tua giờ để chạy từng sự kiện.

## Ghi nhận kết quả

Ghi tên cảnh, model, người được phép biết, người thực sự trả lời, điều xảy ra và điều mong đợi. Nếu so hai bản, giấu tên model và chấm giọng riêng, xưng hô, hàm ý, tính chủ động, nhịp, mạch truyện và độ lặp. Tránh chia sẻ khoá, trace thô hoặc dữ liệu riêng của phiên thật.

Chạy `python -B -X utf8 -m gate_eval.eval_playtest` để kiểm tra lại bằng HTTP giả lập và SQLite tạm. Xem [phạm vi và kết quả từng chặng](docs/WORLD_SIMULATOR_ROADMAP.md). Bản này giữ V2 mặc định cho phiên thông thường. Player là góc nhìn trên máy cá nhân, chưa có phân quyền người dùng qua mạng.

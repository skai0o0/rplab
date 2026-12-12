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

## Sửa và tạo lại tin nhắn trong phiên mô phỏng

Trong khung chat nhóm, các nút nằm ở góc phải từng tin, cạnh **xoá**. Bạn có thể dùng chúng khi tắt Debug.

- Chọn **sửa** trên tin của bạn hoặc NPC, sửa nội dung rồi chọn **Lưu** hoặc **Huỷ**. Thao tác này giữ người nghe, lời đáp phía sau và trạng thái thế giới. Nếu một tin chứa nhiều sự kiện, hãy sửa từng đoạn riêng để tránh chuyển nhầm lời riêng cho người khác.
- Chọn **↻ tạo lại** trên lời NPC để nhân vật trả lời lần nữa. Thao tác này có thể phát sinh phí. Nếu bạn chọn một tin ở giữa cuộc trò chuyện, ứng dụng sẽ hỏi trước. Khi tạo lại thành công, câu mới thay câu cũ và các tin sau đó bị bỏ. Muốn giữ cả hai hướng trò chuyện, hãy tạo checkpoint trước.
- Phiên mô phỏng giữ trạng thái trước lượt cho 18 tin gần nhất. Nếu thiếu trạng thái, thiếu thông tin người nghe hoặc model gặp lỗi, ứng dụng giữ nguyên cuộc trò chuyện. Bạn vẫn có thể dùng **sửa** để chỉnh lời thoại.

## P9 · Hỏi cả nhóm

Trong phiên mô phỏng, thử hỏi “Có ai biết hôm nay lớp mình học phòng nào không?” Một người đã nghe sẽ được chọn để đáp hoặc hỏi lại ngay khi bạn bấm **Gửi**. Nếu phiên cũ đang kẹt sau một câu hỏi chung và vẫn có người đã nghe ở đó, bấm **Tiếp diễn** một lần. Không cần gửi lại câu hỏi. Bật **Debug** để xem những lượt im lặng đã lưu.

## P9 · Chấm A/B

Nếu đang mở P8, có thể chạy `Choi_thu_RPLab.bat --port 7879` từ thư mục bản mới. Trong giao diện nhóm, chọn **Chấm A/B**. Nút minh họa cho xem tình huống một NPC im lặng nhiều lần, không ghi điểm vào các phiên thật.

1. Chọn hai bản **Xuất JSON** từ cùng một kịch bản, một phiên V2 và một bản mô phỏng. Giữ nguyên lời của người chơi ở mỗi lượt. Mỗi tệp tối đa 20 MB. Nếu có thư mục `Mau_AB` trong bản đóng gói, có thể chọn hai tệp `v2.json` và `simulation.json` trong đó để thử ngay mà không gọi API. Cặp đầu tương ứng S01 đổi tên nhân vật sang Bến Nghé, cặp sau là S09.
2. Mỗi khối gồm lời người chơi và các phản ứng tiếp theo. Chọn tình huống hoặc **Khác**. Chấm từ 1 đến 5 cho từng mục, điểm càng cao càng tốt. Đánh dấu riêng lỗi biết thông tin trái quyền hoặc từ chối nhầm. Bấm **Lưu điểm cặp này** trước khi sang cặp tiếp theo.
3. Nạp lại cùng hai tệp trên cùng trình duyệt và cổng để tiếp tục. Trang chỉ đọc tệp cục bộ. Điểm và ghi chú lưu trong trình duyệt, vì vậy không ghi bí mật vào ghi chú. Chấm hết để mở kết quả và tải phiếu JSON. Chỉ gửi phiếu đã kiểm tra cho người khác, tránh chia sẻ hai tệp xuất phiên.

Có thể tổng hợp nhiều phiếu bằng `python -B -m gate_eval.quality_report phieu1.json phieu2.json`. Mỗi cặp được tính một lần trên mỗi phiếu. Không tính mục **Khác** vào số cảnh trong bộ 30 cảnh. Xem [ghi nhận thử nghiệm P9](docs/P9_ROLEPLAY_QUALITY.md) sau khi chấm để tránh biết trước nguồn.

## Ghi nhận kết quả

Ghi tên cảnh, model, người được phép biết, người thực sự trả lời, điều xảy ra và điều mong đợi. Nếu so hai bản, giấu tên model và chấm giọng riêng, xưng hô, hàm ý, tính chủ động, nhịp, mạch truyện và độ lặp. Tránh chia sẻ khoá, trace thô hoặc dữ liệu riêng của phiên thật.

Chạy `python -B -X utf8 -m gate_eval.eval_playtest` để kiểm tra lại bằng HTTP giả lập và SQLite tạm. Xem [phạm vi và kết quả từng chặng](docs/WORLD_SIMULATOR_ROADMAP.md). Bản này giữ V2 mặc định cho phiên thông thường. Player là góc nhìn trên máy cá nhân, chưa có phân quyền người dùng qua mạng.

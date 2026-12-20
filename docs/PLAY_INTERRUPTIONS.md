# Những vấn đề còn làm gián đoạn cuộc chơi (18/12/2026)

Ghi chú nội bộ, viết sau khi deploy `cc6f96d`. **Cập nhật 20/12/2026:** mục 1, 2, 3, 4 và phần câu cửa miệng của mục 8 đã sửa trong code, chưa deploy.

**Nguồn bằng chứng.** Mỗi mục ghi rõ một trong hai loại:
- **Tái hiện**: đã chạy thử và thấy lỗi xảy ra.
- **Đọc code**: đường đi trong code dẫn chắc tới lỗi, nhưng chưa chạy thử.

**Chưa có:** tần suất trên bản live. Dữ liệu chơi nằm trên VPS và chưa được đọc cho báo cáo này, nên thứ tự dưới đây xếp theo mức thiệt hại mỗi lần gặp, không theo số lần gặp.

## Tóm tắt

| # | Vấn đề | Người chơi thấy gì | Bằng chứng | Công sửa |
|---|---|---|---|---|
| 1 | Writer gặp lỗi máy chủ tạm thời thì hỏng cả lượt | Báo lỗi, phải gửi lại và chờ lại từ đầu | Tái hiện | **Đã sửa** |
| 2 | Lượt hỏng thì mất luôn tin vừa gõ | Tin biến mất, phải gõ lại | Đọc code | **Đã sửa** |
| 3 | Mất kết nối đúng lúc lượt hỏng thì màn hình khóa khoảng 4 phút | "Đang lấy lượt đã lưu…", nút Dừng không có tác dụng | Đọc code | **Đã sửa** |
| 4 | Chat 1-1 không lấy lại lượt sau khi mất kết nối | Báo lỗi hoặc đứng im, dù máy chủ có thể đã lưu câu trả lời | Đọc code | **Đã sửa** |
| 5 | Logic hỏng thì lượt vẫn chạy nhưng thiếu dữ liệu, không báo | Nhân vật bỏ qua việc vừa nhờ, kịch bản không chạy | Đọc code | Vừa |
| 6 | Chờ lâu, nhất là khi nhiều người đáp | Mỗi người đáp là một lần chờ Writer | Đo một phần | Lớn |
| 7 | Chơi dài thì chuyện cũ mờ dần | Nhân vật quên chi tiết cũ | Đọc code | Vừa |
| 8 | Câu cửa miệng và phản ứng nền lặp lại | Văn đoán trước được, tụt cảm xúc | Đo | Câu cửa miệng: **đã sửa**; phản ứng nền: chưa |

## Nhóm A: lượt chơi bị đứt

### 1. Writer không thử lại khi máy chủ bận
`open_stream` trong `rplab/providers/llm.py` chỉ thử lại khi chưa kết nối được. Nếu máy chủ trả 429 hoặc 503, lượt dừng ngay.

- **Tái hiện:** máy chủ giả trả lỗi đúng một lần rồi chạy bình thường. Cả 429 và 503 đều làm lượt hỏng sau 1 request, dù request thứ hai chắc chắn thành công.
- **Thiệt hại:** phần Logic và Decision đã chạy (đã tốn tiền) bị bỏ, vì lượt chỉ được lưu khi Writer viết xong.
- **Ngoại lệ:** nếu có cấu hình model dự phòng thì Writer chuyển sang model đó. Chưa kiểm tra bản live có bật hay không.
- **Logic cũng dính** khi dùng server riêng (provider `custom`), vì nó đi qua cùng hàm `open_stream`. Lúc đó lượt không đứt mà rơi vào mục 5. Logic qua OpenRouter/Venice và Decision thì đã có thử lại.
- **Đã sửa:** mọi lệnh gọi model theo chung một luật (`retry_wait` trong `llm.py`): gặp 429/500/502/503/529 hoặc chưa kết nối được thì gửi lại, tối đa 3 lần, có giãn cách. Không gửi lại khi Writer đã viết được chữ nào, khi lỗi do khóa hoặc tham số sai, hoặc khi lượt đang bị giới hạn chi phí.

### 2. Tin vừa gõ bị mất khi lượt hỏng
`Composer.tsx` xóa ô nhập ngay khi gửi. Khi lượt báo lỗi, `App.tsx` và `SingleChat.tsx` xóa luôn tin đang chờ và không trả chữ về ô nhập. Tin dài mất hẳn.

- **Đã sửa:** chữ trong ô nhập và tin đang gửi được giữ theo từng phiên (`webapp/src/drafts.ts`) cho tới khi máy chủ lưu xong, kể cả khi đổi tab hay tải lại trang. Lượt hỏng hoặc bị dừng thì tin và trích dẫn quay về ô nhập, đặt trên phần vừa gõ thêm. Lệnh gõ sai cũng quay về để sửa.

### 3. Màn hình khóa khoảng 4 phút
Khi mất kết nối, giao diện hỏi máy chủ mỗi 3 giây, tối đa 80 lần, xem lượt đã lưu chưa. Nếu lượt đã hỏng trên máy chủ thì nó không bao giờ được lưu, nhưng giao diện không biết và vẫn chờ hết. Trong lúc đó không gửi được tin và nút Dừng không có tác dụng.

- **Khi nào gặp:** tắt màn hình điện thoại lúc lượt đang chạy rồi lượt lỗi; hoặc máy chủ khởi động lại giữa lượt. `deploy/update.sh` khởi động lại ngay, không chờ lượt đang chạy.
- **Đã sửa:** máy chủ ghi kết cục từng lượt (`rplab/turn_registry.py`), giao diện hỏi qua `/v4/turns/status` và thoát chờ ngay khi biết. Nút Dừng dùng được cả lúc mất mạng. Máy chủ khởi động lại làm vault khóa thì màn hình nhập khóa hiện ra, mở xong lượt dở được xử lý tiếp. `deploy/update.sh` đợi lượt đang chạy tối đa 3 phút rồi mới khởi động lại.

### 4. Chat 1-1 thiếu phần cứu lượt
Chat nhóm có phần phát hiện luồng chết và chờ lượt đã lưu; `SingleChat.tsx` thì không. Kết nối đứt hẳn thì báo lỗi và không tải lại phiên; kết nối chết im lặng (điện thoại ngủ) thì màn hình cứ chờ tới khi bấm Dừng. Nếu lượt cũ đã được lưu, gửi lại sẽ thành hai tin giống nhau, vì mỗi lần gửi mang một `request_id` mới.

- **Đã sửa:** chat nhóm và 1-1 dùng chung một đường chạy lượt (`webapp/src/turn.ts`). Nút Dừng ở 1-1 giờ dừng thật trên máy chủ; trước đây câu trả lời vẫn được lưu ngầm. Máy chủ cũng từ chối lượt gửi từ màn hình đã cũ. Playground giữ nguyên vì chỉ để thử model.

### 5. Logic hỏng mà người chơi không biết
Khi Logic lỗi, engine chuyển sang luật dự phòng. Lượt vẫn ra câu trả lời, nhưng không ghi được việc người chơi vừa nhờ, lịch hẹn, hay kịch bản đạo diễn. Lỗi này chỉ hiện trong bảng Debug.

- **Hướng sửa:** hiện một dòng nhỏ dưới tin ("Đạo diễn lỗi ở lượt này, bấm để chạy lại"), và cho Logic một model dự phòng.

## Nhóm B: chờ lâu

### 6. Thời gian mỗi lượt
- **Writer:** trung vị khoảng 28 giây, lâu nhất 52 giây mỗi câu. Đo ở gateway test miễn phí, có bật suy luận; không phải số của bản live.
- **Logic:** 13–25 giây theo ghi chú ngày 16/12 trong ROADMAP.
- **Nhiều người đáp:** mỗi người là một request Writer riêng, chạy nối tiếp. Ba người đáp là ba lần chờ.
- **Hướng sửa:** đo từng pha trên bản live trước. Ứng viên rẻ nhất là chuẩn bị context của người kế tiếp trong lúc người trước đang viết.

## Nhóm C: không đứt lượt nhưng tụt nhập vai

### 7. Chuyện cũ mờ dần
Writer đọc nguyên văn 6–14 tin gần nhất. Xa hơn chỉ còn 4 tóm tắt cảnh (mỗi cái tối đa 260 ký tự), một đại cương 420 ký tự và 2 ký ức được tìm lại. Khi đại cương đầy, phần cũ nhất bị cắt bỏ.

- **Hướng sửa:** nén đại cương theo ý quan trọng thay vì cắt đầu; đo bằng câu hỏi về chuyện ở lượt rất cũ.

### 8. Lặp câu cửa miệng và phản ứng nền
Đếm trên 13 câu trả lời của Ánh với prompt cũ, mỗi câu từ một lượt thử riêng:
- "Ý là" xuất hiện ở 12/13 câu, "hiểu hông" ở 9/13.
- Cả 13 câu đều có dòng phản ứng của người xung quanh; 10/13 dòng là Kim Ngân gật đầu hoặc mỉm cười.

Prompt mới, đủ 14 câu: câu cửa miệng chưa cải thiện (13/14 và 10/14). Ngân gật đầu hoặc mỉm cười còn 6/14, nhưng mẫu quá nhỏ để kết luận.

- **Nguyên nhân của câu cửa miệng (có bằng chứng):** "Ý là…" và "Hiểu hông?" nằm ở hai chỗ trong phần nhân vật của prompt: danh sách từ nối của lời nói trực tiếp, và danh sách câu cửa miệng "dùng thỉnh thoảng". Các tin cũ trong lịch sử cũng đầy hai cụm này. Trong phần suy luận, model nhắc "Ý là" ở 38/39 lượt, có lượt tự đánh dấu như một mục phải có. Khối [TRÁNH LẶP] có sẵn không chặn được, vì nó chỉ đếm cặp từ lặp trong phần hành động và cố ý bỏ qua lời thoại (`_repetition_guard` trong `compiler.py`).
- **Phản ứng nền:** được yêu cầu ở gần như mọi lượt có người đứng cạnh. Đây mới là nghi ngờ, chưa kiểm chứng.
- **Đã sửa câu cửa miệng:** engine tự đếm. Cụm nào trong thẻ nhân vật đã xuất hiện ở 2 tin gần nhất của người nói thì lượt này bị cất khỏi danh sách "dùng thỉnh thoảng" và bị nêu tên trong [TRÁNH LẶP]. Prompt thật của 7 cảnh thử đều đã cất đúng cụm. **Chưa đo được bằng model thật:** tài khoản model thử nghiệm hết hạn mức chi tiêu tháng (20/12).
- **Còn lại:** phản ứng nền; chỉ nên xin khi có lý do.

## Đã sửa trong bản vừa deploy
- Trạng thái cơ thể đặt bằng God Mode trước đây không tới Writer (tay bó bột vẫn cầm bút viết, 2/2 lần). Giờ đã tới.
- Thời gian vừa trôi qua và giờ hẹn giờ có trong prompt; lịch hẹn không còn bị gán nhầm cho người nghe được.

## Đã kiểm tra, không phải lỗi của bản live
- "Hiển đâu rồi?" trả lời sai: bản live tự bỏ dữ kiện mở đầu đã cũ ở mỗi lượt (`expire_stale_memory`). Phép thử của tôi bỏ qua bước này nên mới thấy lỗi.

## Thứ tự đề xuất
1. Đọc số liệu trên VPS để biết lượt hỏng bao nhiêu, vì lỗi gì, pha nào chậm nhất.
2. Mục 5, rồi 6, dựa trên số liệu đó.
3. Mục 7 và phản ứng nền ở mục 8: cần bạn đọc thử văn trước khi chốt.

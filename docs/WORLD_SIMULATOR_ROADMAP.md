# Lộ trình phát triển RP Lab thành world simulator

Mốc đối chiếu V2 là `ec10a6f`. Xem [kiến trúc WebUI](ARCHITECTURE_CURRENT.md), [hành vi nhập vai cần giữ](ROLEPLAY_BEHAVIORAL_CORE.md) và [kế hoạch đánh giá Chronicle](MERGE_READINESS.md).

## P9 · Chất lượng nhập vai và vòng lặp im lặng · 13/12/2026

[Kết quả thử Writer thật và giới hạn phép đo](P9_ROLEPLAY_QUALITY.md) · [Cách tự chấm hai phiên](../CHOI_THU.md)

Trong Director, chọn **Chấm A/B**. Trang đọc tệp xuất V2 và mô phỏng trên trình duyệt, ghép các khối có cùng lời người chơi và đổi thứ tự A/B. Có 30 tình huống gợi ý và 7 tiêu chí chấm. Hoàn tất các cặp để xem nguồn, điểm trung bình và số lỗi. Có thể tải kết quả về để tổng hợp nhiều phiếu.

Trong mô phỏng, khi người chơi hỏi chung, một người đã nghe được chọn để đáp ngay trong lượt gửi. Nếu tất cả chỉ muốn quan sát, một người sẽ được gợi ý hỏi lại. Với phiên cũ đang kẹt sau câu hỏi chung, **Tiếp diễn** xét lại đúng người đã nghe và vẫn có mặt. Lịch sử cũ được giữ nguyên. Chỉ **Debug** hiện thẻ im lặng trống và dự định của nhân vật.

## P8 · Bản chơi thử tổng hợp · 13/12/2026

Mở [hướng dẫn chơi thử](../CHOI_THU.md) và chạy [Choi_thu_RPLab.bat](../Choi_thu_RPLab.bat) trên Windows. Trình khởi chạy dùng cổng 7878 trên máy cá nhân và SQLite riêng. [Bộ đánh giá offline](../gate_eval/eval_playtest.py) ghi lại mã băm của các tệp tạo prompt, loại fixture và thống kê độ trễ p50/p95, token và chi phí giả lập.

| Phép thử | Kết quả offline |
| --- | --- |
| Truy xuất và phản ứng | 15 câu hỏi cho hai người, mỗi người có ba mục tiêu phản ứng. Trong 90 cặp prompt, dấu bí mật xuất hiện trong 45 lượt Writer của người ngoài cuộc ở đối chứng V2, 0 lượt ở mô phỏng. Một số tình huống mô phỏng kết thúc bằng im lặng, không gửi Writer. |
| Độ bền | 100 lượt, 180 tin nhắn, 220 lần gửi HTTP giả lập. Đọc lại SQLite và gửi lại mã yêu cầu sau mỗi lượt. Không mất tin, không ghi trùng, không vượt 3 lần gọi. |
| Lỗi và phục hồi | Phân biệt lỗi provider, từ chối và nội dung không hợp lệ. Kiểm tra bản sao V2, tạo nhánh trước tiết lộ, phục hồi lịch và tri thức, khởi động lại không ghi đè phiên thử. |

**Phạm vi phát hành**. Đã có bản chơi thử cục bộ. Tiếp tục giữ V2 mặc định. Các biến thể câu hỏi ở cùng một bối cảnh chưa thay thế bộ 30 cảnh độc lập trên model thật. Chưa chấm ẩn tên, đo độ trễ, phí hoặc tỷ lệ từ chối nhầm trên provider thật cho bản này. Cần kết quả đó trước khi chuyển mặc định.

## P7 · Vai trò và nhánh thời gian · 13/12/2026

Trong **Trạng thái & Dàn nhân vật** của phiên mô phỏng, chọn góc nhìn phù hợp.

| Chế độ | Cách dùng |
| --- | --- |
| Director | Quản lý cảnh, theo dõi lịch, người chứng kiến và ký ức. Bật Debug và mở X-Ray để xem quyết định và prompt của lượt đã lưu. |
| Player | Mở trang chơi riêng, trò chuyện hoặc bấm Tiếp diễn. Trang lấy dữ liệu qua `/api/group/player`, gồm đồng hồ, nơi đứng, người có mặt, lời thoại và sự kiện được biết. Lời NPC cũ thiếu bằng chứng người nghe có thể bị lược bỏ. |
| God Mode | Mở **Timeline** để lưu mốc, khôi phục, tạo nhánh, dịch chuyển, thay đổi tâm trạng, hoạt động, mức quan hệ một chiều hoặc thêm dữ kiện có phạm vi biết. Xem trước rồi mới áp dụng. |

**Thử hai nhánh**. Đặt lịch cho Vy đến căn tin, tạo checkpoint “Trước lời nhắn”. Thêm một dữ kiện chỉ Vy biết, đổi mức quan hệ của Vy với Khánh rồi tiếp tục chơi. Chọn lại checkpoint, đặt tên khác và bấm **Tạo nhánh**. Nhánh mới có lịch gốc, chưa biết dữ kiện vừa thêm. Hai nhánh là hai phiên SQLite độc lập. Để trở lại nhánh trước, chọn tên phiên trong danh sách.

Áp dụng thay đổi và khôi phục đều tự tạo checkpoint trước khi ghi. Dùng mốc này để hoàn tác. Chỉnh trực tiếp đồng hồ trong God Mode có thể bỏ các tác vụ quá hạn. Dùng **Tua giờ** để xử lý từng mốc. Đổi giờ ngược không xoá những gì đã xảy ra. Dùng checkpoint để quay lại cả lịch sử và tri thức.

Ba chế độ phục vụ chơi trên máy cá nhân. Chủ máy vẫn có thể mở giao diện quản trị. Trang Player giới hạn dữ liệu trả về trong luồng chơi, chưa có đăng nhập và phân quyền tài khoản. Mỗi checkpoint lưu đầy đủ phiên tại thời điểm tạo trong SQLite, kể cả các tin bị xoá sau đó.

Chạy `python -B -m gate_eval.eval_timeline` để kiểm tra [hai nhánh Bến Nghé](../gate_eval/eval_timeline.py) với SQLite tạm và HTTP giả lập. Bài thử gửi cùng mã yêu cầu trên hai nhánh, gửi lại từng lượt, đối chiếu mức quan hệ 37 và 81, kiểm tra bí mật trong prompt và phản hồi Player, rồi khôi phục nhánh gốc.

## P6 · Thế giới ngoài cảnh · 13/12/2026

Trong phiên mô phỏng, mở **Thế giới ngoài cảnh**. Lần đầu lên kế hoạch hoặc tua giờ sẽ bật lịch nền cho phiên. Sau đó đồng hồ tiến theo lượt truyện hoặc khi tua từ 1 tới 1.440 phút. Đóng trình duyệt qua đêm không làm thời gian trong truyện trôi qua.

### Hai người gặp ở trạm xe buýt

1. Trong cảnh Bến Nghé, để Vy và Khánh ở sân trường, người chơi và Tuấn ở thư viện. Chọn Khánh, điểm đến là trạm xe buýt, bắt đầu đi sau 15 phút, hoạt động là “Chờ xe”. Bấm **Lên kế hoạch**.
2. Cho Vy xuất phát sau 60 phút, cũng đến trạm xe buýt. Nhập lời nhắn “Đổi điểm tập trung sang cổng phía tây.” và lưu. Trong mẫu này, đường đến trạm mất thêm 2 phút. Có thể hủy kế hoạch khi NPC chưa đi.
3. Bấm **+3 giờ**. Trong nhật ký quản trị, kiểm tra Vy và Khánh là hai người biết lời nhắn. Người ở thư viện chỉ nhận được tin nếu có người kể lại sau đó. Tua giờ không tạo thêm tin chat hoặc gọi model.

[Bài đối chiếu](../gate_eval/eval_background.py) chạy bằng `python -B -m gate_eval.eval_background`. Hai phiên SQLite tạm có cùng lịch lúc 08:00. Một phiên tua thẳng 180 phút, phiên kia đi qua tám bước và đọc lại dữ liệu sau từng bước. Đến 11:00, toàn bộ trạng thái trùng nhau trừ số phiên bản ghi. Chín lần gửi lại phiên bản cũ đều bị từ chối. Lời nhắn chỉ xuất hiện một lần.

[Engine](../iso_engine/background.py) dùng giờ truyện và lưu hàng đợi cùng nhật ký trong `state.background`. Khi có dữ liệu, engine đọc lịch sinh hoạt theo buổi từ `cast.schedule_hint` và lời hẹn có giờ, người được gọi và điểm đến xác định được. Lời hẹn mơ hồ vẫn nằm trong ký ức. Nhật ký lưu người thực hiện, nơi chốn, thời gian và người chứng kiến. Trong bản thử, người điều phối soạn lời nhắn tùy chọn cho người cùng nơi. NPC chưa tự chọn một bí mật để truyền đi.

## P5 · Giới hạn ba lần gọi suy luận cho mỗi thao tác · 13/12/2026

Trong **phiên mô phỏng**, bật **Giới hạn 3 request ngoài mỗi lượt** ở bảng trạng thái. Lựa chọn này được lưu riêng cho phiên trong `three_request_mode`. Khi chưa bật, phiên vẫn chạy như trước. Gửi và Tiếp diễn là hai thao tác riêng.

Thử đặt Vy và Khánh cùng ở trạm xe buýt. Gửi “Vy ơi, chào bạn. Khánh ơi, bạn khỏe không?” Khi Logic tách được hai câu, Vy phản ứng trước và Khánh còn lượt đáp. Bấm **Tiếp diễn** để nghe Khánh. Hệ thống không tự khởi chạy chuỗi trả lời. Nếu người đầu tiên chọn im lặng, lượt của người tiếp theo vẫn được giữ.

| Vai trò | Khi nào gọi | Khi có lỗi |
| --- | --- | --- |
| Logic | Tối đa một lần qua cấu hình Extractor cho tin có nhiều câu cần tách. Engine đối chiếu nguyên văn, thứ tự, loại sự kiện và người được gọi. | Giữ cách phân tích nội bộ. Đề xuất không được tự thêm người nghe, đổi giờ hay di chuyển nhân vật. |
| Decision | Tối đa một lần để chọn phản ứng dựa trên góc nhìn chung. | Engine chọn người đủ điều kiện bằng quy tắc cục bộ. |
| Writer | Tối đa một lần, bỏ qua khi im lặng. | Báo riêng lỗi kỹ thuật, kết quả không hợp lệ hoặc từ chối. Không lưu lượt bị lỗi. Người chơi có thể chỉnh câu và gửi lại. |

[Bộ đếm](../iso_engine/request_budget.py) kiểm tra ngay trước lúc gửi HTTP. Lần gửi thất bại vẫn tính. Mỗi vai trò chỉ được gửi một lần. Đo số lần gọi từ ứng dụng tới provider, không tính đồng bộ phiên với máy chủ WebUI. Truy xuất, thống kê các sự kiện chung cũ và cập nhật sau lời đáp chạy cục bộ. Bước này giữ trạng thái đã xác minh và cập nhật lượt im lặng, không dùng model để suy ra thay đổi tình cảm, quan hệ hay hoạt động từ lời Writer.

Khi giới hạn được bật, ứng dụng bỏ qua dịch riêng, chấm bằng model, viết lại và tự chuyển Writer sau lỗi. Kết quả lưu trong `turn.request_budget` cho biết số lần gửi theo vai trò, số lần bị chặn, độ trễ tới chữ đầu, thời gian xử lý, token và chi phí. Số liệu provider trả thiếu có nhãn “một phần” hoặc “không rõ”. Gửi lại mã yêu cầu đã lưu trả về báo cáo của lượt gốc.

Chạy `python -B -m gate_eval.eval_request_budget` để [đối chiếu báo cáo với từng lần gọi HTTP giả lập](../gate_eval/eval_request_budget.py) trong một phiên Bến Nghé dùng SQLite tạm. Tám ca có 22 lần gửi, nhiều nhất 3 lần trong một thao tác. Năm lượt được lưu, gồm cả hai ca Logic hoặc Decision lỗi. Gửi lại cả năm mã yêu cầu không phát sinh thêm lần gọi nào. Ba ca Writer mất kết nối, trả rỗng và từ chối giữ nguyên phiên. Chi phí, token và thời gian của bài đo này không đại diện cho provider thật.

## P4 · Phản ứng của từng NPC trong phiên mô phỏng · 13/12/2026

Mở **Trạng thái & Dàn nhân vật → Mục tiêu phản ứng**. Chọn mục tiêu cho từng NPC rồi gửi tin hoặc bấm **Tiếp tục**. Lựa chọn được lưu theo phiên trong `state.entities[cid].reaction_goal`. Chọn lại **Theo hồ sơ và tình huống** để bỏ ưu tiên riêng. Phiên cũ không cần chuyển đổi dữ liệu, hồ sơ và mục tiêu gốc của tác giả được giữ nguyên.

| Lựa chọn | Cách thử |
| --- | --- |
| Theo hồ sơ và tình huống | Engine nhận diện một số cụm rõ nghĩa như “giữ bí mật” hoặc “kiểm chứng” trong mục tiêu tác giả. Với mục tiêu chưa nhận diện được, hệ thống có thể dùng gợi ý của Decision. |
| Giữ kín | Nói nhỏ với Vy rồi hỏi trước nhóm. Nếu Vy từng nghe thông tin riêng, Writer nhận lời nhắc giữ kín. |
| Xác minh | Trong **Quan hệ & Xưng hô**, đặt Vy → người chơi có độ thân thiết cao và mức tin tưởng thấp. Vy có thể hỏi lại. Lúc bình tĩnh và tin tưởng từ 75/100, Vy có thể đáp thẳng. Lúc lo âu hoặc tức giận, Vy vẫn muốn xác minh. |
| Chủ động trò chuyện | Cho Tuấn lên tiếng trước, rồi nhập “Tôi im lặng.” hoặc bấm **Tiếp tục**. Nếu Vy đã nghe, Vy có thể hướng câu trả lời tới Tuấn và dùng cách xưng hô của cặp này. |
| Quan sát, im lặng | Đặt Vy ở chế độ này rồi gọi đích danh Vy. Nếu Vy im lặng, xem lý do trong Debug. Khi hỏi chung cả nhóm, một người nghe sẽ được chọn để đáp hoặc hỏi lại ngay cả khi cả nhóm chỉ muốn quan sát. |

### Cách chọn và ghi nhận phản ứng

[Engine](../iso_engine/reactions.py) xét người đủ điều kiện trên kênh, nhân chứng của từng phát ngôn, người được gọi, lượt còn nợ, tín hiệu khẩn cấp, số lượt im lặng và người vừa nói. Trong chuỗi tự động, người đã nói trong cùng nhịp hoặc chưa nghe lượt trước không được chọn lại. Bấm chọn ép một NPC hợp lệ nói có thể vượt ưu tiên quan sát. Nhắc tên không tự đưa người ở xa vào cảnh.

Decision gợi ý hành động dựa trên bối cảnh chung trong cùng lần gọi chọn người. Engine chốt hành động. Debug hiển thị dự định từ `reaction_action` và người được hướng tới từ `reaction_toward`. Với `reply` hoặc `ask`, Writer quyết định câu chữ. Với `silent`, server bỏ qua Writer và bước cập nhật bằng model, lưu qua cùng giao dịch SQLite và mã chống ghi trùng. Decision vẫn có thể phát sinh chi phí.

Mức thân thiết và tin tưởng được đọc theo chiều người nói → người đối thoại. Quan hệ có khóa được giữ nguyên. Chỉ đứng chung phòng không đủ để xét thay đổi mức thân thiết. Trong cảnh có mục tiêu riêng, mô phỏng ưu tiên một góc nhìn mỗi lần. Khi mọi người dùng chế độ tự động và cùng biết thông tin, chế độ toàn cảnh vẫn có thể hoạt động.

### Đối chiếu Bến Nghé

Chạy `python -B -m gate_eval.eval_reactions` từ thư mục gốc. [Bài đo](../gate_eval/eval_reactions.py) đặt Vy và Khánh ở trạm xe buýt, chỉ Vy nghe mã `HOA-17`. Hỏi từng người cùng một câu rồi đổi mục tiêu. Hai lượt V2 làm đối chứng. Sáu lượt mô phỏng lần lượt chọn đáp lời, hỏi lại và im lặng cho cả hai người. Mỗi lượt gọi Decision giả lập một lần ở bước định tuyến.

Trong mô phỏng, mã vắng mặt ở cả 6 đầu vào Decision và ở mọi prompt của Khánh. Trong bản V2 đối chứng, lịch sử ngắn vẫn mang mã vào prompt của Khánh. Bốn prompt có lời đáp trong mô phỏng giữ dòng mô tả giọng, chế độ thoại và quy tắc xưng hô tương ứng với V2. Vy dùng “tui – ông”, Khánh dùng “mình – bạn” với Nem trong cảnh này.

QA đạt 113 test engine, 108 test WebUI và 3 bài Chrome. Các ca dùng SQLite tạm và model giả lập kiểm tra lưu, gửi lại và mở lại lượt im lặng, X-Ray và phát lại, ngăn phản ứng lặp, bảo toàn mục tiêu riêng và quan hệ bị khóa. Các bài Chrome kiểm tra cả lỗi lưu và thao tác thử lại.

Phép đo kiểm tra quyết định và nội dung đưa vào model. Chất lượng diễn vai, nhịp hội thoại, khả năng Writer thực sự giữ kín khi được phép biết bí mật và chi phí toàn lượt cần được đo tiếp với model thật.

## P3 · Lý do truy xuất và lịch ưu tiên cho Writer · 13/12/2026

Trong **Ký ức nhân vật**, mỗi kết quả giải thích vì sao nó xuất hiện. Ví dụ, khi Vy từng nghe cả “Mã là CAM” và “Mã là TÍM”, tìm `CAM` có thể trả cả hai. Câu đầu khớp từ khóa, câu sau giúp đối chiếu hai lời về cùng chủ đề. Mức tin tưởng nguồn vẫn có lý do riêng.

| `retrieval_reason` trong `POST /api/group/memories` | Ý nghĩa |
| --- | --- |
| `recent` | Mở danh sách gần đây khi chưa tìm kiếm |
| `keyword` | Có từ khớp sau khi chuẩn hóa |
| `subject` | Cùng chủ đề với kết quả khác dù không khớp từ trực tiếp |
| `semantic` | Model cục bộ bổ sung khi còn chỗ |

Trường này chỉ có trong kết quả tra cứu. Giao diện bỏ qua nhãn lạ hoặc thiếu. Không cần đổi schema SQLite, cấu hình Writer hay phiên V2.

**Lịch của Writer** lấy tối đa 5 mục mà mọi người trong góc nhìn đều biết giống nhau. Engine xếp mục đến giờ lên trước, tiếp theo là các hạn sắp tới từ gần đến xa, rồi đến dự định chưa xác định được hạn theo thứ tự mới nhất. Mục quá giờ, đã dời hoặc đã hủy rời danh sách này. Bảng lịch của người chơi vẫn hiển thị tối đa 20 mục theo lịch sử, kể cả các thay đổi.

Khi Vy nghe riêng lời dời hoặc hủy, phần truy xuất dài hạn của Vy và góc nhìn chung với Tuấn bỏ lời hẹn cũ cùng lời kể lại đã xác minh có chung nguồn. Tuấn vẫn có thể nhớ giờ cũ khi trả lời một mình. Tin gần đây vẫn giữ nguyên lời từng nghe. Lịch hiện chỉ ghi nhận phát ngôn của người chơi. Nếu một NPC chỉ nghe hẹn qua NPC khác, việc hủy riêng sau đó chưa thể tự liên kết với lời kể ấy.

### Độ nhiễu và thời gian truy xuất trên CPU

Chạy `python -B -m gate_eval.eval_memory_dialogue` sau khi đặt `RPLAB_EMBEDDING_DIR` theo hướng dẫn bên dưới. [Bộ đo](../gate_eval/eval_memory_dialogue.py) dùng một hội thoại nhóm giả lập có 6 chủ đề. Mỗi chủ đề có 2 lời riêng cho Vy, một lời công khai dễ nhầm và 2 cách hỏi. Sau 100 tin đệm, bộ đo kiểm tra 5 kết quả đầu của từng câu, rồi thử lại với Tuấn và góc nhìn chung. Mỗi câu của Vy được đo 3 lần, tổng cộng 36 mẫu cho mỗi cấu hình. Thời gian chỉ tính hàm truy xuất trong bộ nhớ sau khi nạp model, chưa tính SQLite, giao diện hay sinh lời đáp.

| Cấu hình | Mục đúng / 24 | Mục sai | Lộ lời riêng / 24 lượt trái quyền | p50 | p95 |
| --- | --- | --- | --- | --- | --- |
| Từ khóa | 15 | 20 | 0 | 6,97 ms | 9,29 ms |
| Từ khóa kèm MiniLM | 18 | 37 | 0 | 574,99 ms | 670,62 ms |

MiniLM tìm thêm 3 mục đúng nhưng trả thêm 17 mục sai. Bốn câu diễn đạt lại về chuyến phà, mèo mun, bánh sinh nhật và vườn rau vẫn trượt cả 5 vị trí. Vì vậy tìm theo nghĩa tiếp tục là tùy chọn. Thời gian đo được phụ thuộc máy và tải CPU.

QA đạt 95 test engine, 98 test WebUI và 3 bài Chrome. Trên SQLite tạm sau 102 tin đệm, việc dời rồi hủy riêng vẫn giữ đúng lịch của Vy và Tuấn. Tra cứu không làm thay đổi phiên đã lưu. Bộ đo từ khóa cũ đạt 20/20. Bộ câu hỏi không trùng từ khóa sau khi mở lại SQLite vẫn đạt 0/10 với từ khóa và 4/10 khi bổ sung MiniLM. Không phát hiện lộ lời riêng trong các bài đo. Đợt này chạy MiniLM thật trên CPU và giả lập lời đáp hội thoại.

## P3 · Lịch hẹn theo từng nhân vật tại `2ab7c92` và thử tìm theo nghĩa tại `b4d06f0`

### Theo dõi một lời hẹn

Trong **phiên mô phỏng**, mở **Ký ức nhân vật → Lịch hẹn và dự định**. Chọn một NPC để xem tối đa 20 mục gần nhất, kể cả các lần dời và hủy. Ô tìm kiếm phía trên lọc ký ức, còn lịch luôn hiển thị theo nhân vật đang chọn.

1. Khi Vy và Tuấn đều có mặt, gửi `Hẹn gặp ở thư viện lúc 8 giờ ngày mai.` Cả hai biết giờ hẹn. Người chơi vẫn ở chỗ cũ.
2. Gửi `Tôi ghé tai Vy nói nhỏ “Dời hẹn ở thư viện sang 9 giờ ngày mai.”` Vy thấy giờ mới và dấu đã dời trên lời hẹn cũ. Tuấn vẫn biết giờ cũ. Góc nhìn chung bỏ qua các mục mà hai người biết khác nhau.
3. Gửi `Tôi ghé tai Vy nói nhỏ “Hủy hẹn ở thư viện.”` Lịch của Vy ghi lại lần hủy. Lịch của Tuấn vẫn giữ giờ ban đầu.

[Engine](../iso_engine/agenda.py) dựng lại lịch từ sự kiện người chơi đã lưu trong tối đa 10.000 tin gần nhất của phiên. Mỗi lần dời hoặc hủy phải khớp duy nhất một lời hẹn đang chờ trong góc nhìn đó. Bộ nhận diện dùng mẫu câu tiếng Việt. Khi thiếu ngày hoặc giờ rõ ràng, hoặc khi đồng hồ không theo ngày, mục lịch không có hạn cụ thể. Đến giờ hay quá giờ chỉ phản ánh đồng hồ trong truyện. Việc NPC tự đến nơi và xử lý hậu quả trễ hẹn thuộc P6.

Gửi `include_agenda: true` cùng `session_id` và `viewer` tới `POST /api/group/memories` để nhận thêm mảng `agenda`. Các client cũ vẫn nhận riêng `memories`. Mỗi mục lịch có lượt và chỉ số sự kiện gốc. Mục thay đổi có thêm `replaces` để lần về lời hẹn trước. Writer nhận tối đa 5 mục, mỗi mục tối đa 320 ký tự nội dung. Giao diện giữ nguyên lời gốc. Phiên cũ không cần đổi schema.

### Chạy thử tìm theo nghĩa trên CPU

Mặc định ứng dụng tìm theo từ khóa. Để thử embedding, chuẩn bị môi trường Python có `numpy`, `onnxruntime` và `tokenizers`. Đặt [tokenizer.json](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2/blob/2c4055b12046f11709e9df2c122e59ffbdc2f900/tokenizer.json) và [model_quantized.onnx](https://huggingface.co/Xenova/paraphrase-multilingual-MiniLM-L12-v2/blob/2c4055b12046f11709e9df2c122e59ffbdc2f900/onnx/model_quantized.onnx) cạnh nhau trong một thư mục riêng. Ví dụ trên PowerShell, trong cửa sổ dùng để chạy bộ đo hoặc khởi động WebUI

```powershell
$env:RPLAB_EMBEDDING_DIR = Join-Path $HOME '.cache/rplab/paraphrase-multilingual-MiniLM-L12-v2'
python -B -m iso_engine.tests.eval_semantic_memory
python -B -m webui.tests.eval_memory_restart
```

Khi bộ đo in ra `"semantic_backend": "active"`, model đã chạy được. Ứng dụng không tự tải model. Khi không cấu hình, thiếu thư viện, không mở được model hoặc suy luận lỗi, truy xuất tiếp tục bằng từ khóa. Để tắt thử nghiệm, bỏ biến môi trường bằng `Remove-Item Env:RPLAB_EMBEDDING_DIR` rồi khởi động lại WebUI. Model và tokenizer nằm ngoài Git.

[Truy xuất](../iso_engine/event_memory.py) giữ thứ tự kết quả từ khóa. Nếu còn chỗ, [MiniLM](../iso_engine/semantic_memory.py) xét tối đa 160 nội dung khác nhau sau khi lọc quyền, trạng thái và chủ đề. Với Writer, những tin đang có trong cửa sổ hội thoại gần cũng đã được loại khỏi phần truy xuất. Mỗi nội dung được cắt ở 128 token. Model chạy trên CPU, mỗi lô tối đa 16 mục. Không lưu vector hay văn bản vào chỉ mục dùng chung. Ký ức quá cũ không trùng từ khóa có thể nằm ngoài 160 mục được xét.

### Kết quả đo

[Bộ đo nhiều đáp án](../iso_engine/tests/eval_semantic_memory.py) có 6 câu hỏi về 3 chủ đề. Mỗi câu có 3 mục đúng, 7 mục gây nhiễu và 110 tin đệm đánh số khác nhau. Lần đầu cộng thẳng điểm tương đồng vào xếp hạng làm số mục đúng trong 5 kết quả đầu giảm từ 14 xuống 9 trên 18. Sau khi giữ nguyên các kết quả từ khóa và chỉ thêm mục khi còn chỗ, kết quả như sau.

| Cấu hình | Mục đúng / 18 | Mục sai | Precision@5 | Recall@5 | Lượt trái quyền có lời riêng |
| --- | --- | --- | --- | --- | --- |
| Từ khóa | 14 | 8 | 46,7% | 77,8% | 0/12 |
| Từ khóa rồi bổ sung bằng MiniLM | 14 | 9 | 46,7% | 77,8% | 0/12 |

Precision@5 chia số mục đúng cho 30 vị trí, kể cả vị trí trống. Vì vậy hai cách tìm có cùng điểm dù cách thứ hai trả thêm một mục sai. Bộ này đã dùng để phát hiện và sửa lỗi xếp hạng.

QA chuẩn bị [5 câu khác](../webui/tests/eval_memory_restart.py) trước khi chạy bản đã chốt. Cả 5 câu đều không còn từ khóa trùng với hai lời riêng cần tìm sau bước chuẩn hóa. Mỗi phiên SQLite tạm có thêm 7 mục gây nhiễu và 110 tin đệm. Một tiến trình Python mới mở lại phiên, tra ký ức của Vy và Tuấn qua endpoint, rồi kiểm tra góc nhìn chung qua engine.

| Tra cứu sau khi mở lại phiên | Mục đúng / 10 | Số mục trả về | Mục sai | Lượt trái quyền có lời riêng |
| --- | --- | --- | --- | --- |
| Từ khóa | 0 | 7 | 7 | 0/10 |
| Từ khóa rồi bổ sung bằng MiniLM | 4 | 13 | 9 | 0/10 |

MiniLM tìm được cả hai lời về nơi cất đồ đi mưa, một lời về cách bình tĩnh lại và một lời về thực phẩm. Câu hỏi về cách học và mã tủ thư vẫn không tìm được mục đúng nào. Sau khi tắt model và khởi động lại, kết quả từ khóa trùng với lần chạy đầu. Với lượng nhiễu hiện tại, embedding vẫn chỉ dùng khi chủ động bật.

Ngày 13/12/2026, 90 test engine, 95 test WebUI và 3 bài kiểm tra Chrome đều đạt. Bộ đo từ khóa trước đây vẫn tìm đúng 20/20 câu và không lộ lời riêng trong 40 lượt thử trái quyền. Trong phiên SQLite tạm sau hơn 100 lượt, Vy thấy lịch đã dời sang 09:00, Tuấn vẫn thấy 08:00. Câu `Tôi đi đến sân trường và hẹn Vy ngày mai.` đưa người chơi đến sân, đồng hồ chỉ tăng 5 phút di chuyển dù Decision đề nghị tua sang hôm sau. Đợt này dùng model embedding thật trên CPU, còn các bước gọi LLM trong hội thoại được giả lập.

## P3 · Niềm tin khi các nguồn kể khác nhau tại `34d4ee8`

Một lời nói có thể đi từ người chơi đến Vy, rồi từ Vy đến Tuấn và từ Tuấn đến Khánh. Mỗi người kể phải từng nhận được đoạn trích trước khi nhắc lại nguyên văn. Khánh thấy Tuấn là người kể cho mình. Engine giữ mốc gốc để tránh tính lời truyền vòng như bằng chứng mới và để xử lý đính chính theo từng người nghe. Các lượt kể vẫn còn trong lịch sử.

Trong **phiên mô phỏng**, mở **Quan hệ & Xưng hô** và tìm đúng chiều, ví dụ **Khánh → Tuấn**. Ô **Mức tin tưởng** nhận số từ 0 đến 100. Để trống để dùng giá trị tác giả đặt, mặc định 50. Thay đổi chỉ áp dụng trong phiên này. Mức thân thiết, cặp xưng hô và khóa quan hệ được giữ nguyên.

Mở **Ký ức nhân vật**, chọn Khánh rồi tìm một chủ đề. Hệ thống tính lại niềm tin từ những lời Khánh đã nhận và mức tin tưởng hiện tại của Khánh. Bản dùng chung cho nhiều nhân vật bỏ qua nhận định cá nhân.

| Tình huống | Điều Khánh thấy trong ký ức |
| --- | --- |
| Một nội dung, chưa có lời đối lập | Niềm tin tạm thời |
| Hai lời trái nhau, độ tin cậy khác nhau | Nghiêng về lời từ nguồn đáng tin hơn và nghi ngờ lời còn lại |
| Hai nguồn ngang nhau, một lời trực tiếp và một lời kể lại | Ưu tiên lời trực tiếp |
| Hai nguồn ngang nhau, cùng loại bằng chứng | Mâu thuẫn chưa phân định |

Ví dụ, Khánh được kể rằng `Nem đang ở trạm xe buýt`, rồi nghe `Nem ở sân trường`. Thay đổi mức tin tưởng có thể khiến Khánh nghiêng về một trong hai nơi. Vị trí thật của Nem và dữ kiện đã xác nhận trong `hard_memory` không thay đổi theo lời kể. Quy tắc hiện nhận câu đơn có dạng `<chủ đề> là <giá trị>` và một số câu nêu nơi ở với tên riêng. Lời kể diễn đạt lại tự do, suy luận về ý định và thay đổi mức tin tưởng tự động vẫn cần phát triển.

### Đo truy xuất sau 100 lượt

[Bộ đo offline](../iso_engine/tests/eval_memory_recall.py) có bốn chủ đề gồm mã, màu áo, tên quán và vị trí. Mỗi lịch sử có một lời riêng cần tìm, sáu mục dễ gây nhầm và 100 tin chung. Mỗi câu hỏi được tính là đạt nếu một trong năm kết quả đầu là sự kiện gốc. Bảng so sánh cùng bộ câu hỏi trước và sau khi bổ sung ưu tiên chủ đề và nhóm từ đồng nghĩa.

| Nhóm câu hỏi | Trước khi chỉnh xếp hạng | Sau khi chỉnh xếp hạng |
| --- | --- | --- |
| Còn từ khóa hoặc cách gọi đã nhận diện | 12/16 | 16/16 |
| Đổi cách diễn đạt, không có từ khóa chính trùng trực tiếp | 0/4 | 4/4 |
| Truy vấn trái quyền có chứa lời riêng | 0/40 | 0/40 |

Sau thay đổi, 20 truy vấn hợp lệ trả tổng cộng 20 kết quả đúng. Bộ đo này cũng được dùng để tinh chỉnh cách tìm kiếm nên chưa phản ánh độ chính xác trên hội thoại mới. Tìm kiếm vẫn chạy cục bộ bằng từ khóa và một số nhóm từ đồng nghĩa. Chưa thử embedding đa ngôn ngữ hay đánh giá giọng văn bằng model thật trong đợt này.

QA kiểm tra độc lập trên SQLite tạm. Với câu hỏi về mã thẻ thư viện, cả 5 kết quả đầu đều thuộc 5 mục cần tìm. Khi đọc một lịch sử mẫu bằng tiến trình Python mới, Tuấn nghiêng về mã `HOA-17` nghe từ Vy (mức tin tưởng 80) và nghi ngờ `HOA-19` nghe từ Khánh (30), dù mức thân thiết với Khánh cao hơn. Chỉ Vy nhận được đính chính riêng `HOA-18`.

Đạt 64 test engine, 90 test WebUI và 3 bài kiểm tra Chrome. Trong [bài kiểm tra truyền tin hai chặng](../webui/tests/test_simulation_turn.py), 100 lượt đệm đều đi qua handler với model giả lập và được ghi vào SQLite. Khi tải lại, Khánh truy xuất được `HOA-17` với nguồn là Tuấn. Ký ức đó không tiết lộ vai trò của Vy trong lần kể trước.

## P3 · Lời kể và đính chính theo người nghe tại `34f6582`

Trong phiên mô phỏng, mở **Trạng thái & Dàn nhân vật → Ký ức nhân vật**. Chọn NPC để xem tối đa 20 mục gần nhất hoặc nhập từ khóa rồi bấm **Tìm**. Mỗi mục ghi người nói, lượt, thời gian và nguồn. Mục cũ vẫn tra được sau khi đính chính. Writer chỉ truy xuất các mục còn hiệu lực ngoài cửa sổ hội thoại gần.

### Thử với Vy, Tuấn và Khánh

1. Đặt Vy và Tuấn cùng chỗ với người chơi. Để Khánh ở nơi khác. Gửi `Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”.` Vy nghe nội dung, Tuấn chỉ thấy cử chỉ.
2. Trong một lượt nói công khai sau đó, nếu Vy kể lại nguyên văn `“Mã là HOA-17”` trước mặt Tuấn, mục của Tuấn ghi nguồn là Vy. Thông tin người chơi đã nói riêng với Vy ở lượt nào vẫn thuộc phạm vi riêng của lần nói đầu.
3. Gửi `Tôi nói nhỏ với Vy “Đính chính: Mã là HOA-18.”` Tìm `mã` theo từng nhân vật. Vy có thể xem lại mã cũ đã được đính chính và mã mới. Tuấn chỉ có lời kể về mã cũ. Khánh chưa nhận được mã nào.

Việc tra cứu đọc lịch sử SQLite của phiên đã lưu qua `POST /api/group/memories`. Server nhận `session_id`, `viewer` và `query` tùy chọn. Mở bảng hoặc tìm kiếm không tạo lượt, không gọi model, không thay đổi lịch sử hay `hard_memory`.

Ngày 13/12/2026, **49 test engine, 86 test WebUI và 3 bài kiểm tra trên Chrome đều đạt**. QA chạy ba lượt trên qua handler cùng model giả lập, tiếp tục 100 lượt bình thường rồi mở lại SQLite tạm bằng tiến trình Python mới. Phiên đạt revision 103 với 206 tin. Prompt của Vy chỉ còn mã mới, Tuấn chỉ nhận mã cũ kèm tên Vy, Khánh không nhận mã nào. Hai chi tiết Writer bịa không có trong kết quả tra cứu hoặc prompt sau khi tải lại. Phiên khác không nhận dữ liệu và yêu cầu tra NPC ngoài dàn nhân vật trả HTTP 400.

Ở mốc này, bộ nhận diện chỉ nối một lần kể lại khi một trích dẫn khớp nguyên văn lời người chơi mà người kể từng nhận. Phần văn xuôi do Writer thêm ngoài trích dẫn không đi vào ký ức được truy xuất. Đính chính dùng mẫu `Đính chính: <chủ đề> là <giá trị>` với cùng chủ đề đã nêu. Lời diễn giải tự do, đổi cách gọi chủ đề hoặc nhiều trích dẫn trong một lượt có thể không được nối.

## Quyền biết và ký ức cá nhân tại `d8dbfaf` · 13/12/2026

Bản mô phỏng bắt đầu dùng **ký ức có nguồn** ở P3. V2 và Writer mặc định vẫn giữ nguyên. Các thay đổi chỉ áp dụng cho phiên mô phỏng.

- **Người đứng gần** có thể thấy cử chỉ nói nhỏ. Người được nói riêng nghe nội dung. Khi nhiều NPC dùng chung góc nhìn, chỉ chi tiết mà tất cả cùng tiếp nhận mới xuất hiện.
- **Khi nhắn từ xa**, phần trạng thái chuyển cho model ẩn vị trí vật lý và người đứng gần. Danh sách nhân vật của thế giới vẫn có thể chứa tên họ. Phiên lưu vẫn giữ đúng vị trí thật. Vì kênh này bỏ qua nhãn địa điểm công cộng, cách xưng hô có thể chuyển sang cặp mặc định hoặc biến thể khi căng thẳng.
- **Khi hỏi lại**, Writer nhận tối đa 20 tin gần nhất theo góc nhìn và tối đa 5 đoạn lời người chơi cũ có từ khóa liên quan. Nguồn là sự kiện đã lưu trong lịch sử SQLite của chính phiên, gồm lượt, thứ tự sự kiện, người nói, giờ và người nhận. Bộ lọc kiểm tra người nhận trước khi xếp hạng. Không cần đổi schema hoặc gọi thêm API.
- **Khi lưu**, lời Writer vẫn ở trong lịch sử của người chứng kiến. Bản mô phỏng giữ nguyên các dữ kiện bền vững (`hard_memory`) cùng danh sách người biết. Bước cập nhật sau lời đáp bỏ qua thao tác thêm, thay thế hay mở rộng quyền biết các dữ kiện này.

Ở mốc này, phạm vi truy xuất gồm lời nói, lời thì thầm và tin nhắn của người chơi. Tìm kiếm dùng từ khóa tiếng Việt có bỏ dấu trong tối đa 10.000 tin gần nhất. Câu hỏi hoàn toàn khác từ ngữ có thể không tìm thấy kết quả.

### Kết quả offline

QA chạy qua handler với model giả lập và SQLite tạm. Sau một lượt nói nhỏ và 100 lượt hội thoại tiếp theo, phiên có 202 tin và revision 101. Một tiến trình Python mới mở lại DB để hỏi Vy về mã. Prompt của Vy có `HOA-17` kèm nguồn lời thì thầm. Hai chi tiết Writer tự thêm về địa điểm và mục đích của mã đều vắng mặt. Prompt nhắn riêng cho Khánh không chứa mã, hai chi tiết đó hay dấu hiệu vị trí hiện tại của người chơi và người đứng gần.

Đã đạt 33 test engine, 82 test WebUI và hai bộ kiểm tra giao diện trên Chrome. Ca hành trình qua nửa đêm bắt đầu lúc 23:58 ngày 13/12, đi ba chặng mất 5, 7 và 8 phút, đến nơi lần lượt lúc 00:03, 00:10 và 00:18 ngày 14/12. Các test kiểm tra nội dung gửi vào model và dữ liệu đã lưu. Chất lượng câu trả lời với model thật và ngân sách request cần được đo lại.

## Mốc API thật tại `4d71e2d` · 13/12/2026

**P0–P2 đã có bản chơi thử theo phiên.** Commit `52def39` bổ sung nhật ký sự kiện, lọc người nhận và lưu lượt vào SQLite. Commit `525e94d` sửa cách nhận diện di chuyển kèm lời thoại và ngăn lời kể tự thay đổi vị trí NPC. V2 vẫn là mặc định.

Đã chạy [kịch bản Bến Nghé bốn lượt với API thật](WORLD_SIMULATOR_LIVE_TEST.md) bằng DeepSeek V4.1 Flash 1017 cho Logic, Microsoft Decision 1 cho Decision và Gemma 4 26B A4B cho Writer. Đây là cấu hình tham chiếu để so sánh các lần chạy sau.

| Chặng | Đã kiểm chứng | Việc cần làm tiếp |
| --- | --- | --- |
| P0 · Hồi quy | 78 test WebUI và 25 test ISO MVP cùng perception đều đạt. | Bổ sung replay dài và so chất lượng bám vai với V2 trên cùng cảnh. |
| P1 · Thời gian và vị trí | Sau bốn lượt và các lần tải lại, Vy vẫn ở trạm, Khánh vẫn ở sân. Gửi lại lượt đầu không phát sinh request hoặc bản ghi mới. | Kiểm thử hành trình nhiều chặng, qua nửa đêm và đồng bộ nhiều tab. |
| P2 · Quyền biết | Vy nhắc đúng `HOA-17`. Cả ba lượt Khánh trả lời đều không chứa mã trong bất kỳ request nào. | Kiểm tra toàn bộ prompt khi nhắn từ xa, kể cả vị trí và người đứng gần. Bổ sung ca người quan sát chỉ thấy hành động. |
| P3 · Ký ức | Vy nhớ nhờ lịch sử ngắn. Chưa có bằng chứng truy xuất được mã từ ký ức dài hạn. | Lưu người nói, nguồn sự kiện và người nhận. Kiểm tra khi sự kiện đã rời cửa sổ hội thoại. |
| P5 · Ngân sách API | Lần chạy cuối dùng 3, 3, 4 và 3 request, tổng 42,81 giây chờ API và 0,001438 USD. | Gộp hai lần gọi Decision, tính cả cập nhật sau lời đáp và kiểm tra trần ba request cho toàn lượt. |

Trong bài thử, Khánh kể đã đứng cùng Vy và Vy tự gán mục đích cho mã. Hai chi tiết thiếu bằng chứng này là cơ sở cho các ca hồi quy về ký ức. Bảng trên ghi kết quả và việc còn mở tại thời điểm chạy API.

## Bản thử trong chat nhóm

Đợt đầu triển khai một phần P0–P2. Chế độ V2 vẫn là mặc định. Bản mô phỏng có ID phiên riêng và giữ bản gốc để so sánh. Chạy `python -B webui/server.py` từ thư mục dự án rồi mở [Chat nhóm](http://127.0.0.1:7861/group). Nếu dùng cấu hình API ở nơi khác, truyền thêm `--env-file` với đường dẫn cục bộ.

### Thử tình huống Bến Nghé

1. Mở **Mẫu ĐH Bến Nghé**, chọn **Tạo bản mô phỏng** và kiểm tra nhãn **Phiên mô phỏng**. Chọn kênh **Trực tiếp**.
2. Gửi `Tôi đi đến trạm xe buýt trước cổng.` Khi đã đến trạm, bật nút tròn cạnh Vy trong danh sách nhân vật để đưa Vy tới đó. Để Khánh ở sân trường.
3. Gửi nguyên một lượt `Tôi ghé tai Vy nói nhỏ “Mã là HOA-17”, rồi đi đến sân trường và chào Khánh.`
4. Mở **Sự kiện trong lượt** dưới tin vừa gửi. Vy nhận lời thì thầm tại trạm. Khánh nhận lời chào ở sân trường. Các sự kiện ghi riêng giờ, địa điểm và người tiếp nhận. Mở lại phiên đã lưu để kiểm tra vị trí và lịch sử.

Người chơi xem được toàn bộ tin của mình. Để thử **Quan sát**, cho Tuấn đứng cùng Vy ở trạm từ trước bước 3. Trong lịch sử gần của Tuấn chỉ có dấu hiệu nói nhỏ và hành động rời đi. Khánh ở sân chỉ thấy lời chào. Mỗi lượt được ghi cùng trạng thái trong một giao dịch SQLite. Khi gửi lại cùng mã yêu cầu cho lượt vừa lưu, server trả lại kết quả đã ghi. Nếu tab khác đã cập nhật phiên, hãy tải lại phiên trước khi tiếp tục.

### Phạm vi thử nghiệm

- Bộ tách câu dùng quy tắc tiếng Việt, ưu tiên câu có một lần di chuyển rõ đích. Đã kiểm tra nhiều chặng ở các lượt liên tiếp qua nửa đêm. Nhiều chặng trong cùng một câu, tín hiệu nghe qua vật cản và chuyển kênh phức tạp còn cần kiểm thử riêng.
- Lịch sử V2 thiếu sự kiện vẫn hiện trên UI. Bộ lọc bỏ qua lời của người khác chưa xác định được người nhận, tóm tắt chung và lorebook ngoài thiếu quyền truy cập. Điều này có thể làm NPC nhớ ít hơn khi chơi tiếp từ bản sao.
- Nút **xoá** ở góc phải mỗi tin của người chơi và NPC. Trong bản mô phỏng, xác nhận để xoá riêng tin đó cùng các sự kiện đi kèm. Khi dựng lại ký ức và lịch hẹn từ lịch sử, ứng dụng bỏ qua tin đã xoá. Các tin phía sau, thời gian, vị trí và quan hệ hiện tại vẫn giữ nguyên. Nếu phiên đã thay đổi ở cửa sổ khác, hãy mở lại phiên trước khi xoá. Trong V2, xoá tin cuối vẫn khôi phục trạng thái trước lượt nếu còn bản lưu.
- **Sửa** cập nhật nội dung tin của người chơi hoặc NPC và phần sự kiện tương ứng, giữ nguyên phạm vi người nghe. Các sự kiện và trạng thái thế giới về sau vẫn được giữ. Với một tin có nhiều sự kiện, chỉ sửa một đoạn có thể xác định rõ mỗi lần.
- **Tạo lại** dùng trạng thái trước lượt và giữ người nói khi tạo lại lời NPC. Nếu có tin phía sau, giao diện yêu cầu xác nhận. Chỉ khi có lời đáp mới và phiên chưa thay đổi thì ứng dụng mới thay câu cũ và bỏ các tin phía sau. Nếu không còn trạng thái trước lượt, ứng dụng báo lỗi và giữ lịch sử.
- Bản mô phỏng vẫn khoá hoàn tác và lệnh ngoài vai. Có thể bật giới hạn ba lần gọi cho từng phiên theo hướng dẫn P5.

Các kiểm tra hồi quy dùng model giả lập và SQLite tạm. Từ thư mục dự án có thể chạy lại bằng các lệnh sau.

```powershell
python -B -m unittest iso_engine.tests.test_mvp_engine iso_engine.tests.test_perception iso_engine.tests.test_event_memory iso_engine.tests.test_agenda iso_engine.tests.test_semantic_memory iso_engine.tests.test_reactions iso_engine.tests.test_request_budget iso_engine.tests.test_turn_logic
python -B -m gate_eval.eval_reactions
python -B -m gate_eval.eval_request_budget
python -B -m gate_eval.eval_background
python -B -m gate_eval.eval_timeline
python -B -m iso_engine.tests.eval_memory_recall
python -B -m iso_engine.tests.eval_semantic_memory
python -B -m unittest discover -s webui/tests
$env:CHROME_BIN = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
node webui/tests/check_group_simulation.mjs
node webui/tests/check_group_sidebar.mjs
node webui/tests/check_character_memories.mjs
node webui/tests/check_player.mjs
```

## Trải nghiệm đích

Nem thì thầm với Vy ở trạm xe buýt, đi sang sân trường rồi gọi Khánh. Vy nghe câu đầu. Khánh nghe câu cuối khi Nem đến nơi. Tuấn nhìn thấy hai người nói chuyện từ xa, có thể nghi ngờ nhưng chưa biết nội dung. Tối đó Vy có thể kể lại cho Tuấn vì một động cơ riêng. Tuấn nhớ nguồn tin là Vy và có thể không tin cô ấy.

Khi mở lại phiên, mọi nhân vật vẫn giữ đúng những gì từng người trải qua. Người chơi nhìn được giờ, vị trí, người hiện diện và phạm vi phát ngôn. Director có thể xem lý do từng NPC phản ứng. God Mode có thể tạo một nhánh khác từ trước cuộc gặp.

## Quyết định thiết kế đề xuất

- Đơn vị mô phỏng là **sự kiện có thứ tự**. Một tin nhắn có thể chứa nhiều lần nói, nhìn, di chuyển hoặc chờ. Mỗi sự kiện có thời điểm, nơi xảy ra và tập người tiếp nhận riêng.
- Engine sở hữu thời gian, vị trí, điều kiện vật lý, quyền biết và giao dịch lưu. Model diễn giải đầu vào, đánh giá lựa chọn và thể hiện nhân vật. Mọi thay đổi có hệ quả đều phải được engine kiểm tra.
- Mặc định lời nói trực tiếp chỉ đến người đủ điều kiện trong cùng địa điểm cụ thể. Cùng tòa nhà chưa đủ. Nghe qua cửa, gọi điện và loa ngoài cần đường truyền riêng được bật rõ ràng.
- Ngân sách đề xuất là **tối đa ba request suy luận bên ngoài cho một lần người chơi bấm gửi hoặc Tiếp tục**, tính cả các NPC trả lời trong lần đó. Mỗi vai trò dùng tối đa một request. Mô phỏng nền, lập chỉ mục và truy xuất chạy nội bộ. Đo cả lần thử lỗi, retry, dịch, gate và tóm tắt phát sinh từ lượt.
- Giữ luồng V2 làm đối chứng trong thời gian phát triển. Bật thử theo phiên. Dữ liệu cũ chỉ được chuyển trên bản sao có thể phục hồi. Mọi thay đổi khác biệt so với V2 phải có ca kiểm thử mô tả hành vi mong muốn.

## Thứ tự triển khai

| Chặng | Người chơi nhận được | Phụ thuộc | Mốc bàn giao |
| --- | --- | --- | --- |
| P0 | Bộ replay và tiêu chí giữ chất lượng bám vai | V2 | Đường cơ sở |
| P1 | Đồng hồ, bản đồ, người có mặt và lịch sử sự kiện nhất quán | P0 | Nền mô phỏng |
| P2 | Mỗi câu có đúng người nghe, người nhìn và người biết | P1 | Bản chơi thử thứ nhất |
| P3 | NPC nhớ chuyện riêng, phân biệt sự thật, lời kể và niềm tin | P2 | Ký ức dài hạn |
| P4 | Mỗi NPC có động cơ, cảm xúc và lựa chọn phản ứng riêng | P3 | Bản chơi thử thứ hai |
| P5 | Một lượt nhóm trong ngân sách ba request | P1–P4 | Pipeline mới |
| P6 | Thế giới tiếp diễn khi người chơi vắng mặt hoặc tua giờ | P5 | Mô phỏng nền |
| P7 | Player, Director, God Mode và nhánh thời gian | P1–P6 | Bản đủ tính năng |
| P8 | So sánh chất lượng, chi phí và khả năng phục hồi | Tất cả | Quyết định phát hành |
| P9 | Chấm ẩn tên câu trả lời V2 và mô phỏng, kiểm tra tiếng Việt và xử lý vòng lặp im lặng | P4–P8 | Bản thử đánh giá chất lượng |

### P0 · Đóng băng mốc đánh giá

- Lấy fixture chat đơn, nhóm và thế giới Bến Nghé. Ghi lại input, state, cấu hình hiệu lực đã loại dữ liệu xác thực, prompt theo role, request thực tế, event SSE và snapshot sau commit. Khóa phiên bản prompt mặc định lẫn override.
- Bổ sung ca tái hiện ba lỗi đã thấy ở V2. Lời riêng xuất hiện trong working history của người vắng mặt. Câu nói trước và sau di chuyển cùng nhận một tập nhân chứng. Nhân vật đang đi có thể được tính là đã ở đích.
- Dùng [báo cáo cleanup](CLEANUP_REPORT.md) làm mốc. 56 test WebUI và 11 test ISO MVP đã đạt ở mốc đó. ISO E2E có 5 failure và 58 error trên 89 ca. Theo dõi riêng nguyên nhân và chỉ đưa phần ISO tái sử dụng vào phạm vi nghiệm thu tương ứng.
- **Đạt khi** chạy lại được cùng một lượt bằng mock trên DB tạm, tái hiện được cả ba lỗi, có số liệu request mỗi lượt và có cách so lại giọng, xưng hô, tính chủ động, hàm ý và nhịp cảnh.

### P1 · Thời gian, không gian và giao dịch lượt

1. Thống nhất dữ liệu tối thiểu giữa backend và UI. Phiên có ID, nhánh và revision. Lượt có ID chống ghi trùng, revision gốc và danh sách sự kiện. Mỗi sự kiện có thứ tự, actor, loại, thời gian, vị trí và nguồn bằng chứng.
2. Chuyển câu người chơi thành chuỗi sự kiện có cấu trúc. Thử trước bằng fixture Logic và cho phép người chơi xem cách engine diễn giải câu mơ hồ trong Director. Kiểm ID, thứ tự và điều kiện di chuyển trước khi áp dụng.
3. Tính thời gian bằng lịch thế giới, thời lượng hoạt động và thời gian di chuyển. Phân biệt dự định, đang đi và đã đến. Trong lúc đi chỉ ghép người đi cùng hoặc ở cùng đoạn đường khi có dữ liệu phù hợp. Áp dụng mỗi khoảng thời gian một lần kể cả khi nhiều NPC cùng phản ứng.
4. Backend kiểm revision và lưu sự kiện, history, state cùng một giao dịch SQLite trước khi xác nhận commit thành công. UI giữ preview tạm thời. Thống nhất lại đường save cũ để tránh hai bên cùng ghi một lượt. Cho phép tải lại kết quả theo ID nếu kết nối đứt sau khi lưu.
5. Sidebar hiển thị giờ, ngày, đường dẫn địa điểm, trạng thái đang di chuyển, người hiện diện và kênh đang dùng.

**Đạt khi** câu hẹn ngày mai không tự tua giờ, hành trình qua nửa đêm đến đúng ngày, hai tab gửi đồng thời không ghi đè nhau, retry không nhân đôi thời gian và reload giữa hành trình vẫn ở đúng trạng thái. Phiên cũ tiếp tục mở được qua luồng V2.

### P2 · Quyền nghe, nhìn và tiếp nhận thông tin

1. Tính riêng người hiện diện, người nghe rõ, người nghe một phần, người nhìn thấy và người được nhắm tới ở thời điểm từng sự kiện. Tách nội dung lời nói khỏi dấu hiệu quan sát được như hành động ghé tai.
2. Hỗ trợ lời thường, thì thầm, độc thoại nội tâm, tin nhắn riêng, nhóm, gọi thoại, loa ngoài, cửa đóng/mở và tình huống đưa màn hình cho người khác xem. Mỗi ngoại lệ phải có điều kiện cụ thể. Trường hợp thiếu dữ liệu dùng phạm vi hẹp.
3. Lọc lịch sử, câu nhắc cuối, summary, hard memory, lore riêng, kết quả RAG và dữ liệu chuyển cho model theo góc nhìn. Gắn phạm vi cho cả bản tóm tắt dẫn xuất. Lịch sử cũ thiếu nhân chứng được đánh dấu chưa rõ, tránh tự chia sẻ cho toàn bộ NPC.
4. Sidebar cho người chơi xem phạm vi nghe dự kiến theo kênh, tránh tiết lộ NPC ẩn. Director có bảng kiểm từng sự kiện, người nhận và lý do. Cho phép đối chiếu nội dung thực sự đến từng NPC.
5. Ở chế độ toàn cảnh, chỉ gửi dữ kiện chung được phép dùng và các ý định biểu đạt đã lọc. Khi chia sẻ prompt có thể làm lộ bí mật, chọn một góc nhìn cho lượt đó. Cảnh nhiều người có bí mật riêng được xử lý theo quy tắc ở P5.

**Đạt khi** cùng một câu có thể được Vy nghe rõ, Tuấn chỉ thấy cử chỉ và Khánh hoàn toàn không biết. Chuỗi nói → đi → nói tạo hai danh sách người nghe riêng. Chuỗi ký tự đánh dấu bí mật xuất hiện **0 lần** trong mọi payload diễn vai trái quyền, kể cả sau tóm tắt, đổi cảnh, replay và tải phiên. Đây là bản chơi thử đầu tiên.

### P3 · Database, ký ức cá nhân và RAG

- Phân biệt sự kiện thực tế, điều NPC quan sát, điều được kể lại, niềm tin và dự định. Ghi nguồn sự kiện, người kể, thời điểm, mức tin cậy, người được biết và quan hệ thay thế hoặc đính chính giữa các ký ức.
- Dùng SQLite lưu lịch sử và snapshot. Bổ sung tìm kiếm từ khóa, sau đó thử embedding đa ngôn ngữ chạy local. Lọc quyền theo phiên, nhánh, NPC và thời điểm trước khi xếp hạng. Cân nhắc độ liên quan, độ gần, tầm quan trọng cảm xúc và nguồn tin. Giới hạn số mục và token cho mỗi góc nhìn.
- Ký ức làm việc, sự kiện, facts, cảm xúc, quan hệ và bí mật có vòng đời riêng. Lời hẹn có giờ đi vào lịch sự kiện. Dữ liệu gốc vẫn tra được khi tóm tắt hoặc xây lại chỉ mục.
- Bổ sung màn hình kiểm tra NPC biết gì, nghe từ ai, đang tin gì và vì sao ký ức được gọi lại. Giữ lý do ngắn có bằng chứng.

**Đạt khi** một lời nói dối có thể đổi niềm tin của Khánh mà vị trí thật của Nem vẫn đúng. Ký ức riêng chỉ lan truyền qua sự kiện hợp lệ. Sau 100 lượt và một lần restart, truy xuất được ký ức đã cài bằng câu hỏi diễn đạt khác. Mất chỉ mục vector vẫn chơi được bằng truy xuất từ khóa. Đo số ký ức đúng trong 5 kết quả đầu và số lần lộ dữ kiện.

### P4 · Tâm lý và điều phối nhiều NPC

- Phân biệt tính cách ổn định, cảm xúc tức thời, mục tiêu đang theo đuổi và quan hệ có hướng. Thử các chiều thiện cảm, tin tưởng, tôn trọng, oán giận, sợ hãi và hấp dẫn. Chỉ kích hoạt chiều có tác dụng rõ trên hành vi. Giữ thiết lập quan hệ do tác giả khóa và lớp tương thích với `level/tag`.
- Từ dữ liệu từng NPC được phép biết, engine tạo vài lựa chọn khả thi như trả lời, né tránh, hỏi lại, quan sát, nói với NPC khác, rời đi hoặc im lặng. Decision đánh giá trên các dấu hiệu ngắn gọn. Engine xét người được gọi, lượt còn nợ, mức khẩn cấp, sự im lặng, ý định và giới hạn lặp.
- Cho phép một người hỏi NPC khác, người thứ ba chen vào có lý do hoặc cả phòng im lặng. Quyết định có thể sinh cử chỉ thay vì lời thoại. Writer nhận hồ sơ, mẫu giọng, xưng hô, tâm trạng, ý định, hàm ý và ký ức liên quan.
- Chỉ cập nhật quan hệ dựa trên hành động có bằng chứng. Kiểm độ bền cảm xúc qua nhiều lượt và ranh giới riêng tư/công khai.

**Đạt khi** hai NPC có mục tiêu trái ngược phản ứng khác nhau trước cùng sự kiện, một NPC có thể quý nhưng chưa tin người chơi, NPC ngoài phạm vi không phản ứng với bí mật, và người chơi im lặng vẫn có thể dẫn tới hội thoại NPC–NPC hợp lý. Việc gọi tên không tự dịch chuyển NPC.

### P5 · Ba request cho một lượt chơi

| Thứ tự | Nhiệm vụ | Đầu ra và giới hạn |
| --- | --- | --- |
| 1. Logic | Hiểu lời người chơi, phân tách hành động, đối tượng, kênh và thời gian | Danh sách sự kiện có thứ tự, dẫn chứng và điểm chưa chắc. Engine xác minh và mô phỏng tạm. |
| Nội bộ | Tính người tiếp nhận, truy xuất ký ức, lập danh sách lựa chọn | Loại người không đủ điều kiện. Dữ liệu riêng được rút thành tín hiệu cần thiết trước khi gom câu hỏi. |
| 2. Decision | Chấm các lựa chọn hợp lệ trong một request | Điểm và lựa chọn theo ID. Engine xử lý hòa điểm, mâu thuẫn, ý định và thứ tự phát ngôn. |
| 3. Writer | Viết một phản ứng hoặc một cảnh nhiều người | Nội dung theo speaker và mã hành động được duyệt. Giữ chất giọng và khoảng trống sáng tạo trong giới hạn sự kiện. |
| Nội bộ | Kiểm định, lưu và phát commit | Kiểm ID, phạm vi biết, giới hạn thay đổi, dữ kiện có bằng chứng, revision và ngân sách. |

- Một request chung đưa toàn bộ nội dung trong đó cho cùng model. Giới hạn dữ liệu ngay trước khi gửi. Với cảnh có thông tin bất đối xứng, engine chỉ truyền cue không chứa bí mật cho góc nhìn chung. Nếu chi tiết riêng là bắt buộc, ưu tiên một speaker, lưu phản ứng còn nợ cho lượt Tiếp tục.
- Tránh chạy lại cả pipeline cho từng NPC. Chỉ gộp những phản ứng có thể lập kế hoạch từ thông tin đã biết. Nếu câu của NPC thứ hai phụ thuộc chi tiết mới do Writer vừa tạo, để sự kiện đó dẫn sang lượt sau.
- Gate bằng model, viết lại, dịch riêng và summary qua API có thể vượt ngân sách. Ở chế độ ba request, dùng kiểm tra nội bộ và tóm tắt cục bộ. Với Logic hỏng, giữ nguyên các thay đổi mơ hồ. Với Decision hỏng, dùng rule chọn người nói hợp lệ. Với Writer lỗi hoặc từ chối, giữ input và snapshot để người chơi chọn thử lại hoặc chuyển cảnh. Ghi nhận lần thử vào số liệu chi phí.
- Hỗ trợ cấu hình nội dung trưởng thành giữa người lớn theo phạm vi provider. Đánh giá từ chối nhầm trên cảnh tình cảm, xung đột và hội thoại hợp lệ. Phân biệt lỗi kỹ thuật, output sai định dạng và từ chối nội dung trong giao diện.
- Thử DeepSeek V4.1 Flash, GLM-5.3 Flash, Qwen4 35B A3B cho Logic. Thử Microsoft Decision, Jev 1.13/1.14, Gemini Decision và GPT-6 Luna Decisions trên cùng bộ câu hỏi. So Gemma 4 26B A4B với 31B và Writer V2 bằng đánh giá ẩn tên. Kiểm model ID, khả năng nhận schema và provider đang khả dụng tại thời điểm chạy.

**Đạt khi** bộ đếm tại lớp gửi request xác nhận tối đa 3 lần gọi bên ngoài cho từng thao tác, kể cả ca lỗi. Có số liệu thời gian tới chữ đầu, thời gian hoàn thành, token, chi phí và tỷ lệ thành công. Writer không tự tạo thay đổi lâu dài ngoài sự kiện được kiểm tra. So lại chất lượng bám vai trước khi chuyển mặc định.

### P6 · Thế giới vận hành ngoài cảnh

- Lịch sinh hoạt cá nhân, giờ hẹn, thời gian di chuyển, vị trí dự kiến, nhiệm vụ đang làm và tác động của việc trễ hẹn. Dùng đồng hồ trong truyện. Mặc định thế giới tiến lên theo lượt hoặc khi tua thời gian.
- Hàng đợi theo thời điểm xử lý sự kiện đến hạn. Khi tua nhiều giờ, xử lý các mốc có ý nghĩa theo thứ tự. Mô phỏng đơn giản với NPC ở xa và chi tiết hơn khi có liên quan đến người chơi.
- NPC có thể gặp nhau, trao đổi thông tin, đổi kế hoạch và tạo hậu quả ngoài màn hình. Lưu sự kiện và nguồn tin. Người chơi khám phá qua quan sát, lời kể hoặc tin nhắn sau đó.
- Chống chạy trùng khi mở lại phiên, đặt giới hạn chuỗi phản ứng và bảo đảm công việc nền thuộc đúng nhánh. Dùng rule cục bộ cho hoạt động nền tự động.

**Đạt khi** tua từ 8 giờ đến 11 giờ cho kết quả nhất quán với chạy từng mốc bằng cùng dữ liệu và seed. NPC không ở hai nơi cùng lúc. Lời hẹn chạy đúng một lần. Tin đồn có đường truyền kiểm tra được và NPC vắng mặt không tự biết sự kiện.

### P7 · Quyền điều khiển và timeline

| Chế độ | Khả năng |
| --- | --- |
| Player | Điều khiển bản thân, chọn hành động, kênh và âm lượng, quan sát những gì nhân vật được phép thấy. |
| Director | Xem timeline, người chứng kiến, ký ức và động cơ, chọn người phản ứng, nhịp cảnh, điều phối ra vào, tua thời gian, xem trước tác động và soi prompt theo góc nhìn. |
| God Mode | Chỉnh giờ, địa điểm, nhân vật, quan hệ, cảm xúc, facts, ký ức và lịch. Dịch chuyển, tạo checkpoint, hoàn tác, quay lại và tạo nhánh độc lập. |

- Phân biệt hành động trong truyện và thao tác quản trị. Khi can thiệp có thể chọn ai nhận biết thay đổi. Việc xem bí mật hoặc nhập lệnh OOC không đưa bí mật vào lịch sử roleplay.
- Các chỉnh sửa lớn có preview, diff và checkpoint. Khi rẽ nhánh, cô lập sự kiện, ký ức, cache, chỉ mục và tác vụ đang chờ. Luôn hiển thị rõ chế độ và nhánh hiện tại.

**Đạt khi** quay lại trước một lần tiết lộ, tạo nhánh mới và chơi tiếp mà cả hai nhánh vẫn giữ đúng tri thức, lịch hẹn và quan hệ của mình. Director xem được nguồn quyết định. Player không nhận dữ liệu quản trị ẩn trong payload.

### P8 · Đánh giá và phát hành

- Mỗi chặng chạy regression cho chat đơn, nhóm, NPC–NPC, động cơ trái ngược, im lặng, thay đổi cảnh, cảm xúc và quan hệ nhiều lượt, recall, provider lỗi và save/load/resume. Dùng SQLite tạm và mock trước, sau đó mới đánh giá model thật trên fixture riêng.
- So cùng bộ cảnh tiếng Việt giữa V2 và pipeline mới. Đề xuất ít nhất 30 cảnh, mỗi cấu hình chạy 3 lần, có cảnh kéo dài 100 lượt. Chấm ẩn tên về giọng riêng, xưng hô, hàm ý, tính chủ động, nhịp, mạch truyện và độ lặp. Ghi riêng kết quả lỗi kiến thức, từ chối nhầm, chi phí và độ trễ p50/p95.
- Điều kiện bắt buộc trên bộ nghiệm thu gồm 0 lần đưa dữ kiện trái quyền vào prompt cá nhân, 0 lần commit trùng, 0 trường hợp mất phiên khi chuyển đổi và 0 lượt vượt ngân sách trong chế độ ba request. Chỉ chuyển mặc định khi đối chiếu bám vai với V2 đạt yêu cầu. Nếu thiếu dữ liệu hoặc chất lượng giảm, giữ chế độ thử nghiệm và nêu ca lỗi.
- Mở theo phiên mới trước, tiếp theo là bản sao phiên cũ tự nguyện chuyển đổi. Có kiểm tra phục hồi trước khi áp dụng rộng hơn. Ghi rõ phiên bản schema, model, provider và prompt của lần đánh giá.

### P9 · Đối chiếu câu trả lời

Lưu phản ứng, kiểm tra quyền biết và nhịp hội thoại ở cả hai chế độ ngân sách. Phân biệt im lặng hợp vai, lỗi chọn người và lỗi Writer. Tách chi phí của lần thử khỏi số liệu mô phỏng. Tiếp tục chơi thử các cảnh còn lại và chấm độc lập trước khi đổi mặc định.

## Tổ chức thực hiện

Agent chính chốt schema, quyền sở hữu state và tiêu chí nghiệm thu trước mỗi chặng. `webui_dev` phụ trách giao diện, endpoint, pipeline WebUI và test đi kèm. `engine_dev` phụ trách phần engine độc lập và persistence thuộc phạm vi ISO khi được chọn tái sử dụng. Xem xét cơ chế nghe trong `iso_engine/engine.py` và checkpoint trước khi quyết định dùng chung. `qa` kiểm tra độc lập bằng dữ liệu tạm, đối chiếu lỗi với baseline. Mỗi tệp chỉ có một người sửa trong cùng đợt.

**Kế hoạch chơi thử** hoàn thành các phần mô phỏng nền, điều khiển thời gian và đánh giá trước khi tổ chức một đợt chơi thử chung. Dùng [cảnh Bến Nghé](WORLD_SIMULATOR_LIVE_TEST.md) để so giọng, hàm ý, xưng hô, nhịp hội thoại NPC–NPC, khả năng giữ bí mật và độ bền cảm xúc với V2. Giữ Writer mặc định cho tới khi có kết quả từ model thật.

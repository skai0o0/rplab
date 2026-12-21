# Những vấn đề còn làm gián đoạn cuộc chơi (18/12/2026)

Ghi chú nội bộ, viết sau khi deploy `cc6f96d`. **Cập nhật 20/12/2026:** mục 1, 2, 3, 4 và phần câu cửa miệng của mục 8 đã sửa và deploy (`8056813`). **Cập nhật 21/12/2026:** mục 7, 9, 10, 11 (`7de93bf`) và mục 12 (`f0689d5`) đã sửa và deploy.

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
| 7 | Chơi dài thì chuyện cũ mờ dần | Nhân vật quên chi tiết cũ, trả lời lạc đề | Đo | **Đã sửa** (deploy 21/12) |
| 8 | Câu cửa miệng và phản ứng nền lặp lại | Văn đoán trước được, tụt cảm xúc | Đo | Câu cửa miệng: **đã sửa**; phản ứng nền: chưa |
| 9 | Kịch bản nhiều bước chạy mù sau bước đầu | Bước sau mâu thuẫn với câu vừa viết, nhân vật bị dời chỗ dù văn giữ ở lại | Đo | **Đã sửa** (deploy 21/12) |
| 10 | Nhân vật không chốt lập trường trước khi viết | Quá chiều người chơi, hoặc tự bẻ hướng mà engine không biết | Đo | **Đã sửa** (deploy 21/12) |
| 11 | Đạo diễn chỉ đọc 4 tin cuối | Quên chuyện dở, lời hứa, căng thẳng từ trước | Đọc code | **Đã sửa** (deploy 21/12) |
| 12 | Nút Tiếp diễn chỉ ra một tin, hay lạc sang người khác | Một người nói rồi đứng im; người ngoài cuộc hoặc chuyện nền chen vào; nhân vật quay sang hỏi người chơi | Đo | **Đã sửa** (deploy 21/12) |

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

### 7. Chuyện cũ mờ dần và trả lời lạc đề
**Trước khi sửa:** Writer đọc nguyên văn 6–14 tin gần nhất. Trong 18 prompt thật dựng lại từ hai phiên, hội thoại chỉ chiếm 10% prompt; phần còn lại là hồ sơ, luật và dữ kiện. Đại cương chỉ giữ 417 ký tự cuối nên mất phần đầu truyện.

**Nguyên nhân tìm được** (314 lượt trên bản live):
- Đạo diễn cấm nói đúng người vừa được hỏi (Gemma 26B chọn bước "chỉ hành động" ở 45% lượt thoại, DeepSeek 6%). Luôn xảy ra khi Logic chọn bước đó.
- Bấm "Tiếp diễn" khi tin cuối là của chính nhân vật: prompt bảo nhân vật đáp lại tin của chính mình. Lần nào cũng vậy (24 lượt).
- Câu "có người bấm điện thoại" của người đứng cạnh lấp cửa sổ hội thoại, có lúc chiếm 7/8 chỗ, có lúc thành tin cần đáp.
- Đoạn mở đầu truyện không bao giờ tới Writer. Dữ kiện lúc mở đầu được kể như đang xảy ra.
- Giờ mở đầu bị đọc sai chỗ (`pack["clock"]` thay vì `pack["clock"]["start"]`).

**Đã sửa:** cửa sổ theo dung lượng (8.000–16.000 ký tự, tối thiểu 24 tin); tóm tắt theo từng cuộc trò chuyện; đại cương giữ phần đầu và phần mới nhất; không còn khoảng trống giữa tóm tắt và nguyên văn (có test). Dữ kiện mở đầu được ghi tuổi; điểm số thành lời; luật chỉ xuất hiện trong cảnh cần tới. Test: `tests/v4/test_character_context.py`.

**Còn lại:** người chơi gõ cửa một nơi khác thì sự kiện vẫn ghi ở nơi người chơi đang đứng, nên người trong phòng không nghe thấy.

### 8. Lặp câu cửa miệng và phản ứng nền
Đếm trên 13 câu trả lời của Ánh với prompt cũ, mỗi câu từ một lượt thử riêng:
- "Ý là" xuất hiện ở 12/13 câu, "hiểu hông" ở 9/13.
- Cả 13 câu đều có dòng phản ứng của người xung quanh; 10/13 dòng là Kim Ngân gật đầu hoặc mỉm cười.

Prompt mới, đủ 14 câu: câu cửa miệng chưa cải thiện (13/14 và 10/14). Ngân gật đầu hoặc mỉm cười còn 6/14, nhưng mẫu quá nhỏ để kết luận.

- **Nguyên nhân của câu cửa miệng (có bằng chứng):** "Ý là…" và "Hiểu hông?" nằm ở hai chỗ trong phần nhân vật của prompt: danh sách từ nối của lời nói trực tiếp, và danh sách câu cửa miệng "dùng thỉnh thoảng". Các tin cũ trong lịch sử cũng đầy hai cụm này. Trong phần suy luận, model nhắc "Ý là" ở 38/39 lượt, có lượt tự đánh dấu như một mục phải có. Khối [TRÁNH LẶP] có sẵn không chặn được, vì nó chỉ đếm cặp từ lặp trong phần hành động và cố ý bỏ qua lời thoại (`_repetition_guard` trong `compiler.py`).
- **Phản ứng nền:** được yêu cầu ở gần như mọi lượt có người đứng cạnh. Đây mới là nghi ngờ, chưa kiểm chứng.
- **Đã sửa câu cửa miệng:** engine tự đếm. Cụm nào trong thẻ nhân vật đã xuất hiện ở 2 tin gần nhất của người nói thì lượt này bị cất khỏi danh sách "dùng thỉnh thoảng" và bị nêu tên trong [TRÁNH LẶP]. Prompt thật của 7 cảnh thử đều đã cất đúng cụm. **Chưa đo được bằng model thật:** tài khoản model thử nghiệm hết hạn mức chi tiêu tháng (20/12).
- **Còn lại:** phản ứng nền; chỉ nên xin khi có lý do.

## Nhóm D: đạo diễn và nhân vật

### 9. Kịch bản nhiều bước chạy mù
**Trước khi sửa:** đạo diễn lên cả chuỗi bước trước khi ai nói. Mỗi bước sau chỉ chuyển sang bước kế, không đọc lại câu vừa viết. Bước có "rồi đi tới X" thì engine luôn dời nhân vật sang X, dù văn giữ họ ở lại. Trên live: 95 lượt có kịch bản, 31 lượt có từ 2 bước. Trong 5 kịch bản có bước sau thật sự làm việc gì đó, 3 cái hỏng: gọi điện thừa sau khi đã nhắn, nhân vật bị dời phòng dù văn giữ ở lại, lời hứa của người thứ hai bị bỏ lửng.

**Đã sửa** (`director.after_step`, `exit_step`): sau mỗi bước, các bước còn lại được chạy lại với thế giới lúc đó, như lúc lên kịch bản.
- Ai nghe câu vừa viết thì biết tin.
- Ai không đồng ý (xem mục 10) thì không còn bước nào trong kịch bản đó. Bước của người chỉ biết tin qua họ cũng bị bỏ.
- Đã nhắn hay gọi cho ai trong câu vừa viết thì bước gọi lại bị bỏ, và người kia đáp bằng đúng cách vừa được liên lạc.
- Văn có tả cảnh mà không có động tác rời đi thì nhân vật ở lại. Câu chỉ có lời nói thì vẫn theo kế hoạch.

Kèm theo: engine hiển thị tên hai chữ cuối ("Minh Hiển") nhưng trước đây không nhận ra tên đó, nên "Nhắn cho Minh Hiển:" bị coi là nhắn cho người chơi. Giờ đã nhận.

**Còn lại:** lời hứa tự nguyện của người không có bước (Trâm nói sẽ đi gọi, kịch bản không cho Trâm đi) chưa được xếp thành bước.

### 10. Chốt lập trường trước khi viết
**Trước khi sửa:** Decision call chỉ chọn cảm xúc (10 loại). Trên 285 lượt thật, cảm xúc mềm (ấm áp, trêu chọc, bối rối) chiếm 79%, chưa lần nào là tổn thương hay thù địch. Đồng ý hay từ chối do Writer tự quyết, engine không biết.

**Đã sửa** (`appraisal.POSITION_POOL`): người được nói tới, hoặc bước kịch bản đang đáp ai đó, chốt thêm một lập trường trong cùng Decision call, không thêm lượt gọi: đồng ý, ra điều kiện, lưỡng lự, từ chối, làm theo ý mình, hoặc không có gì để chốt. Engine dùng nó để cắt kịch bản (mục 9). Không có câu trả lời, hoặc câu trả lời không chắc, thì Writer tự quyết như trước.

Writer nhận lập trường ở dòng gần cuối prompt, ngay sau tin cần đáp, trước dòng nhắc cuối cùng. Đo trên Gemma 26B tự host, cùng một lượt thật, lập trường "từ chối":
- Dòng đặt trong khối [TÂM LÝ & QUAN HỆ]: 0/3 lần từ chối, nhân vật vẫn nhận lời.
- Dòng đặt ở cuối: 2/3 lần từ chối, lần còn lại hoãn.

**Còn lại:** nếu Writer viết ngược lập trường đã chốt thì engine chưa phát hiện. Khi đó engine có thể bỏ các bước sau dù văn đã nhận lời. Lỗi này nghiêng về phía an toàn: bỏ việc, không bịa thêm việc.

### 11. Trí nhớ của đạo diễn
**Trước khi sửa:** lệnh gọi Logic/đạo diễn đọc 4 tin cuối, cắt còn 300–700 ký tự, không có tóm tắt.

**Đã sửa** (`stage1_logic`): đạo diễn đọc 8 tin cuối, cộng mọi tin chưa có tóm tắt (tối đa 24 tin, tin cũ cắt 150 ký tự), cộng `story_so_far`: tóm tắt những gì người chơi đã chứng kiến (tối đa 2.000 ký tự). Không tin nào rơi vào khoảng giữa tóm tắt và hội thoại (có test). Đạo diễn vẫn chỉ thấy những gì người chơi thấy.

Đo trên Gemma 26B tự host, lượt 101 của phiên dài:
- Payload tăng từ 9.400 lên 12.100 ký tự.
- Mỗi lệnh gọi mất 17–24 giây, ngang payload cũ: độ nhiễu lớn hơn mọi chênh lệch đo được.

Cùng lúc tìm ra một lỗi có sẵn: kiểu `actor` trong spec cho phép `'user'`, nên đạo diễn đôi khi xếp bước cho chính người chơi. Engine bỏ bước đó, và mất luôn kịch bản.
- Trên live, lỗi này xảy ra 8/103 lượt.
- Với payload mới, lượt 101 gặp 2/3 lần.

Giờ `actor` của bước và của world event là `NpcId`, không bao giờ là `'user'`. Đo lại: 3/3 lần đúng.

Test: `tests/v4/test_script_followup.py`.

### 12. Nút Tiếp diễn
**Trước khi sửa:** bấm Tiếp diễn được tính như thêm một lượt nối của câu cuối người chơi gõ. Trên live 14–21/12, 56/58 lần bấm chỉ ra đúng một tin. Có bốn nguyên nhân, lần nào bấm trong cùng tình huống cũng gặp, không phải ngẫu nhiên:
- Ngân sách chuỗi đếm từ câu cuối người chơi gõ. Đã có hai người đáp câu đó thì mọi lần bấm sau chỉ còn một tin (27/58 lần dừng vì hết ngân sách).
- Lượt chỉ được chuyền khi tin gọi đúng tên một người chưa nói kể từ câu đó. A rồi B rồi lại A là không thể. Tin nói riêng, hay tin chỉ có hành động, không bao giờ chuyền lượt.
- Khi bấm, engine ưu tiên người chưa nói kể từ câu của người chơi, thường là người ngoài cuộc. Có "mầm sự kiện" nền nào thì mầm đầu tiên được ép làm người nói. Trong phiên được báo lỗi, cả 4 lần bấm sau khi giao việc đều do mầm nền dẫn.
- Writer được dặn phản ứng với hành động của người chơi, dù người chơi không làm gì.

**Đã sửa** (`rplab/pipeline/thread.py`): bấm Tiếp diễn nghĩa là người chơi im lặng xem, mạch vừa diễn ra đi tiếp.
- Mạch gồm những người đã nói kể từ câu cuối của người chơi, và những người được câu đó hay các tin sau nhắc tới. Chỉ tính người còn ở đó, hoặc đang nhắn tin hay gọi điện trong mạch. Khi camera đang cắt sang chỗ khác thì chỉ tính người ở chỗ đó.
- Người chơi vừa nói với ai mà người đó chưa đáp thì người đó đáp trước. "Tạm biệt mọi người" tính là nói với mọi người.
- Sau đó, người vừa được gọi hay được hướng tới sẽ đáp. Không có ai như vậy thì người nói trước đó đáp lại, nên A và B qua lại được. Nếu vẫn không có thì người vừa nói làm tiếp việc đang dở, cùng người liên quan tới việc đó.
- Mỗi lần bấm có ngân sách riêng, đếm từ lúc bấm: `chain_max` lượt nối, mặc định 2, tức 3 tin. Lần bấm sau bắt đầu đúng chỗ lần trước dừng.
- Kịch bản đạo diễn còn bước đang chờ thì bấm Tiếp diễn chạy bước đó, như nút "Chạy tiếp".
- Mầm sự kiện nền chỉ chạy khi không có mạch nào.
- Writer nhận dòng `writer.flow_silent` thay cho dòng dặn phản ứng với người chơi: người chơi đang im lặng xem, đừng quay sang hỏi, mời hay chờ người chơi, đừng mở chuyện mới. Câu cũ của người chơi được ghi là đã có người đáp.
- Tạo lại một tin của mạch thì chạy lại đúng bước của tin đó.

Đo trên Gemma 26B tự host, Writer thật, engine mới:
- Phiên được báo lỗi, chạy từ trạng thái trước lần bấm đầu tiên: 2 lần bấm ra 6 tin, luân phiên đúng hai người trong mạch, làm đúng việc được giao. 4 nhân vật còn lại không chen vào, không ai quay sang hỏi người chơi. Trên live, cùng chỗ đó là 4 lần bấm, mỗi lần 1 tin, đều do mầm nền dẫn.
- Giao một việc mới trong phòng có người ngoài cuộc: 2 lần bấm ra 6 tin giữa hai người được giao, người ngoài cuộc không nói. Mỗi tin mất 8–21 giây.

Test: `tests/v4/test_continue_thread.py`. Tắt phần sửa thì 9 trong 10 test hỏng.

## Đã sửa trong bản vừa deploy
Bản f0689d5 (21/12): mục 12.
- Bấm Tiếp diễn thì mạch vừa diễn ra đi tiếp: mỗi lần bấm là một nhịp tối đa 3 tin giữa những người trong mạch, không có người ngoài cuộc hay mầm sự kiện nền chen vào.

Bản 7de93bf (21/12): mục 7, 9, 10 và 11.
- Context của Writer theo dung lượng, có đoạn mở đầu truyện.
- Kịch bản được kiểm lại sau mỗi bước.
- Nhân vật chốt lập trường trước khi viết.
- Đạo diễn đọc tới phần chưa tóm tắt, cộng tóm tắt những gì người chơi đã chứng kiến.

Bản trước đó:
- Trạng thái cơ thể đặt bằng God Mode trước đây không tới Writer (tay bó bột vẫn cầm bút viết, 2/2 lần). Giờ đã tới.
- Thời gian vừa trôi qua và giờ hẹn giờ có trong prompt; lịch hẹn không còn bị gán nhầm cho người nghe được.

## Đã kiểm tra, không phải lỗi của bản live
- "Hiển đâu rồi?" trả lời sai: bản live tự bỏ dữ kiện mở đầu đã cũ ở mỗi lượt (`expire_stale_memory`). Phép thử của tôi bỏ qua bước này nên mới thấy lỗi.

## Thứ tự đề xuất
1. Đọc số liệu trên VPS để biết lượt hỏng bao nhiêu, vì lỗi gì, pha nào chậm nhất.
2. Mục 5, rồi 6, dựa trên số liệu đó.
3. Phản ứng nền ở mục 8: cần bạn đọc thử văn trước khi chốt.

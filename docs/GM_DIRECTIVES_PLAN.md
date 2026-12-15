# Gamemaster: chuỗi chỉ thị — kế hoạch brainstorm

Trạng thái: **ý tưởng, chưa làm**. File này để nghĩ dài hạn, chốt dần từng câu hỏi ở mục 6.

## 0. Nguyên tắc (chốt 15/12/2026)

**Engine trước, AI trám sau.** Mọi yếu tố của thế giới được định nghĩa trong ngân hàng định lượng theo ý người làm game, kèm luật mà engine tự thi hành. Engine tự xử lý được bằng luật, tra cứu hay RAG thì không gọi AI. AI chỉ làm hai việc:

1. **Chọn nhãn** từ danh sách engine đưa ra, khi ngôn ngữ tự nhiên quá mơ hồ để luật tự bắt (Logic).
2. **Viết chữ** từ những gì engine đã quyết (Writer).

AI không tự đặt ra trạng thái, con số hay hệ quả nào. Cái gì AI đang tự quyết mà định nghĩa được thành luật thì chuyển về ngân hàng.

### Một mục trong ngân hàng nên có gì

Bản thống nhất, áp cho mọi ngân hàng cũ và mới:

```ts
interface BankEntry {
  id: string;            // 'suồng_sã_trêu'
  label: string;         // tên hiển thị cho người chơi
  description: string;   // định nghĩa: dùng cho embedding và cho Logic hiểu
  cues?: string[];       // dấu hiệu bắt bằng luật, không cần AI ("ê ku", "mày", "ông nội")
  effects?: Effect[];    // engine tự thi hành: +phút, đổi vị trí, ±thân thiết, đổi kênh…
  writer_hint?: string;  // một dòng cho Writer khi nhãn này được chọn
  tags?: string[];
}
```

Có `cues` khớp chắc chắn thì engine tự gán nhãn, khỏi hỏi AI. Không khớp hoặc khớp mơ hồ thì mới đưa danh sách ứng viên cho Logic chọn.

### Ngân hàng hiện có trong `rplab/domains/pools.py`

Các ngân hàng này đã đi đúng hướng: phần lớn đã có trường luật.

| Ngân hàng | Số mục | Trường luật đã có | Ai đang quyết |
|---|---|---|---|
| `INTERACTION_STATE_POOL` (kênh) | 15 | sticky, channel, reception_scope, entry_cues/exit_cues, observer_cue | Logic chọn, engine thi hành |
| `ACTION_DURATION_POOL` (thời lượng) | 15 | min/max/default phút, interruptible | Logic chọn nhóm và con số |
| `RESPONDER_TRIGGER_POOL` | 9 | max_responders, allows_chain, cues | Logic chọn |
| `RESPONDER_ROLE_POOL` | 8 | base_weight, chain_weight, decision_threshold | Logic gán vai, engine tính trọng số |
| `SPATIAL_TRANSITION_POOL` | 7 | changes_location, presence_mode | Logic |
| `BARRIER_POOL` (vách, cửa) | 5 | acoustic_pass, visual_pass | Engine hoàn toàn |
| `MOOD_POOL`, `REACTION_GOALS` | 6 / 6 | chỉ có id, chưa có định nghĩa và luật | Decision |
| *(chưa có)* động từ, giọng, ý định | — | — | Writer tự đoán từ câu gốc |

Việc của bạn: viết lại định nghĩa và luật cho từng mục theo ý mình. Việc của code: thống nhất về `BankEntry`, cho engine đọc `cues` và `effects`, và chỉ hỏi AI ở phần còn trống.

## 1. Ý tưởng gốc

Người chơi gõ tự nhiên, Gamemaster dịch ra một chuỗi chỉ thị có cấu trúc, engine và Writer chạy theo chuỗi đó.

```
Người chơi : Tôi đi đến quầy bếp nướng / Ánh: Ê ku, mới ngủ dậy hả?
Gamemaster : Nem ▸ đi_tới(quầy_bếp_nướng)
             Nem ▸ nói(@Ánh · giọng=suồng_sã_trêu · ý=hỏi_han[vừa_ngủ_dậy?])
             Ánh ◂ cần đáp: bị trêu, bị hỏi trực tiếp
Engine     : dời vị trí, +2 phút, Ánh là người nhận chính
Writer     : viết lượt của Ánh bám theo chuỗi trên
```

Đây cũng là mục đích ban đầu của **ngân hàng định lượng**: một bộ từ vựng có kiểm soát (động từ, giọng, ý định…) để model chọn thay vì tự diễn đạt tự do.

## 2. Hiện trạng (12/2026)

| Đã có | Còn thiếu |
|---|---|
| Logic (DeepSeek 1214) trả JSON `Stage1Result`: kênh, người nhận, vai trò, di chuyển, thời lượng, claims, plans, câu hỏi tiếp diễn | Lớp **động từ**: chỉ di chuyển được ghi lại; đưa, chạm, trêu, hỏi… thì không |
| 3 ngân hàng: kênh (15), thời lượng (15), kiểu người được gọi (9), chọn bằng embedding | **Giọng điệu** và **ý định** của người chơi |
| Decision chấm từng NPC có muốn phản ứng không | Bản phân tích nằm sâu trong Debug, người chơi không đọc nhanh được |
| Quote và cảm xúc 5 bậc để sửa hướng *sau* khi Writer viết | Không có cách sửa hướng *trước* khi Writer viết |

## 3. Bản phác (giai đoạn 1)

- **Ba ngân hàng mới**:
  - Động từ, khoảng 40: `đi_tới`, `đưa`, `chạm`, `kéo`, `nói`, `nhắn`, `nhìn`, `rời_đi`…
  - Giọng, khoảng 15: `suồng_sã_trêu`, `lạnh`, `dỗ_dành`, `gắt`, `thì_thầm`…
  - Ý định, khoảng 12: `hỏi_han`, `rủ`, `trêu`, `xin_lỗi`, `ra_lệnh`, `tán_tỉnh`…

  Embedding chọn vài lựa chọn gần nhất cho Logic, giống 3 ngân hàng hiện có.
- **Logic trả thêm `acts`**: `[{actor, verb, target, tone, intent, arg, segments}]`. Vẫn một lần gọi, khoảng +100 token ra.
- **Dòng GM** dựng từ `acts`:
  - Writer nhận ở Zone 4, thay cho phần mô tả bằng văn xuôi.
  - Người chơi thấy dòng chữ xám dưới tin của mình (bật tắt được).
- **Đo**: thêm khoảng 15 câu vào `rplab/pipeline/logic_eval.py`, mỗi câu có đáp án động từ, giọng và ý định.

## 4. Các giai đoạn sau (chưa chắc làm)

1. **Sửa dòng GM trước khi Writer chạy.** Lượt dừng lại, người chơi chỉnh `gắt` thành `trêu` rồi mới cho chạy tiếp. Chỉ nên là chế độ bật khi cần.
2. **Chiều ngược lại: NPC cũng có dòng GM.** Decision chọn phản ứng của NPC từ ngân hàng (`trêu_lại`, `cãi`, `lờ`, `bỏ_đi`…), Writer chỉ việc diễn. Cách này kiểm soát được tính chiều chuộng của Gemma.
3. **Cú pháp gõ tắt cho người chơi.** Gõ thẳng `/đi bếp nướng` hoặc `@Ánh trêu: mới ngủ dậy hả` để bỏ qua bước đoán.
4. **Dòng GM làm bộ nhớ.** Lưu `acts` thay cho văn xuôi để tóm tắt, tìm ký ức và theo dõi vị trí chính xác hơn. Có thể đây là cách sửa tận gốc chuyện theo dõi vị trí kém.
5. **Hệ quả theo động từ.** `đưa(áo_mưa → Hiển)` thì đổi người giữ đồ vật. `chạm` thì tăng độ thân thiết hoặc va chạm tuỳ quan hệ.

## 5. Rủi ro

- **Writer viết máy móc** nếu bám dòng GM quá sát. Cần dặn rõ đây là khung, không phải chữ để chép.
- **Ngân hàng quá hẹp** sẽ ép hành động lạ vào nhãn sai. Cần một lối thoát `khác(mô tả ngắn)`.
- **Ngân hàng quá rộng** thì embedding chọn sai và Logic bối rối. Bài học từ lần thử 390 tin mẫu: thêm dữ liệu không tự động tốt hơn, phải đo bằng eval.
- **Ý định là thứ dễ đoán sai nhất**, vì cùng một câu có thể là trêu hoặc gây sự. Nên cho Logic đánh dấu độ chắc, và khi không chắc thì để Writer tự hiểu.

## 6. Câu hỏi để bạn chốt

0. **Viết lại ngân hàng theo ý bạn**: bạn muốn bắt đầu từ ngân hàng nào? Gợi ý: tâm trạng và mục tiêu phản ứng, vì hiện chúng chỉ có id trần. Hoặc bắt đầu bằng ba ngân hàng mới.
1. Dòng GM chủ yếu để **bạn đọc và kiểm soát**, hay chủ yếu để **Writer bám theo**? Hay cả hai?
2. Bạn muốn **sửa trước** khi Writer chạy (chậm hơn, kiểm soát hơn), hay chỉ cần **thấy** rồi dùng quote và cảm xúc để sửa sau?
3. NPC có cần dòng GM riêng (giai đoạn 4.2) không, hay chỉ người chơi?
4. Có muốn cú pháp gõ tắt (4.3), hay luôn gõ tự nhiên?
5. Giọng và ý định: bộ nhãn nào bạn thật sự quan tâm? Ví dụ cảnh H cần nhãn riêng, cảnh nhóm cần `cà_khịa`, `bênh`, `đứng_ngoài`… Liệt kê nháp càng sát cách bạn chơi càng tốt.
6. Bao nhiêu chi phí và độ trễ thêm là chấp nhận được cho mỗi lượt?

## 7. Ghi chú

Thêm ý mới vào đây bất cứ lúc nào: ví dụ các tình huống Writer hiểu sai mà dòng GM lẽ ra đã cứu được.

- 15/12/2026: đã xây **Logic kiêm đạo diễn** (`rplab/pipeline/director.py`). Nó gần với giai đoạn 4.2 ở trên: Logic viết kịch bản nhiều nhịp (ai, ở đâu, kênh nào, đi đâu sau đó), mỗi nhịp có một dòng ý đồ (`note`) cho Writer, nhưng ý đồ vẫn là chữ tự do, chưa phải nhãn từ ngân hàng giọng/ý định. Khi bạn định nghĩa xong ngân hàng giọng và ý định, `Beat.note` là chỗ thay bằng nhãn.


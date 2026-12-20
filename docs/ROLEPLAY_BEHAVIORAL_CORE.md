# Behavioral core của RP Lab V2

Phạm vi là pipeline WebUI ở `0762e82`. Chat đơn dùng cùng vòng đời lượt với chat nhóm sau khi chuyển card thành world một NPC. Tiêu chí dưới đây dựa trên code, fixture có sẵn và phép đo offline được ghi trong [CLEANUP_REPORT.md](CLEANUP_REPORT.md).

## Cơ chế và dữ liệu quyết định hành vi

| Hành vi | Engine, prompt và runtime data liên quan | Bất biến khi tích hợp |
| --- | --- | --- |
| Tính cách, giọng nói và xưng hô | `group._build_char_profile` đưa core, speech và module đang kích hoạt từ char-v2 vào Zone 4. `rpformat.resolve_pronouns` lấy một cặp xưng hô cho mỗi cạnh quan hệ có hướng; ngoại lệ duy nhất là cặp `private` khi không ai khác nghe thấy. `writer.stay_in_character`, `writer.tail_character` và các nhánh scene/narrator đặt giới hạn cho lượt. Judge có bộ dò lệch xưng hô và hướng dẫn sửa. | Giữ hồ sơ riêng của từng người nói, thứ tự ưu tiên xưng hô và scope public/private đã khóa. |
| Cảm xúc, nội tâm, hàm ý | Profile và `state_text` mang mood, tình huống, tension và scene vibe vào Writer. `group.update_state` và `turn_state.apply_character_updates` dùng evidence diễn ra trong văn bản hiện tại. `server._InlineThoughtSplitter` và provider adapter tách thought khỏi nội dung hiển thị. | Tách thought của model khỏi lịch sử roleplay chính. Chỉ cập nhật đặc điểm động khi đúng ID và có evidence hợp lệ. Khả năng thể hiện nội tâm trong văn xuôi phụ thuộc model và sự phối hợp giữa profile, stage directions và lịch sử. |
| Chủ động, chọn speaker và NPC-to-NPC | `group.direct`, `resolve_addressees`, `co_located_npcs`, `recent_chain_speakers`, turn source và scene mode xét người được gọi, hiện diện, kênh và hàng đợi `owed`. Phần hậu xử lý chọn `next_speaker`. UI gửi turn nguồn `npc_chain`. Scene mode đưa nhiều profile vào một lượt. | Giữ thứ tự người được gọi, loại trừ người ngoài kênh, tránh lặp NPC đã nói trong cùng chuỗi và tôn trọng turn source. Người dùng im lặng hoặc không gọi tên có thể dẫn tới NPC đủ điều kiện, narrator hoặc scene tùy state và quyết định. |
| Phản ứng theo bối cảnh, đổi cảnh và nhịp | `group.direct` kết hợp sensor `director.*` và rule cục bộ về di chuyển, giờ, người ở ngoài cửa, gọi thoại/nhắn tin. `apply_pre_render_updates` chốt tình huống trước khi ráp prompt. `update_state` kiểm tra hậu quả NPC sau Writer. `writer.channel_*`, `writer.flow_*` và scene vibe điều chỉnh cue theo kênh và nhịp. | Phân biệt kế hoạch/lời nhắc với hành động đã diễn ra. Di chuyển của NPC có thể cập nhật NPC tương ứng. Chuỗi phản ứng và câu đáp ngắn không tự cộng giờ như một hành động thực sự. |
| Quan hệ dài hơi | `rpformat.bootstrap_session` và `sync_legacy_state` dựng hoặc bổ sung graph với cạnh có hướng. `turn_state.relationship_checks` phát sinh câu hỏi theo từng cặp. `apply_relationship_shifts` nhận đáp án đạt ngưỡng trên cạnh đủ điều kiện. | Bảo toàn cạnh do tác giả cung cấp hoặc khóa, giới hạn cấp độ và giữ dữ liệu đã lưu. Cạnh A → B có thể khác B → A. |
| Ranh giới kiến thức và recall | Lượt có `channel_type` và `witnesses`. `group._filter_hard_memory` chọn facts theo phạm vi biết, relevance và trạng thái tiết lộ. `writer.witness_boundary` nêu lượt mà speaker không chứng kiến. `turn_state.validated_memory` đối chiếu evidence và ID trước khi ghi fact mới. | Giữ nhân chứng từ lúc commit. Một fact ẩn có quy tắc tiết lộ riêng. Phần lịch sử làm việc và lời nhắc nhân chứng phối hợp với bộ lọc facts, nên việc model tôn trọng tri thức vẫn cần kiểm tra bằng đầu ra thật. |
| Mạch truyện qua nhiều lượt | `summary_due`, `summary_range`, `summary_messages`, `arc_merge_messages` và `apply_scene_summary` xử lý working history, recent scenes và story arc. `server._spawn_async_summary` quản lý job theo session, merge ở lượt sau khi còn phù hợp. | Giữ `summarized_upto`, phần hội thoại nguyên văn chưa tóm tắt, phân vai và nhãn kênh. Lỗi Writer hoặc state phải giữ snapshot đã commit và job tóm tắt chưa áp dụng. |
| Chất lượng đầu ra và provider | `turn_writer.render_turn` chọn Writer, gate, pass sửa và Translator. Fallback Writer có kiểm tra stream rỗng, lỗi và refusal. `judge.judge` dùng tiêu chí nạp từ registry khi bật gate. | Bảo toàn model route, payload, thứ tự Writer/gate/translation, và điều kiện fallback. Khi fallback stream, UI cần event reset trước khi nhận nội dung thay thế. |

Điểm lần mã gồm [group.py](../webui/group.py), [rpformat.py](../webui/rpformat.py), [turn_state.py](../webui/turn_state.py), [turn_writer.py](../webui/turn_writer.py), [judge.py](../webui/judge.py) và [server.py](../webui/server.py).

## Context và thứ tự message

| Vị trí | Runtime assembly hiện hành |
| --- | --- |
| Zone 1, `system` | Quy tắc lõi `writer.core_rules`, luật và văn phong world, persona người chơi, roster một dòng, constant lore. |
| Zone 2, nối trước Zone 3 trong `user` | `story_arc` rồi `recent_scenes`. |
| Zone 3, cùng message `user` | Opening khi lịch sử chưa tóm tắt, rồi lịch sử roleplay từ `summarized_upto`, có speaker, turn ID và dấu kênh. |
| Zone 4, message `user` cuối | Profile active speaker → lore động → stage directions và witnesses → bảng kiểm, văn phong → tránh lặp → snapshot state → trang phục, cơ thể → hard memory → ký ức → mạch truyện → góc nhìn → việc đang nợ → chỉ đạo đạo diễn → tín hiệu người chơi → xưng hô → tin cần đáp lại → `writer.final_cue`. |

`turn_pipeline.compile_turn` gọi `lore.activate` trước khi dựng ba message trên. Lorebook ngoài có hỗ trợ recursion, giới hạn quét mặc định 4 và ngân sách mặc định 6000, cùng cấu hình whole words. Builder lấy bốn lượt working history gần để quét cue, xếp hạng lore động theo kênh, speaker và vị trí, dùng lore được thừa hưởng theo cây địa điểm và lọc trùng với profile. Lore động trong Zone 4 có giới hạn 8 mục và ngưỡng 4.200 ký tự. Bộ lọc hard memory chọn tối đa 8 fact. Khi working history đạt 16 lượt, summary lấy 8 lượt cũ nhất. Khi đổi địa điểm hoặc ngày và đã có ít nhất 4 lượt, summary có thể lấy phần cảnh trước. `translator.apply_pivot_instruction` can thiệp có điều kiện sau khi ráp. Adapter Gemini chuyển system instruction và role sang payload tương ứng, còn adapter OpenAI nhận danh sách role/content.

Giữ thứ tự, role, vị trí interpolation, ngân sách, cách lọc history, ranh giới prompt prefix và điều kiện chọn nhánh trong các lần tích hợp. `prompts.py` nạp bản mặc định và override theo key. Prompt Studio xuất toàn bộ registry, gồm cả bảy tiêu chí `judge.*` truy cập động. Các nhóm `director.*`, `post_render.*`, `translator.*` và `commands.*` còn được dựng ngoài context Writer cho các giai đoạn riêng.

## Phạm vi kết luận

- Engine deterministic có thể kiểm tra qua câu hỏi Decision, routing, state, payload và event commit khi thay provider bằng fixture. Các lần kiểm này xác nhận cơ chế đã chạy trong các scenario được ghi ở báo cáo.
- Character data quyết định danh tính, giọng, module, quan hệ và facts ban đầu. World data cung cấp địa điểm, luật, roster, lore và opening. Cùng một code có thể tạo hành vi khác khi đổi hai nhóm dữ liệu này hoặc đổi prompt override.
- Nhận định về độ tự nhiên, giọng nhất quán qua nhiều cảnh và khả năng model giữ bí mật là giả thuyết cần kiểm tra bằng nhiều lần chạy với model thật. Token, temperature, reasoning, provider adapter và chất lượng model có thể ảnh hưởng những kết quả này.

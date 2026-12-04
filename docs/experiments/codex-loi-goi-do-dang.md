# Những lời gọi không có giá của Codex: chúng là gì và tốn bao nhiêu

Trong [thí nghiệm harness](harness-qua-aisdk.md), 25/163 lời gọi của Luna qua Codex không có giá trong sổ của gateway. Báo cáo đó
đoán rằng luồng của chúng bị cắt trước `response.completed`, và ước tính phần tiền còn thiếu. Lần này gateway ghi thêm cách mỗi
luồng kết thúc, và tiền thật được đo bằng mức tăng usage của khoá OpenRouter trước và sau mỗi lần chạy.

Số liệu: [`codex-unfinished/results.json`](codex-unfinished/results.json). Bộ chạy: `tests/experiments/codex_unfinished.py`.
Model `openai/gpt-6-luna`, host `openai/flex`, effort `low`, Codex 0.174.0.

## Gateway ghi gì thêm

Mỗi lời gọi stream trong sổ có thêm hai trường:
- `stream_end`: `complete` khi sự kiện đóng đã đến (`message_stop`, `[DONE]`, một `finish_reason`, `response.completed`,
  `response.failed`, `response.incomplete` hoặc `error`); `upstream_closed` khi upstream ngắt trước đó; `harness_closed` khi
  harness ngắt trước (gateway đóng luôn kết nối lên upstream để nó thôi sinh tiếp); `upstream_error` khi đọc từ upstream lỗi.
- `last_event`: tên của sự kiện cuối cùng, không bao giờ là nội dung.

`aisdk gateway report` có thêm cột `unfinished` (theo host và theo phiên). Dòng tổng chỉ nhắc đến chúng khi có ít nhất một luồng
bị cắt.

## Kết quả

**1. Chạy lần lượt từng lần: không có lời gọi nào dở dang hay thiếu giá.**

| Harness | Commit | Lời gọi | Thời gian | Sổ | Khoá | Chênh |
|---|---|---|---|---|---|---|
| Codex | `789f9f0` | 24 | 290 s | $0,00607 | $0,00425 | −$0,00183 |
| Codex | `45424ec` | 13 | 122 s | $0,00402 | $0,00353 | −$0,00049 |
| Codex | `9ecc934` | 17 | 194 s | $0,00540 | $0,00586 | +$0,00047 |
| Claude Code | `789f9f0` | 58 | 664 s | $0,01923 | $0,01963 | +$0,00040 |

- Cả 4 lần đạt. 112 lời gọi trả lời đều kết thúc `complete` và đều có giá. Mọi lời gọi của Codex lên đúng `tier:flex`.
- Lần đối chứng qua Claude Code còn 3 lời gọi bị từ chối (400, "deferred tools"), như trong thí nghiệm trước.
- Từng lần một, số của khoá lệch số của sổ tới ±$0,0018. Usage của khoá cập nhật chậm và không đều, nên tiền của một lần chạy có
  khi rơi sang lần sau.
- Cộng cả 4 lần: khoá $0,03327, sổ $0,03473. Khoá thấp hơn sổ **4%**. Sổ không đếm thiếu.

**2. Chạy 8 lần Codex cùng lúc, như thí nghiệm trước: lời gọi không có giá xuất hiện lại.**
- 6/73 lời gọi không có giá, đều thuộc cùng một lần chạy (`9ecc934`).
- Cả 6 đều có host `tier:auto`, kết thúc `complete` (có `[DONE]`), 0 token vào, 0 token ra, mỗi lời gọi dưới 1 giây.
- Codex gửi lại sau 0,9; 2,0; 3,2; 5,1; 8,9 giây, rồi bỏ cuộc. Lần chạy đó dừng sau 9,7 giây và không đạt.
- 7 lần còn lại chạy hoàn toàn trên `tier:flex` và đều đạt.
- Khoá bị tính **$0,01969**, sổ ghi **$0,01969**: lệch $0,00000003.

## Kết luận

- **Lời gọi không có giá không phải luồng bị cắt.** Đó là lời từ chối trả về trong một luồng 200: luồng rỗng, có `service_tier` là
  `auto`, đóng đúng cách. Nhiều khả năng tier flex không nhận thêm lời gọi lúc tải cao; chỉ thấy chúng khi chạy nhiều phiên cùng lúc.
- **Chúng không tốn tiền.** Khoá bị tính đúng bằng tổng trong sổ. Vì vậy con số $0,0381 của Luna qua Codex trong thí nghiệm trước
  là con số thật, không phải mức tối thiểu. Mức "rẻ hơn 58%" giữ nguyên; ước tính $0,0450 (rẻ hơn 51%) là thừa.
- **Cái giá thật là một lần chạy hỏng.** Khi flex từ chối liên tục, Codex bỏ cuộc sau vài giây. Ở thí nghiệm trước, những lần chạy
  có lời gọi bị từ chối vẫn đạt nhờ các lần gửi lại sau đó thành công; lần này một lần chạy hết lượt gửi lại trước khi được phục vụ.
- **Sổ của gateway đáng tin để tính tiền.** Cộng nhiều lần chạy, nó khớp với khoá trong vòng 4%; trong một lô chạy cùng lúc, khớp
  gần như tuyệt đối. Đo từng lần chạy bằng usage của khoá thì nhiễu hơn đo bằng sổ.

## Khuyến nghị

1. **Chạy Luna flex nhiều phiên cùng lúc thì đặt số lần gửi lại của Codex cao hơn**, hoặc cho route một host dự phòng không phải
   flex, chấp nhận trả giá thường cho những lời gọi đó.
2. **Gateway nên ghi rõ lời gọi bị từ chối kiểu này** (luồng 200, 0 token, `tier:auto`) thành một loại riêng trong sổ và báo cáo,
   thay vì để lẫn vào "không có giá".
3. **`last_event` nên giữ thêm sự kiện có tên trước `[DONE]`**, vì OpenRouter đóng mọi luồng Responses bằng `[DONE]`, nên tên đó
   hiện không cho biết luồng đã mang sự kiện gì.

## Giới hạn

- 4 lần chạy lần lượt và một lô 8 lần. Đủ để biết lời gọi không có giá là gì, không đủ để đo tỉ lệ bị từ chối theo mức tải.
- Không thấy được nội dung lời từ chối: gateway không lưu nội dung của luồng, và Codex không ghi lý do ra stderr.
- Usage của khoá là của cả khoá. Trong lúc đo không có gì khác dùng khoá này.

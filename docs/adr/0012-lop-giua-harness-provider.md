# ADR 0012: AIsdk là lớp giữa harness và nhà cung cấp model

Trạng thái: đã chấp nhận. Ngày: 04/12/2026.

## Bối cảnh

Người dùng AIsdk không chỉ viết agent bằng AIsdk. Họ còn chạy những harness có sẵn: Claude Code, Codex của OpenAI, DeepSeek
Harness (dsh), opencode… Mỗi harness nói một kiểu API, và mặc định gọi thẳng nhà cung cấp của nó. Nếu mỗi harness phải có plugin
riêng, hay mỗi phép đo phải đọc đầu ra riêng của từng harness, thì AIsdk bị khoá vào từng harness, và việc thêm một harness mới là
viết lại từ đầu.

## Quyết định

**Gateway của AIsdk đứng giữa: harness → AIsdk → nhà cung cấp.**
- Harness chỉ cần trỏ base URL vào gateway và đọc khoá từ một biến môi trường.
- Gateway làm phần còn lại, như nhau cho mọi harness:
  - ghim host theo route;
  - thêm các trường của route, ví dụ `reasoning.effort`;
  - gửi khoá cache;
  - thêm dấu cache khi họ model cần;
  - ghi mỗi lời gọi vào sổ, gồm token, phần đọc cache, phần chưa cache, chi phí, host, agent và phiên;
  - dừng harness bằng lỗi 402 khi hết ngân sách.

**Ba kiểu API được xử lý đầy đủ:**

| Kiểu API | Đường dẫn | Harness | Ghim host và trường của route | Khoá cache | Dấu cache | Host đọc từ |
|---|---|---|---|---|---|---|
| Anthropic Messages | `/v1/messages` | Claude Code | có | có | có, khi họ model cần | `provider` |
| OpenAI Chat Completions | `/v1/chat/completions` | dsh, opencode | có | có | có, khi họ model cần | `provider` |
| OpenAI Responses | `/v1/responses` | Codex | có | có, trừ khi request tự có | không, model tự cache | `provider`, không có thì `service_tier` |

**Số đo lấy từ sổ của gateway, không lấy từ harness.**
- Mỗi lời gọi đều đi qua gateway, nên lượt, tổng prefill, phần chưa cache, token ra và chi phí được đo cùng một cách cho mọi
  harness.
- `aisdk gateway report --by session` gom các lời gọi thành từng lần chạy.

**Không plugin, không sửa harness.** Cấu hình mẫu cho từng harness nằm trong README. Khoá thật không bao giờ nằm trong cấu hình
của harness: harness gửi một giá trị giữ chỗ, và khoá thật do gateway (`key_env`) hoặc proxy của môi trường thêm vào.

## Thêm một harness mới

1. Xem harness nói kiểu API nào. Nếu là một trong ba kiểu trên, chỉ cần trỏ base URL của nó vào gateway và đặt biến khoá.
2. Nếu là kiểu API mới, gateway cần thêm ba chỗ:
   - `wire_of`: nhận ra đường dẫn;
   - `rewrite`: route, khoá cache, dấu cache;
   - `AnswerReader`: usage, chi phí, host.

   Không phần nào khác phải đổi.
3. Để đo, thêm một mô tả vào `tests/experiments/harnesses.py`: lệnh chạy, tệp cấu hình, biến môi trường. Phần chấm và phần đo dùng
   chung.

## Kết quả đo

Chi tiết trong [báo cáo](../experiments/harness-qua-aisdk.md):
- 44 lần chạy: 4 nhánh trên 11 commit. Theo chấm công bằng, mỗi nhánh đạt 11/11.
- Luna qua Codex rẻ hơn **58%** và nhanh hơn **39%** so với qua Claude Code, chủ yếu vì Codex gửi ít hơn 2,4 lần token prefill.
- DeepSeek qua dsh và qua Claude Code gần như ngang nhau: rẻ hơn 4%.

## Đánh đổi

- **Gateway là một tiến trình riêng.** Nó chỉ nghe ở `127.0.0.1`, trừ khi cấu hình cho phép khác.
- **OpenRouter không nêu host trong Responses API.** Gateway ghi `service_tier` (ví dụ `tier:flex`) thay cho host, nên với OpenAI
  thì biết được tier, không biết máy chủ cụ thể.
- **Lời gọi Responses kết thúc mà không có `response.completed` thì không có usage**, nên sổ ghi chi phí thiếu. Trong thí nghiệm là
  25/163 lời gọi của Codex. Sổ cần ghi những lời gọi này kèm lý do. Đây là việc tiếp theo, chưa làm.
- **Sandbox của harness là việc của harness.** Ví dụ Codex chặn mạng, kể cả `127.0.0.1`, trừ khi bật `network_access`. Gateway
  không can thiệp vào đó.

## Giới hạn

- Chưa hỗ trợ kiểu Gemini API (`google-generative-ai`) mà dsh cũng có.
- Mới đo ba harness. opencode nói kiểu Chat nên đã đi qua được, nhưng chưa có số đo riêng.

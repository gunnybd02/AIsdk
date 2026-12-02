# ADR 0005: Adapter OpenRouter và lần chạy thật đầu tiên

Trạng thái: đã chấp nhận (lát 5). Ngày: 02/12/2026.

## Bối cảnh

Bốn lát đầu chỉ chạy với model giả. Lát 5 cho SDK nói chuyện với một model thật lần đầu, qua OpenRouter (API tương thích
OpenAI), và ghi lại điều đã thấy. Hai điều về OpenRouter quyết định thiết kế: nó **định tuyến một model sang nhiều nhà cung cấp**
(host), và prompt cache **nằm trên từng host**; model có suy luận trả `reasoning_details` mà lượt sau phải **gửi lại y nguyên**.

## Quyết định

**1. Một adapter cho mọi API tương thích OpenAI.** `adapters/openai_compat.py` (`OpenAICompatProvider`) nói Chat Completions
bằng `urllib` (dùng lại `Transport` của adapter Anthropic, không thêm thư viện). Preset `openrouter` và `openai` nằm trong
registry. Model giữ dấu gạch chéo của nó: `openrouter/deepseek/deepseek-v4.1-flash-1017`.

**2. Ghim host là tuỳ chọn có tên, không phải phép màu.** `provider_options.openrouter` nhận `only`, `order`, `ignore`,
`allow_fallbacks`, `sort`..., được gửi thành đối tượng `provider` của OpenRouter; `reasoning` (true hoặc một đối tượng) và `body`
(trường thêm). Tuỳ chọn sai tên là `ConfigError` nêu danh sách đúng, không bỏ qua lặng lẽ. Tuỳ chọn cho nhà cung cấp mà không
model nào dùng cũng là lỗi. **Khoá không bao giờ nằm trong cấu hình**: `api_key` trong `provider_options` bị từ chối; khoá chỉ
lấy từ `OPENROUTER_API_KEY` hoặc `OPENROUTERKEY1`.

**3. Mỗi câu trả lời ghi host đã phục vụ.** `ModelResponse.extra["served_by"]` (OpenRouter trả tên ở trường `provider`) được vòng
lặp chép vào tin nhắn trợ lý, nên một lần đổi host giữa chừng nhìn thấy được trong tin nhắn, phiên và checkpoint.

**4. `reasoning_details` quay vòng nguyên vẹn.** Hợp đồng thêm `extra` (từ điển mở, mặc định rỗng) vào `Message` và `ModelResponse`.
Adapter đặt `reasoning_details` vào `extra`; `core/loop.py` chép `extra` của câu trả lời sang tin nhắn trợ lý; lượt sau adapter gửi
đúng danh sách đó lại. Vì là một phần của tin nhắn, nó cũng đi theo phiên và checkpoint của lát 3 và 4. SDK không bao giờ đọc `extra`.
Khi stream, các mảnh của một chi tiết (cùng `type` và `index`) được nối lại; chỉ có test thật cho dạng không stream.

**5. Usage và chi phí lấy từ OpenRouter.** `usage.cost` thành `Usage.cost_usd` (không có giá trong cấu hình vẫn biết chi phí),
`cached_tokens` thành `cache_read_tokens`, `cache_write_tokens` được đọc nếu có. Trường lạ bị bỏ qua. Một lỗi nằm trong thân trả lời
200 (host hỏng giữa stream) thành lỗi đúng loại thay vì một câu trả lời rỗng.

**6. Công cụ giả và test thật nằm riêng.** `testkit/mock_tools.py` có `read_file`, `write_file`, `edit_file`, `list_dir`, `grep`,
`bash` (chỉ `echo`, `cat`, `ls`, `pwd`, `wc -l`; cấm `;`, `|`, `&`, `>`, `$`...), `calculator`, `get_weather` trên một hệ tệp trong bộ
nhớ, đường dẫn không thoát khỏi workspace. `tests/live` chỉ chạy khi `AISDK_LIVE=1`; mặc định bị bỏ qua nên CI và `pytest` thường vẫn offline.

## Hợp đồng

Chỉ **thêm**: `Message.extra`, `ModelResponse.extra`, `AgentConfig.provider_options`. Vì `ModelRequest`, `StreamChunk` và `Session` chứa
`Message` hoặc `ModelResponse`, lược đồ của chúng cũng đổi; ghim băm của các kiểu đó được thay bằng kiểm "chỉ thêm" (mọi trường cũ còn,
không trường bắt buộc mới) trong `test_contract_slice5.py`, các kiểu còn lại vẫn ghim băm.

## Kết quả chạy thật (ngày 02/12/2026)

Model `deepseek/deepseek-v4.1-flash-1017`, 18 ca trong `tests/live`, khoá do proxy của môi trường gắn vào. **Tất cả đạt**; tổng chi phí
dưới một xu. Điều đáng ghi:

| Ca | Thấy gì |
|---|---|
| Hỏi đáp đơn | Sail Research phục vụ, 38 vào / 14 ra token, $0,000004; `cost` có trong usage. |
| Vòng lặp công cụ | `get_weather` chạy thật, 2 bước, $0,000035. |
| Việc kiểu lập trình | Model tự `read_file`, `edit_file`, `bash cat`, 4 bước; tệp sửa đúng, tệp khác không đụng. |
| Công cụ lỗi | Đọc tệp không có, model đọc lỗi, `list_dir`, rồi đọc đúng tệp và trả lời 42. |
| Chính sách `deny` | Model thật bị chặn `write_file`, đọc lý do và nói lại; không tệp nào được ghi. |
| Tạm dừng và `resume` | `ask` làm lần chạy dừng ở `paused`; một agent mới `resume` với "duyệt" thì tệp được ghi, 3 bước; với "từ chối" thì model báo không ghi được. |
| Phiên | "Tôi tên Ana, thích trà xanh" được nhớ ở lần chạy sau. |
| Tóm tắt | 22 tin nhắn, gửi đi còn sau khi bỏ 16 tin: 971 xuống 255 token ước lượng, bản tóm tắt 29 token, model vẫn trả đúng `word0`; phiên lưu vẫn đủ 22. |
| Lỗi | Ghim host không tồn tại: `InvalidRequestError ... 404 No allowed providers`; model sai: `400 not a valid model ID`; cả hai thành `stop="error"`, không ném. |

**Prompt cache theo host** (cùng một prompt dài 5305 token, hỏi hai lần):

| Host | Lần 1 | Lần 2 |
|---|---|---|
| Sail Research (ghim) | 0 cache, $0,000111 | **5120 token đọc từ cache, $0,000015** |
| DeepInfra (ghim) | 0 cache, $0,000526 | **5248 token đọc từ cache, $0,000028** |
| Không ghim, 3 lần liền | DeepInfra: 5248 cache | DeepInfra: 5248 cache, rồi **lần 3 nhảy sang InferenceNet: 0 cache** |

Nghĩa là: lần hai rẻ hơn khoảng 7 đến 19 lần khi ở lại cùng host, và một lần nhảy host làm mất hết. Đó là lý do ghim host nằm trong
cấu hình và `served_by` nằm trong mọi tin nhắn. `reasoning_details` có mặt ở cả hai host ghim và được gửi lại nguyên (test so từng phần tử).

## Đánh đổi và tạm thời ở lát 5

- Ghim host làm mất khả năng dự phòng: host đó sập thì lần chạy lỗi (`allow_fallbacks=False`). Dùng `fallback` ở mức model nếu cần.
- Prompt ngắn không có cache (ca suy luận hai lượt: `cache_read_tokens = 0`); cache chỉ đáng khi prefix đủ dài, tuỳ host.
- Không có `cache_control` rõ ràng cho các model cần nó (Anthropic qua OpenRouter): `cache_breakpoint` bị bỏ qua ở adapter này.
- Stream và `reasoning_details`: các mảnh được nối, nhưng chưa có ca thật cho trường hợp host đẩy chi tiết suy luận theo mảnh.
- Một câu trả lời ngắn có thể đến trong một mảnh stream duy nhất (đã thấy); test chỉ đòi tổng các mảnh bằng câu trả lời.
- Kết quả phụ thuộc vào model và host tại thời điểm chạy, nên các ca thật đặt điều kiện lỏng và in số ra báo cáo cuối thay vì ghim số.
- Chưa thử Anthropic thật và MCP thật.

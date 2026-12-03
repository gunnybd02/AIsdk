# ADR 0008: Prompt cache theo họ model, khoá cache và cảnh báo đổi host

Trạng thái: đã chấp nhận (lát 8). Ngày: 03/12/2026.

## Bối cảnh

Đến lát 7, luật cache chỉ chọn theo **nhà cung cấp** (phần trước dấu `/` của tên model). Gọi Claude qua OpenRouter thì luật là của
`openrouter`, không phải của Claude, nên request không có dấu cache nào và **Claude không cache gì cả**: mỗi lượt trả trọn giá cho cả
system prompt. Thêm nữa, model tự cache ở phía server (DeepSeek, GPT) chỉ trúng cache khi các lượt rơi vào **cùng một host**, mà
OpenRouter có thể chuyển host giữa hai lượt; trước lát này không có gì giữ lượt sau ở lại host cũ, và không có gì báo khi host đổi.

Cache của một lời gọi phụ thuộc ba trục độc lập:

1. **Kiểu API (wire format):** API kiểu Anthropic (`cache_control` trên từng khối) hay API kiểu OpenAI (Chat Completions). OpenRouter là
   kiểu OpenAI, nhưng chấp nhận `cache_control` trên phần nội dung của tin nhắn.
2. **Họ model:** Claude, Gemini và Qwen chỉ cache chỗ được đánh dấu; OpenAI, DeepSeek, Grok, Moonshot, Groq và Z.AI tự cache phần đầu ổn
   định của prompt, không cần dấu.
3. **Host:** cache nằm trên từng host. OpenRouter giữ các lượt có cùng `prompt_cache_key` (hoặc `session_id`) trên một host (sticky
   routing), nhưng không làm vậy khi request ghim `provider.order`.

## Quyết định

**1. Luật theo họ model, khớp trước luật theo nhà cung cấp.** [`rules.json`](../../src/aisdk/core/cache/rules.json) lên `version` 2, thêm
`families`. Một họ khớp khi chữ `match` nằm trong phần tên model sau nhà cung cấp (không phân biệt hoa thường), và `via` (nếu có) giới hạn
họ đó vào những nhà cung cấp được kể. Không họ nào khớp thì dùng luật của nhà cung cấp như trước. Luật vẫn là dữ liệu: nhà cung cấp đổi
cách cache thì sửa tệp này, không sửa mã.

| Họ (`match`) | Áp dụng qua (`via`) | Kiểu | Số dấu tối đa | TTL |
|---|---|---|---|---|
| claude | mọi nhà cung cấp | breakpoints | 4 | 5m, 1h |
| gemini | openrouter | breakpoints | 1 | — |
| qwen | openrouter | breakpoints | 4 | — |

Luật theo nhà cung cấp sau lát này:

| Nhà cung cấp | Kiểu |
|---|---|
| anthropic | breakpoints |
| openai | key |
| deepseek | implicit |
| gemini | implicit |
| openrouter | implicit |

`implicit` nghĩa là host tự cache, không đặt dấu, nhưng request **giữ khoá cache** để adapter gửi đi. Trước đây `implicit` xoá khoá.

**2. Adapter kiểu OpenAI gửi dấu cache.** Khi chính sách đã đánh dấu một phần, nội dung tin nhắn đó được gửi dạng danh sách phần văn bản,
phần được đánh dấu mang `cache_control: {"type": "ephemeral"}` (thêm `"ttl": "1h"` khi cấu hình xin TTL 1 giờ). Không có dấu thì nội dung
vẫn là một chuỗi như cũ, nên request của model không cần dấu không đổi một byte. Dấu đặt trên system prompt, văn bản người dùng, văn bản
của model và kết quả công cụ. **Dấu trên định nghĩa công cụ không được gửi:** tài liệu OpenRouter chỉ nói tới phần nội dung tin nhắn.

**3. Gửi khoá cache.** Adapter gửi `prompt_cache_key` bằng khoá cache của request (mã phiên, không có phiên thì mã lần chạy). Mặc định chỉ
bật cho `openai` và `openrouter`; các server khác bắt chước API OpenAI có thể từ chối trường lạ, nên phải bật tay bằng tuỳ chọn
`prompt_cache_key = true`. Chế độ cache `none` xoá khoá.

**4. Sự kiện `ServedByChanged`.** Khi host trả lời khác host của câu trả lời trước (kể cả câu trả lời trong phiên đã nạp hay lần chạy được
chạy tiếp), runner phát `ServedByChanged(step, before, after)` ngay sau `ModelResponded`. Đổi host gần như chắc chắn là lượt đó trả
trọn giá; sự kiện làm việc này thấy được thay vì chỉ lộ ra trên hoá đơn. Đây là kiểu sự kiện mới, thêm vào hợp đồng, không đổi kiểu cũ.

## Kết quả thật (OpenRouter, 4 ca trong `tests/live/test_cache_live.py`, đều đạt)

System prompt dài khoảng 5.000 token, `max_tokens` nhỏ.

| Ca | Lượt | Token đọc từ cache | Token ghi vào cache | Chi phí |
|---|---|---|---|---|
| Claude Haiku có dấu | 1 | 0 | 5051 | $0,00064080225 |
| Claude Haiku có dấu | 2 | 5038 | 0 | $0,00006326595 |
| Claude Haiku không dấu (`mode = "none"`) | 1 và 2 | 0 | 0 | $0,00052569 mỗi lượt |
| DeepSeek, không ghim host, có khoá | 1 | 0 | — | $0,00024655554 |
| DeepSeek, không ghim host, có khoá | 2 | 3456 | — | $0,00004085928 |
| DeepSeek, không ghim host, có khoá | 3 | 3456 | — | $0,0000451737 |

- **Claude:** lượt đầu đắt hơn lượt không dấu khoảng 22% (phí ghi cache), từ lượt hai rẻ hơn khoảng **10 lần** so với lượt đầu và hơn 8 lần
  so với không dấu. Hoà vốn ngay từ lượt thứ hai.
- **Vòng lặp công cụ với Claude:** OpenRouter nhận dấu trên kết quả công cụ; ba bước đọc cache 0, 5441, 5592 token và ghi 5441, 151, 67
  token; cả lần chạy $0,00090238995.
- **DeepSeek:** không ghim host, chỉ gửi khoá; cả ba lượt ở lại một host (Wafer), không có `ServedByChanged`, lượt hai và ba trúng 3456 token.
  Một lần chạy là chiều hướng, không phải bảo đảm: OpenRouter vẫn có thể chuyển host khi host đó quá tải.

## Đánh đổi và tạm thời

- Khớp họ bằng chữ con trong tên model là thô: một model tên chứa `claude` mà không phải Claude cũng bị đặt dấu. Thêm họ mới bằng cách sửa
  `rules.json`.
- Gemini qua OpenRouter chỉ được một dấu; Gemini gọi thẳng vẫn là `implicit`.
- Chưa có ca chạy thật với API Anthropic gọi thẳng (cần khoá), cũng chưa đo Gemini và Qwen qua OpenRouter.
- Ghim host (`only`/`order`) và khoá cache là hai cách giữ cache khác nhau; khi đã ghim `order` thì OpenRouter không dùng sticky routing, nên
  khoá không thêm gì. Ghim cứng an toàn hơn cho cache nhưng mất dự phòng khi host đó sập.
- `ServedByChanged` chỉ báo, không tự làm gì (không thử lại, không đổi cấu hình).

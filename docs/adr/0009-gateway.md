# ADR 0009: Gateway cho mọi harness: ghim host, ghi chi phí thật, đặt trần

Trạng thái: đã chấp nhận (lát 9). Ngày: 03/12/2026.

## Bối cảnh

Hai thí nghiệm cho DeepSeek chạy trong Claude Code ([làm lại 8 commit](../experiments/deepseek-claude-code.md),
[thí nghiệm proxy](../experiments/deepseek-cache-proxy.md)) cho thấy:

- **Host quyết định giá nhiều hơn cache.** Model này có 54 host trên OpenRouter, giá chênh tới 15 lần. Không ghim thì 9 lần chạy rơi vào 9 host khác
  nhau. Ghim một host rẻ hơn **44,9%** tiền thật, nhưng tính cùng bảng giá thì chỉ **11,8%** là nhờ cache.
- **Ghim host thì hết mất cache:** 0 lượt mất cache trong 176 lượt (không ghim: 2; chỉ thêm khoá cache: 5). Chỉ thêm khoá cache thì gần như không giúp
  (3,4%), và vẫn đổi host 3 lần.
- **Harness báo chi phí sai.** Claude Code tính DeepSeek theo giá Claude: tự báo $5,87 cho việc thật tốn $0,1448, gấp 40,5 lần.
- **Không có trần ngân sách** khi dùng một harness không phải của mình.

Harness không phải của mình nên không sửa được bên trong. Chỉ có hai chỗ chạm được: cấu hình (base URL) và đường mạng. Các harness chỉ nói vài kiểu
API, nên một gateway xử lý theo kiểu API là đủ, không cần làm riêng cho từng harness.

## Quyết định

**1. Một gateway cục bộ, chạy bằng `aisdk gateway serve`.** Claude Code trỏ vào bằng `ANTHROPIC_BASE_URL`, opencode và các công cụ kiểu OpenAI trỏ
vào bằng base URL `…/v1`. Mọi request dưới `/v1` được chuyển tiếp nguyên đường dẫn; câu trả lời, stream hay không, đi về nguyên vẹn từng mảnh.

**2. Chỗ của từng phần, theo luật tầng:**
- kiểu cấu hình và dòng sổ (`GatewayConfig`, `GatewayRoute`, `GatewayCacheConfig`, `GatewayCall`) trong `contract`, chỉ thêm;
- mọi quyết định thuần trong `core/gateway.py`: chọn route, sửa body, đặt dấu cache, đọc host/usage/cost của hai kiểu API, ngân sách, đổi host, tóm
  tắt sổ;
- máy chủ HTTP và sổ ở tầng trên cùng (`aisdk/gateway.py`), như CLI.

**3. Ghim theo danh sách có thứ tự.** Mỗi route (`match` là một phần tên model) gửi `provider` với `order`, `only` và `allow_fallbacks = false`: thử các
host theo thứ tự và không dùng host nào khác. Như vậy vừa giữ được giá và cache, vừa còn dự phòng trong danh sách. `fallbacks = true` cho phép host ngoài danh
sách khi cần.

**4. Dấu cache tự thêm chỉ khi cần.** Model thuộc họ cần dấu (Claude, Gemini, Qwen theo [`rules.json`](../../src/aisdk/core/cache/rules.json)) mà
request chưa có dấu nào: thêm dấu ở cuối system và hai tin nhắn cuối, không quá số dấu của họ, không đặt lên khối `thinking`. Request đã có dấu của nó
(như Claude Code gửi Claude) thì không bị đụng. Khoá cache (`prompt_cache_key`) là tuỳ chọn, mặc định tắt.

**5. Sổ và trần.** Mỗi lời gọi model là một dòng JSON (`GatewayCall`): host, token, cache, chi phí thật do upstream báo, độ trễ, host trước đó. Dòng
được ghi trước khi byte cuối tới harness. Khi tổng chi phí trong sổ chạm `max_usd`, lời gọi bị từ chối ngay, không gọi upstream, với mã **402** và
thông báo theo đúng định dạng của harness. Mã 402 được chọn vì harness thử lại khi gặp 429 hay 5xx, còn 402 thì không. Sổ cũ được đọc lại khi khởi
động, nên trần vẫn còn sau khi khởi động lại. `aisdk gateway report` tổng sổ theo model và host.

**6. An toàn.** Mặc định chỉ nghe `127.0.0.1`; địa chỉ khác cần `allow_remote = true`, vì gateway không có đăng nhập. Khoá không bao giờ nằm trong
tệp cấu hình (bị từ chối kèm gợi ý). Gateway đọc khoá từ các biến trong `key_env`; nếu không có thì chuyển tiếp khoá của người gọi. Header không bao
giờ được ghi vào sổ hay log.

## Kết quả thật (`tests/live/test_gateway_live.py`, OpenRouter và Claude Code thật, đều đạt)

| Ca | Kết quả |
|---|---|
| Claude Code + DeepSeek qua gateway, route `deepinfra/fp8` rồi `sail-research/fp4/us` | sửa đúng lỗi; 3 lượt đều do DeepInfra trả lời; cache 512, 10880, 11008 token; sổ ghi $0,00115, khớp chi phí trong stream |
| Claude Haiku, request không có dấu, gateway `marks = "auto"` | lượt 1 ghi cache 5051 token ($0,00063535725); lượt 2 đọc 5038 token, **$0,00006178095** |
| Như trên với `marks = "none"` | không cache; $0,000510345 mỗi lượt, tức lượt 2 đắt hơn khoảng 8,3 lần so với khi có dấu |
| Claude Code khi đã hết ngân sách | thoát mã 1 sau 0,8 giây; 1 lời gọi bị từ chối, không gọi lại; hiện `API Error: 402 aisdk gateway: the budget of $0.01 is spent…` |

## Đánh đổi và chưa làm

- **OpenAI Responses (`/v1/responses`, Codex) chưa được sửa:** chỉ chuyển tiếp và ghi sổ nếu đọc được usage, chưa ghim host.
- **Chưa đo chất lượng của host rẻ nhất** (bản fp4). Danh sách host do người dùng tự chọn; gateway không tự chọn theo giá.
- **Ngân sách chỉ tính những lời gọi có báo giá.** Ngân sách được kiểm trước mỗi lời gọi, nên các lời gọi chạy song song có thể vượt trần một chút,
  bằng phần đang chạy dở.
- **Ghim không còn dự phòng ngoài danh sách:** nếu mọi host trong danh sách đều sập thì lời gọi hỏng. Muốn có dự phòng thì đặt `fallbacks = true`.
- **Sổ là một tệp:** không xoay vòng, không khoá giữa nhiều tiến trình. Gateway dành cho một người trên một máy.
- **Lượt đầu của Claude Code vẫn lạnh** giữa các lần chạy khác thư mục, vì system prompt của nó có đường dẫn thư mục. Gateway không sửa prompt của
  harness.

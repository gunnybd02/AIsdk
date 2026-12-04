# Bản ghi quan sát của gateway

Gateway của AIsdk thấy mọi lời gọi model đi qua nó, dù harness là Claude Code, Codex hay dsh. Bật `observe`, nó ghi thêm cho mỗi
lời gọi một vài bản ghi theo dạng bạn chọn, vào một tệp JSONL. AIsdk chỉ xuất ra. Lưu ở đâu, nạp vào đâu là việc của bên nhận
(một harness, một công cụ quy trình như AISDLC, một kho số liệu). Dạng bản ghi khai trong cấu hình, không cần sửa code.

## Bật và tắt

```toml
observe = 1                                  # 1 hoặc true: bật; 0, false hoặc không khai: tắt, không ghi gì thêm

[observe_output]
sink = ".aisdk/observe.jsonl"                # tệp JSONL, ghi nối thêm
preset = "aisdk"                             # "aisdk": mỗi lời gọi một bản ghi (cả lời gọi và nhãn); "aisdlc": xem bên dưới
tags = { team = "blue" }                     # nhãn gắn vào mọi bản ghi
```

Không ghi được vào sink thì gateway báo trong log, còn lời gọi vẫn đi tiếp bình thường.

## Mỗi bản ghi lấy gì, từ đâu

Một dạng bản ghi gồm `source` (bản ghi được viết bao nhiêu lần) và `fields` (tên trường → nơi lấy giá trị):

| `source` | Viết | Lấy thêm được |
|---|---|---|
| `call` | một lần mỗi lời gọi | |
| `usage` | một lần mỗi loại token > 0 | `usage.type` (`input`, `output`, `cache_write`, `cache_read`), `usage.tokens` |
| `tool` | một lần mỗi công cụ model yêu cầu | `tool.name`, `tool.index`, `tool.uid` |

Nguồn dùng được ở mọi bản ghi:
- `call.<tên>`: lời gọi như trong sổ, gồm `model`, `host`, `status`, `input_tokens`, `cache_read_tokens`, `cache_write_tokens`,
  `output_tokens`, `cost_usd`, `session`, `agent`, `answer_id`, `tool_calls`, `stream_end`... Có thêm vài giá trị tính sẵn:
  `ts_ms` (thời điểm, mili giây), `ms` (thời gian chạy), `uid` (32 ký tự hex), `status_word` (`ok` hoặc `error`) và
  `fresh_tokens`. `call.*` là cả lời gọi.
- `tag.<tên>`: một nhãn (`tag.*` là tất cả nhãn). Nhãn có thể đọc biến môi trường của gateway lúc khởi động, như
  `"${AISDLC_SID}"`; biến chưa đặt thì thành chuỗi rỗng.
- `=giá trị`: chính giá trị đó. `=1` là số 1, `=llm` là chữ "llm".

Một trường cũng có thể là một bảng con để tạo object lồng nhau. Không có nguồn nào cho prompt, câu trả lời, tham số công cụ hay
header, nên chúng không bao giờ được ghi ra. Nguồn sai bị từ chối ngay lúc đọc cấu hình, ví dụ `usage.tokens` trong một bản ghi
`call`.

Ví dụ: tự khai dạng bản ghi, thay cho preset:

```toml
observe = 1

[observe_output]
sink = ".aisdk/observe.jsonl"
tags = { team = "blue" }

[[observe_output.records]]
source = "call"
fields = { event = "=model_call", team = "tag.team", model = "call.model", usd = "call.cost_usd", tokens = { in = "call.input_tokens", out = "call.output_tokens" } }

[[observe_output.records]]
source = "tool"
fields = { event = "=tool", name = "tool.name" }
```

## Preset `aisdlc`

Ra các hàng khớp những bảng AISDLC đang dùng, mỗi hàng có trường `table` chỉ bảng đích:

| `table` | Viết | Cột |
|---|---|---|
| `pl_usage` | một hàng mỗi loại token > 0 | `sid`, `message_id` (id câu trả lời), `token_type`, `tokens`, `model`, `file` (`aisdk-gateway`), `turn`, `at` |
| `pl_spans` | một hàng mỗi lời gọi | `uid`, `sid`, `turn`, `parent`, `kind` (`llm`), `status`, `name` (model), `ms`, `done`, `at`, `attrs` |
| `act_tool_calls` | một hàng mỗi công cụ model yêu cầu | `sid`, `agent`, `tool`, `service`, `plan_id`, `uid`, `at` |

`at` tính bằng mili giây, như trong sổ AISDLC. `token_type` theo nghĩa của AISDLC: `input` là phần prompt không đọc từ cache và
không ghi vào cache. `attrs` của span có `host`, `cost_usd` (tiền thật nhà cung cấp báo), `harness_session`, `agent`,
`stream_end` và `plan`. Các nhãn `sid`, `turn`, `parent`, `plan`, `service` lấy từ `tags`.

## AISDLC giao việc cho Codex hoặc dsh

Orchestrator vẫn là Claude Code dưới AISDLC. Khi giao một việc cho Codex (ví dụ GPT-6 Luna) hay dsh (DeepSeek), AISDLC:

1. Đặt biến môi trường cho lần chạy, ví dụ `AISDLC_SID` (mã phiên con), `AISDLC_PLAN` và `AISDLC_SERVICE`.
2. Khởi động một gateway cho lần chạy đó với cấu hình dưới đây
   ([`examples/observe-aisdlc.toml`](../examples/observe-aisdlc.toml)):
   ```bash
   aisdk gateway serve --config examples/observe-aisdlc.toml
   ```
3. Chạy harness, trỏ vào gateway. Codex dùng khối `[model_providers.aisdk]`, dsh dùng route `llm-pi-ai`, đều có trong
   [README](../README.md).
4. Đọc `sink` và nạp từng hàng vào bảng ghi trong trường `table`. Cách nạp (ghép `sid`, đổi `plan_id` sang số, gom theo lượt)
   là của AISDLC.

```toml
listen = "127.0.0.1:8787"
upstream = "https://openrouter.ai/api"
ledger = ".aisdk/gateway.jsonl"
observe = 1

[observe_output]
sink = ".aisdk/observe-aisdlc.jsonl"
preset = "aisdlc"
tags = { sid = "${AISDLC_SID}", plan = "${AISDLC_PLAN}", service = "${AISDLC_SERVICE}" }

[[routes]]
match = "gpt-6-luna"
hosts = ["openai/flex"]
body = { reasoning = { effort = "low" } }

[[routes]]
match = "deepseek/"
hosts = ["deepinfra/fp8"]
```

## Giới hạn

- Bản ghi `tool` là công cụ **model yêu cầu**, không phải công cụ harness đã chạy. Một lệnh bị harness chặn vẫn có bản ghi, còn
  việc harness tự làm mà model không yêu cầu thì gateway không thấy.
- Gateway chỉ thấy lời gọi model. Quyền, plan, commit, verify vẫn chỉ có từ chính harness.
- Mỗi lần chạy con nên có gateway riêng, hoặc nhãn riêng, để `sid` đúng với lần chạy đó.

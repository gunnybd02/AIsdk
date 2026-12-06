# AIsdk

AIsdk là lớp đứng giữa harness agent (Claude Code, Codex, DeepSeek Harness...) và nhà cung cấp model. Harness trỏ vào gateway
của AIsdk thay vì gọi thẳng nhà cung cấp. Gateway chọn model và host, giữ prompt cache, chặn khi quá tiền, ghi sổ tiền thật của
từng lời gọi, và xuất bản ghi quan sát cho công cụ quy trình. Lệnh `aisdk transfer` mang skills, server MCP và chỉ dẫn của một dự
án sang harness khác. Harness vẫn tự lo phần của nó: công cụ, quyền, vòng lặp.

```
harness (Claude Code, Codex, dsh) ──► AIsdk gateway ──► OpenRouter ──► host được ghim
```

## Làm được gì

| Việc | Ở đâu |
|---|---|
| Route theo model, ghim host, thêm trường vào request (ví dụ mức suy luận) | [ADR 0009](docs/adr/0009-gateway.md) |
| Hiểu cả ba kiểu API: Anthropic Messages, OpenAI Chat, OpenAI Responses | [ADR 0012](docs/adr/0012-lop-giua-harness-provider.md) |
| Prompt cache theo họ model, khoá cache, khoá nhóm và làm nóng (tuỳ chọn) | [ADR 0008](docs/adr/0008-cache-theo-ho-model.md) |
| Trần tiền cho cả gateway và cho từng lần chạy (`max_usd`, `max_usd_per_run`) | [bắt đầu nhanh](docs/quickstart.md) |
| Sổ tiền thật theo host, agent, phiên: `aisdk gateway report` | [ADR 0009](docs/adr/0009-gateway.md) |
| Bản ghi quan sát theo dạng tự chọn, preset cho AISDLC; nhãn lần chạy qua header | [docs/observe.md](docs/observe.md) |
| Chuyển skills, MCP, chỉ dẫn sang Codex hay dsh: `aisdk transfer` | [docs/transfer.md](docs/transfer.md) |
| Hợp đồng dữ liệu JSON có phiên bản cho bên tích hợp | [docs/contracts.md](docs/contracts.md) |

## Cài đặt

```bash
pip install "git+https://github.com/gunnybd02/AIsdk@v0.1.0"
```

Hoặc chạy gateway bằng Docker (`docker/gateway.Dockerfile`). Đi từ đầu đến cuối trong 5 phút: [docs/quickstart.md](docs/quickstart.md).

## Trạng thái

Bản `0.1.0`. Viết bằng Python từ 3.11, giấy phép Apache-2.0. AIsdk còn có phần SDK agent (vòng lặp, công cụ, MCP, bộ nhớ, chạy
bền), dùng được trong code của một agent; phần đó giữ nguyên nhưng không còn là trọng tâm. Từng lát đã làm gì và đã chạy thật với
những gì: [CHANGELOG.md](CHANGELOG.md).

## Từ mã nguồn: SDK agent và gateway

```bash
pip install -e ".[dev]"            # thêm ,otel hoặc ,yaml khi cần
python examples/hello.py           # một agent có công cụ, chạy offline với model giả
aisdk run "xin chào" --model echo/demo   # thử dòng lệnh, không cần khoá
aisdk init                         # ghi aisdk.toml mẫu; đổi model bằng cách sửa một dòng
python -m pytest -q                # chạy test
```

Dùng trong code:

```python
from aisdk import Agent, function_tool
from aisdk.adapters.anthropic import AnthropicProvider   # cần ANTHROPIC_API_KEY

@function_tool
def add(a: int, b: int) -> int:
    """Add two whole numbers."""
    return a + b

agent = Agent(model="anthropic/claude-sonnet-5-5", providers=[AnthropicProvider()], tools=[add])
print(agent.run_sync("2 + 3 bằng mấy?").text)
```

Hoặc từ cấu hình, để đổi hãng model mà không sửa code: `aisdk.build_agent(aisdk.load_config("aisdk.toml"))`.

Chính sách, duyệt và MCP cũng nằm trong cấu hình:

```toml
[policy]
default = "allow"                     # khi không luật nào khớp
untrusted = ["web_*"]                 # kết quả của các công cụ này được đánh dấu không tin cậy

[[policy.rules]]                      # luật đầu tiên khớp thì thắng
tool = "deploy"
action = "ask"                        # allow | deny | ask
reason = "đụng vào môi trường thật"

[[mcp]]                               # công cụ của máy chủ MCP thành <tên>__<công cụ>
name = "files"
command = ["npx", "-y", "some-mcp-server"]

[tool_search]
enabled = true                        # model chỉ thấy công cụ ghim và tool_search lúc đầu
```

Có `[[mcp]]` thì dựng agent bằng `async with aisdk.open_agent(config, approver=...) as agent:`. Công cụ `ask` được hỏi ở
terminal khi chạy `aisdk run` (không có terminal thì bị từ chối; `--approval allow` để duyệt hết trong script). Xem
[`examples/policy.py`](examples/policy.py).

Phiên, nén ngữ cảnh, bộ nhớ, rules và skills cũng nằm trong cấu hình, và mặc định đều tắt:

```toml
[session]
dir = ".aisdk/sessions"               # có thư mục này thì dùng được: aisdk run "..." --session mã-phiên

[context]
strategy = "summarize"                # none | clear_tool_results | window | summarize
max_tokens = 100000                   # vượt ước lượng này thì nén phần gửi đi (phần lưu không đổi)
keep_recent = 6
chunk = 4                             # mốc cắt nhích theo bậc này để cache còn trúng giữa hai lần cắt

[memory]
dir = ".aisdk/memory"                 # model có memory_save, memory_search, memory_forget
recall = 3                            # đầu mỗi lần chạy, đưa vào system 3 ghi chú khớp nhất

[instructions]
rules = ["RULES.md"]                  # đọc vào system
skills = ["skills"]                   # thư mục có SKILL.md: system chỉ liệt kê tên và mô tả
```

`aisdk memory list` và `aisdk memory forget ID` xem và xoá ghi chú. Xem [`examples/session.py`](examples/session.py).

Chạy bền cũng tắt mặc định:

```toml
[durable]
dir = ".aisdk/runs"                   # có thư mục này thì mỗi lần chạy có checkpoint, và lời gọi `ask` tạm dừng lần chạy
unfinished = "fail"                   # lời gọi đã bắt đầu mà chưa có kết quả khi chết: "fail" (báo lỗi, không lặp) | "rerun"
```

```bash
aisdk run "gửi báo cáo cho Ana" --durable   # dừng ở lời gọi cần duyệt, thoát với mã 3 và nói cách đi tiếp
aisdk runs                                  # liệt kê các lần chạy đã lưu
aisdk resume ID --approve call_1            # hoặc --deny call_1; chạy tiếp từ checkpoint, không lặp việc đã xong
```

Trong code: `agent.resume(run_id, decisions={"call_1": True})`. Xem [`examples/durable.py`](examples/durable.py).

Câu trả lời bị cắt ở `max_tokens`: mặc định lần chạy dừng với `stop="truncated"` (CLI thoát mã 4); muốn model tự viết tiếp thì đặt
`on_max_tokens = "continue"` và `max_continuations = 2` ở đầu tệp cấu hình. Trần nhỏ với model có suy luận ngầm thì viết tiếp rất chậm (ADR 0007).

Đầu ra có cấu trúc: câu trả lời cuối là dữ liệu đã kiểm theo schema, chạy được với mọi hãng ([ví dụ](examples/structured.py), ADR 0010):

```python
from typing import Literal
from pydantic import BaseModel, Field
from aisdk.config_loader import build_agent, config_from_dict

class Invoice(BaseModel):
    number: str
    currency: Literal["USD", "EUR", "VND"]
    total: float = Field(gt=0)

agent = build_agent(config_from_dict({"model": "openrouter/deepseek/deepseek-v4.1-flash-1017"}))
result = agent.run_sync("Extract the invoice: HD-0042, 590.000 đồng", output=Invoice)
invoice = result.output_as(Invoice)     # sai schema thì model được báo lỗi và tự sửa; hết lượt: result.stop == "invalid_output"
```

Trong tệp cấu hình, hoặc trên dòng lệnh với `aisdk run "..." --output-schema invoice.json` (in JSON, mã thoát 5 khi không hợp lệ):

```toml
[output]
model = "shop.models:Invoice"          # hoặc schema_file = "invoice.json", hoặc json_schema = { ... }
mode = "tool"                          # tool (mặc định) | native (response_format của hãng) | prompted (JSON trong văn bản)
max_retries = 2
```

Nhiều agent: agent cha giao việc cho agent con qua một công cụ `delegate`; tiền của con tính vào trần của cha
([ví dụ](examples/subagents.py), ADR 0011). Subagent có thể viết trong tệp cấu hình, hoặc lấy thẳng từ `.claude/agents/` của Claude Code:

```toml
[budget]
max_usd = 0.50                         # trần của cả cha lẫn con

[[subagents]]
name = "pricer"
description = "Knows the unit price of items."
tools = ["price"]                      # chỉ những công cụ này; mặc định không có công cụ nào
max_usd = 0.05
cache = "auto"                         # "none" cho con chỉ gọi một lần: ghi cache mà không đọc lại thì chỉ tốn thêm

[multiagent]
agents_dir = ".claude/agents"          # subagent của Claude Code, dùng chung một bộ định nghĩa
tool_map = { Read = "code__read", Grep = "code__grep" }
model_map = { haiku = "openrouter/deepseek/deepseek-v4.1-flash-1017" }
max_parallel = 4
```

Khi Claude Code tự gọi subagent qua gateway, `aisdk gateway report --by agent` cho biết subagent nào tốn bao nhiêu.

OpenRouter (khoá lấy từ `OPENROUTER_API_KEY` hoặc `OPENROUTERKEY1`, không bao giờ từ tệp cấu hình):

```toml
model = "openrouter/deepseek/deepseek-v4.1-flash-1017"

[provider_options.openrouter]
only = ["sail-research/fp4/us"]       # ghim host: prompt cache nằm trên từng host, nhảy host là mất cache
allow_fallbacks = false
reasoning = true                      # reasoning_details được giữ và gửi lại nguyên vẹn ở lượt sau
# prompt_cache_key = true             # mặc định với openai và openrouter: gửi mã phiên làm khoá, OpenRouter giữ các lượt trên một host
```

Không ghim host thì khoá cache thường đủ giữ các lượt trên một host; khi host vẫn đổi, lần chạy phát sự kiện `ServedByChanged`
(lượt đó gần như chắc chắn mất cache). Claude, Gemini và Qwen qua OpenRouter được đánh dấu cache tự động theo
[`rules.json`](src/aisdk/core/cache/rules.json); số đo thật trong ADR 0008.

```bash
AISDK_LIVE=1 python -m pytest tests/live -q       # chạy thật, tốn một ít tiền; mặc định bị bỏ qua
```

Xem [`examples/openrouter.py`](examples/openrouter.py) (chạy offline) và các số chạy thật trong ADR 0005.

Gateway cho harness không phải của mình (Claude Code, opencode…): ghim host, ghi chi phí thật, đặt trần
([cấu hình mẫu](examples/gateway.toml), ADR 0009):

```toml
listen = "127.0.0.1:8787"                     # chỉ máy này
max_usd = 5.0                                 # hết thì harness nhận lỗi 402 và dừng
key_env = ["OPENROUTER_API_KEY"]              # khoá đọc từ biến môi trường, không bao giờ ghi ở đây

[[routes]]
match = "deepseek/"
hosts = ["deepinfra/fp8", "sail-research/fp4/us"]   # thử theo thứ tự, không host nào khác
```

```bash
aisdk gateway serve --config gateway.toml
```

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:8787 ANTHROPIC_AUTH_TOKEN=gateway claude --model deepseek/deepseek-v4.1-flash-1017
```

```bash
aisdk gateway report --config gateway.toml   # chi phí, cache, host theo model
```

```bash
aisdk gateway report --config gateway.toml --by session   # mỗi lần chạy một hàng: tổng prefill, phần chưa cache, chi phí
```

Cột `prefill` là toàn bộ prompt của mọi lượt cộng lại; `fresh` là phần không đọc từ cache cũng không ghi vào cache, bị tính giá
đầy đủ. Tỷ lệ cache trúng cao chưa chắc là rẻ: một lần chạy nhiều lượt có thể trúng cache gần hết mà vẫn đắt vì prefill lớn.

`ANTHROPIC_AUTH_TOKEN` chỉ cần có mặt: gateway thay nó bằng khoá thật đọc từ `key_env`. opencode và các công cụ kiểu OpenAI dùng base URL
`http://127.0.0.1:8787/v1`.

Codex (OpenAI Responses) qua gateway, trong `~/.codex/config.toml`
([ADR 0012](docs/adr/0012-lop-giua-harness-provider.md); gateway ghim host theo route và ghi sổ như với Claude Code):

```toml
model = "openai/gpt-6-luna"
model_provider = "aisdk"
model_reasoning_effort = "low"

[model_providers.aisdk]
name = "AIsdk gateway"
base_url = "http://127.0.0.1:8787/v1"
env_key = "AISDK_GATEWAY_KEY"         # chỉ cần có mặt; khoá thật do gateway thêm từ key_env
wire_api = "responses"
stream_max_retries = 20               # tier flex lúc đông trả lời rỗng; mặc định 5 lần thử lại có khi chưa đủ
```

DeepSeek Harness (`dsh`, kiểu OpenAI Chat) qua gateway, trong `~/.dsh/profiles/<profile>/cordis.patch.yml`:

```yaml
- id: llm-pi-ai
  config:
    providers:
      aisdk:
        apiKeyEnv: AISDK_GATEWAY_KEY
        api: openai-completions
        baseURL: http://127.0.0.1:8787/v1
        models:
          - id: deepseek/deepseek-v4.1-flash-1017
- id: agent-default-model
  config:
    provider: aisdk
    model: deepseek/deepseek-v4.1-flash-1017
```

Bản ghi quan sát: `observe = 1` cho gateway ghi thêm, với mỗi lời gọi model, các bản ghi theo dạng khai trong cấu hình (preset
`aisdlc` khớp các bảng của AISDLC), để harness hay công cụ quy trình tự lưu. Xem [docs/observe.md](docs/observe.md) và
[examples/observe-aisdlc.toml](examples/observe-aisdlc.toml).

Chuyển bộ đồ nghề: `aisdk transfer --config transfer.toml` soạn skills, server MCP và `CLAUDE.md` của dự án theo cách Codex
hay dsh đọc được, trỏ vào gateway, trong thư mục riêng của lần chạy. Xem [docs/transfer.md](docs/transfer.md) và
[examples/transfer-codex.toml](examples/transfer-codex.toml).

MCP thật và skills thật cho một agent chỉ đọc mã (cấu hình dùng được ngay, chạy từ gốc repo):

```toml
[[mcp]]                                 # server của bên thứ ba: đọc tệp, liệt kê, cây thư mục
name = "fs"
command = ["npx", "-y", "@modelcontextprotocol/server-filesystem", "."]

[[mcp]]                                 # server tự viết: grep (ripgrep), glob, read có số dòng, ls, outline, bash chỉ đọc
name = "code"
command = ["python", "-I", "tests/servers/codetools_server.py", "."]

[[policy.rules]]                        # server thật có công cụ ghi: cấm chúng
tool = "fs__write_file"
action = "deny"

[instructions]
skills = ["examples/skills"]            # search-codebase và answer-with-citations: nạp khi model cần
```

```bash
AISDK_LIVE=1 python -m pytest tests/live/test_agent_loop_search_live.py -q -s   # việc tìm hiểu agent loop, in bảng chi phí
```

## Tài liệu

[Mục lục tài liệu](docs/README.md): các ADR (quyết định thiết kế), báo cáo thí nghiệm có số đo, bản phân tích và các ví dụ chạy được.

## Phụ lục: 33 bài toán của phần SDK agent

AIsdk cần giải 33 bài toán, chia thành 8 nhóm. Cột **Mã** giữ nguyên mã tham chiếu của từng bài toán; dấu — là chưa có mã.

| Nhóm | Bài toán |
|---|---|
| [Kết nối model](#kết-nối-model) | 1–6 |
| [Công cụ](#công-cụ) | 7–11 |
| [Vòng lặp agent](#vòng-lặp-agent) | 12–15 |
| [Ngữ cảnh và bộ nhớ](#ngữ-cảnh-và-bộ-nhớ) | 16–21 |
| [Độ bền](#độ-bền) | 22–23 |
| [An toàn](#an-toàn) | 24–27 |
| [Quan sát và kiểm thử](#quan-sát-và-kiểm-thử) | 28–30 |
| [Tích hợp](#tích-hợp) | 31–33 |

### Kết nối model

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 1 | Đổi model hoặc nhà cung cấp mà không sửa code | Một giao diện chung cho mọi nhà cung cấp, chọn model bằng cấu hình | C2, H2 |
| 2 | Hiện câu trả lời ngay khi model đang sinh | Truyền phản hồi từng phần (streaming), gồm cả lời gọi công cụ | J1 |
| 3 | Nhận dữ liệu có cấu trúc thay vì văn bản tự do | Ép đầu ra theo schema, tự kiểm tra và yêu cầu sửa khi sai | A2 |
| 4 | Xử lý ảnh, tệp, âm thanh | Kiểu dữ liệu chung cho đầu vào và đầu ra nhiều dạng | — |
| 5 | Lời gọi model lỗi, bị giới hạn tốc độ hoặc nhà cung cấp sập | Thử lại có giãn cách, hết thời gian chờ, chuỗi model dự phòng | I6 |
| 6 | Biết mỗi lần gọi tốn bao nhiêu | Trả số token và chi phí theo từng lời gọi, cộng dồn theo lần chạy | E1 |

### Công cụ

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 7 | Cho model gọi hàm của mình | Khai báo công cụ kèm schema, tự chạy và trả kết quả về cho model | — |
| 8 | Dùng công cụ có sẵn ở nơi khác | Client cho giao thức nối công cụ chuẩn mở | H2 |
| 9 | Quá nhiều công cụ làm đầy ngữ cảnh | Nạp mô tả công cụ khi cần, tìm công cụ theo nhu cầu | A1 |
| 10 | Công cụ nguy hiểm phải có người duyệt | Tạm dừng trước khi gọi, chờ duyệt, chạy tiếp hoặc huỷ | C3 |
| 11 | Chạy mã do model viết | Chạy trong hộp cát, giới hạn tệp và mạng | G2 |

### Vòng lặp agent

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 12 | Agent tự làm nhiều bước | Vòng lặp gọi model, gọi công cụ, xem kết quả, có điều kiện dừng | A4 |
| 13 | Agent chạy mãi không dừng | Trần số bước, token, thời gian và chi phí cho mỗi lần chạy | I5 |
| 14 | Chia việc cho nhiều agent | Agent con, chuyển giao việc giữa các agent, gom kết quả | A4, H3 |
| 15 | Agent của các bên khác nhau nói chuyện với nhau | Hỗ trợ giao thức agent với agent, xác thực hai phía | G9 |

### Ngữ cảnh và bộ nhớ

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 16 | Hội thoại dài vượt giới hạn ngữ cảnh | Nén, tóm tắt hoặc cắt lịch sử theo chiến lược chọn được | A1 |
| 17 | Chi phí cao vì gửi lại cùng một nội dung | Sắp ngữ cảnh để tận dụng cache, báo tỉ lệ trúng cache | E2 |
| 18 | Nhớ hội thoại qua nhiều lần gọi | Lưu phiên vào kho có thể thay (bộ nhớ, cơ sở dữ liệu) | — |
| 19 | Nhớ lâu dài giữa các phiên | Bộ nhớ dài hạn có nguồn gốc, hạn dùng, xem, sửa và xoá | A3, G8 |
| 20 | Lấy tri thức nội bộ đúng quyền người hỏi | Truy hồi có lọc theo quyền của người dùng | B8 |
| 21 | Nạp rules và skills dùng chung | Đọc tệp chỉ dẫn và skill theo chuẩn mở, nạp khi cần | D1 |

### Độ bền

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 22 | Lần chạy dài bị gián đoạn | Lưu trạng thái sau mỗi bước, chạy tiếp không lặp hành động đã xong | I1 |
| 23 | Người dùng muốn dừng giữa chừng | Huỷ giữa chừng và dọn dẹp tài nguyên | K4 |

### An toàn

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 24 | Đầu vào chứa chỉ dẫn độc hại | Đánh dấu nội dung không tin cậy, chặn ở lớp kiểm tra đầu vào | G3 |
| 25 | Đầu ra lộ bí mật hoặc dữ liệu nhạy cảm | Kiểm tra và che đầu ra trước khi trả về hoặc gọi công cụ | G7 |
| 26 | Gọi công cụ thay mặt người dùng | Uỷ quyền có thời hạn ngắn, không giữ bí mật thật trong agent | G1, G5 |
| 27 | Áp chính sách công ty lên mọi lời gọi | Móc (hook, middleware) trước và sau mỗi lời gọi model và công cụ | G6 |

### Quan sát và kiểm thử

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 28 | Xem agent đã làm gì | Xuất vết chạy theo chuẩn mở, ghi model, công cụ, token, lỗi | F1 |
| 29 | Kiểm thử mà không tốn tiền gọi model thật | Model giả, ghi lại và phát lại lần chạy | F3 |
| 30 | Đo chất lượng agent | Công cụ chạy bộ đánh giá và gắn điểm vào vết chạy | F2 |

### Tích hợp

| # | Bài toán | SDK cần cung cấp | Mã |
|---|---|---|---|
| 31 | Hiện tiến trình agent trên giao diện | Đẩy luồng sự kiện lên UI: chữ, bước, lời gọi công cụ, xin duyệt | J1 |
| 32 | Chạy ở nhiều môi trường | Chạy được trên máy chủ, serverless, edge, container | H2 |
| 33 | Nâng cấp SDK không làm hỏng agent | Kiểu dữ liệu chặt, giao diện ổn định, lộ trình ngừng hỗ trợ rõ ràng | D5 |

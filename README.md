# AIsdk

AIsdk là lớp nằm trong code của từng agent. Nó lo cho một agent chạy đúng, an toàn và quan sát được.

## SDK và nền tảng

| | AIsdk | Nền tảng |
|---|---|---|
| Nằm ở đâu | Trong code của từng agent | Ở cấp toàn công ty |
| Lo việc gì | Một agent chạy đúng, an toàn và quan sát được | Việc chung cho mọi agent, như sổ đăng ký agent và tuân thủ |

Việc nào thuộc nền tảng thì AIsdk không làm.

## Trạng thái

**Lát 1 đến 11 (bản `0.1.0.dev0`, chưa ổn định).** Viết bằng Python từ 3.11.

- **Lát 1, lõi chạy agent:** vòng lặp có ngân sách, huỷ và công cụ; hook trước và sau mỗi lời gọi; thử lại, hết giờ và chuỗi
  model dự phòng; chính sách prompt cache theo từng hãng và chuẩn hoá token, chi phí; adapter Anthropic; vết
  OpenTelemetry; model giả để kiểm thử.
- **Lát 2, kiểm soát công cụ:** luật cho phép, cấm hoặc hỏi người cho từng công cụ; cổng người duyệt (hỏi ở terminal,
  hết giờ hoặc huỷ thì từ chối); che bí mật trong kết quả công cụ và đánh dấu nội dung không tin cậy; client MCP qua stdio;
  tìm công cụ để chỉ nạp mô tả khi cần.
- **Lát 3, phiên và trí nhớ:** lưu và nối tiếp hội thoại theo mã phiên (kho bộ nhớ hoặc tệp, ghi nguyên tử, báo xung đột);
  sửa hội thoại bị cắt giữa lượt; nén ngữ cảnh khi quá dài (xoá kết quả công cụ cũ, cắt cửa sổ, hoặc tóm tắt) mà không đổi
  thứ đã lưu và giữ được cache; bộ nhớ dài hạn có nguồn gốc và hạn dùng, công cụ `memory_*` và nhớ lại ở đầu lần chạy; tệp
  rules và skills nạp dần.
- **Lát 4, chạy bền:** lưu checkpoint sau mỗi bước và mỗi kết quả công cụ (kho bộ nhớ hoặc tệp, ghi nguyên tử, báo xung
  đột); `resume` chạy tiếp một lần chạy đã chết mà không lặp công cụ đã xong (công cụ dở dang mặc định báo lỗi chứ không lặp);
  lời gọi cần duyệt tạm dừng lần chạy (`paused`) để tắt tiến trình, duyệt sau bằng `resume`.
- **Lát 5, chạy thật với OpenRouter:** adapter cho API tương thích OpenAI (preset `openrouter`, `openai`), ghim host
  (`only`, `allow_fallbacks`) để giữ prompt cache, giữ `reasoning_details` và gửi lại nguyên vẹn, ghi host đã phục vụ mỗi câu trả
  lời, chi phí và cache đọc từ usage; bộ công cụ giả kiểu Claude; 18 ca chạy thật qua OpenRouter (đều đạt, xem ADR 0005).
- **Lát 6, MCP thật và skills thật:** client MCP nối được server `@modelcontextprotocol/server-filesystem` của bên thứ ba (qua
  `npx`, không phải sửa client); server công cụ mã chỉ đọc tự viết (`grep` bằng ripgrep, `glob`, `read`, `ls`, `outline`, `bash`
  hẹp); hai skill thật trong `examples/skills`; một việc tìm hiểu agent loop trên model thật có bảng chi phí và kiểm trích dẫn
  `path:line` (chín lần chạy, tổng $0,0144; số liệu trong ADR 0006).
- **Lát 7, câu trả lời bị cắt:** câu trả lời dừng ở `max_tokens` giờ cho `stop="truncated"`, sự kiện `AnswerTruncated` và mã thoát 4
  thay vì giả làm `completed`; `on_max_tokens = "continue"` tự nhờ model viết tiếp (tối đa `max_continuations` lần); lời gọi công cụ
  bị cắt dở không bao giờ chạy. Mã sửa do DeepSeek viết qua chính AIsdk, chấm bằng 17 test nghiệm thu nó không thấy (4 lần làm,
  $0,0715, một lần đạt trọn; xem ADR 0007).
- **Lát 8, cache theo họ model:** luật cache chọn theo họ model trước (Claude, Gemini, Qwen cần dấu, dù gọi qua nhà cung cấp nào), rồi
  mới theo nhà cung cấp; adapter kiểu OpenAI gửi `cache_control` trên phần nội dung được đánh dấu, nên Claude qua OpenRouter giờ cache
  được (lượt hai rẻ hơn khoảng 10 lần); gửi `prompt_cache_key` cho OpenAI và OpenRouter để giữ các lượt trên một host; sự kiện
  `ServedByChanged` khi host đổi. Thêm giấy phép Apache-2.0, trần `pydantic<3` và một job CI chạy với pydantic mới nhất (xem ADR 0008).
- **Lát 9, gateway cho mọi harness:** `aisdk gateway serve` chạy một gateway cục bộ mà Claude Code, opencode trỏ vào bằng base URL:
  ghim host theo danh sách có thứ tự (hết mất cache, giá biết trước), tự thêm dấu cache cho Claude khi harness không đặt, ghi chi phí thật
  của từng lời gọi vào sổ, dừng harness bằng lỗi 402 khi hết ngân sách; `aisdk gateway report` tổng sổ (xem ADR 0009).
- **Lát 10, đầu ra có cấu trúc:** `agent.run(task, output=Invoice)` trả `result.output` đã kiểm theo schema (model pydantic hoặc
  JSON Schema); sai thì model nhận lỗi kèm đường dẫn trường và tự sửa, hết lượt thì `stop="invalid_output"` (CLI mã 5); ba chế độ
  `tool`, `native`, `prompted` chạy được với mọi hãng; `[output]` trong cấu hình và `aisdk run --output-schema` (xem ADR 0010).
- **Lát 11, nhiều agent:** một công cụ `delegate` giao việc cho agent con (song song, có giới hạn độ sâu và số con cùng lúc);
  tiền của con tính vào usage và trần của cha, các con chạy cùng lúc chia đều phần còn lại; khoá cache theo tên con; đọc thẳng
  subagent của Claude Code (`.claude/agents/*.md`); gateway tách sổ theo từng subagent (xem ADR 0011).

Phủ các bài toán 1, 2, 3, 5, 6, 7, 8, 9, 10, 12, 13, 14, 16, 17, 18, 19, 21, 22, 23, 27 và 28; làm một phần bài 24 và 25 (đánh dấu không tin cậy và che bí mật bằng mẫu, chưa có kiểm tra đầu vào bằng model), và bài
29 (có model giả, chưa ghi và phát lại). Chưa có hộp cát, nhiều agent và A2A.

Đã chạy thật với một model qua OpenRouter và với một server MCP của bên thứ ba (các ca trong `tests/live`, chỉ chạy khi
`AISDK_LIVE=1`). Chưa thử với API Anthropic thật; các test còn lại dùng phản hồi dựng sẵn và một máy chủ MCP giả chạy thật qua stdio. Giấy phép Apache-2.0 ([LICENSE.txt](LICENSE.txt)). Các quyết định thiết kế nằm trong
[ADR 0001](docs/adr/0001-kien-truc.md), [ADR 0002](docs/adr/0002-chinh-sach-duyet-mcp.md),
[ADR 0003](docs/adr/0003-phien-nen-bo-nho.md), [ADR 0004](docs/adr/0004-chay-ben.md),
[ADR 0005](docs/adr/0005-openrouter-chay-that.md), [ADR 0006](docs/adr/0006-mcp-that-skills-that-chi-phi.md),
[ADR 0007](docs/adr/0007-max-tokens-deepseek.md), [ADR 0008](docs/adr/0008-cache-theo-ho-model.md),
[ADR 0009](docs/adr/0009-gateway.md), [ADR 0010](docs/adr/0010-dau-ra-co-cau-truc.md) và [ADR 0011](docs/adr/0011-nhieu-agent.md).

## Bắt đầu nhanh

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

`ANTHROPIC_AUTH_TOKEN` chỉ cần có mặt: gateway thay nó bằng khoá thật đọc từ `key_env`. opencode và các công cụ kiểu OpenAI dùng base URL
`http://127.0.0.1:8787/v1`.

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

- [ADR 0001: kiến trúc của lõi](docs/adr/0001-kien-truc.md): cổng và bộ chuyển, vòng lặp thuần, một luồng sự kiện, pipeline hook.
- [ADR 0002: chính sách công cụ, duyệt và MCP](docs/adr/0002-chinh-sach-duyet-mcp.md): luật tất định, cổng người duyệt, bảo vệ kết quả, client MCP, tìm công cụ.
- [ADR 0003: phiên, nén ngữ cảnh, bộ nhớ, rules và skills](docs/adr/0003-phien-nen-bo-nho.md): kho phiên và xung đột, sửa lượt bị cắt, nén giữ cache, tóm tắt tính vào usage, bộ nhớ có nguồn gốc, skills nạp dần.
- [ADR 0004: chạy bền, chạy tiếp và tạm dừng chờ duyệt](docs/adr/0004-chay-ben.md): checkpoint và nhật ký công cụ, không lặp việc đã xong, công cụ dở dang, tạm dừng bền, xung đột phiên bản.
- [ADR 0005: adapter OpenRouter và lần chạy thật đầu tiên](docs/adr/0005-openrouter-chay-that.md): ghim host, reasoning_details quay vòng, kết quả chạy thật gồm số liệu cache theo host.
- [ADR 0006: MCP thật, skills thật và chi phí của một việc tìm hiểu mã](docs/adr/0006-mcp-that-skills-that-chi-phi.md): hai server, hai skill, bảng chi phí chín lần chạy có và không skill, và những gì lần chạy thật làm lộ ra.
- [ADR 0007: câu trả lời bị cắt ở max_tokens, và để DeepSeek tự sửa](docs/adr/0007-max-tokens-deepseek.md): `truncated` và `continue`, thí nghiệm bốn lần DeepSeek làm, thử thật; [bảng thí nghiệm và bản vá](docs/experiments/deepseek-max-tokens.md), [đặc tả](docs/specs/max-tokens.md).
- [ADR 0008: prompt cache theo họ model, khoá cache và cảnh báo đổi host](docs/adr/0008-cache-theo-ho-model.md): ba trục (kiểu API, họ model, host), bảng luật, dấu `cache_control` qua OpenRouter, `prompt_cache_key`, `ServedByChanged`, số đo thật.
- [ADR 0011: nhiều agent, subagent dùng chung với Claude Code, cache không nổ bill](docs/adr/0011-nhieu-agent.md): công cụ `delegate`, tiền của con trong trần của cha, khoá cache theo con, đọc `.claude/agents`, sổ theo agent, số đo và sáu khuyến nghị.
- [ADR 0010: đầu ra có cấu trúc theo schema, tự kiểm và sửa](docs/adr/0010-dau-ra-co-cau-truc.md): ba chế độ, vòng sửa, tập con JSON Schema, kết quả 24/24 trên DeepSeek và Claude, luật ẩn được sửa sau một lần.
- [ADR 0009: gateway cho mọi harness](docs/adr/0009-gateway.md): vì sao ghim host quan trọng hơn cache, chỗ của từng phần, route có thứ tự, dấu cache tự thêm, sổ và trần 402, kết quả chạy thật với Claude Code.
- [Ví dụ](examples/hello.py), [chính sách và duyệt](examples/policy.py), [phiên và bộ nhớ](examples/session.py), [chạy bền](examples/durable.py), [OpenRouter](examples/openrouter.py), [đầu ra có cấu trúc](examples/structured.py), [nhiều agent](examples/subagents.py), [skills thật](examples/skills/search-codebase/SKILL.md) và [cấu hình mẫu](examples/aisdk.toml).
- [DeepSeek trong Claude Code làm lại 8 commit](docs/experiments/deepseek-claude-code.md): 9/9 lần đạt bằng test có sẵn, không hồi quy, cache trúng 94%, tổng $0,1448 (Claude Code tự báo $5,87); kém đi khi phải sửa phần lõi đan xen.
- [Thí nghiệm proxy: ghim host và khoá cache](docs/experiments/deepseek-cache-proxy.md): ghim một host thì hết mất cache và rẻ hơn 44,9% (chỉ 11,8% nhờ cache, phần lớn còn lại nhờ đơn giá host); khoá cache một mình gần như không giúp; lượt đầu lạnh do system prompt của Claude Code đổi theo thư mục.
- [Đo GPT-6 Luna (host flex)](docs/experiments/gpt6-luna.md): 24/24 commit đạt, rẻ hơn DeepSeek không ghim khoảng 45% nhưng chậm khoảng 2,1 lần; effort `low` là đủ; chỉ tên tệp cần sửa thì rẻ hơn 24%; làm phụ tá cho Claude Haiku rẻ hơn 12–29% nhưng chậm gấp khoảng 4 lần (tệp subagent phải ghi tên model đầy đủ).
- [Phân tích mã nguồn mở cho AIsdk](docs/phan-tich-ma-nguon-mo.md): các SDK agent và thư viện hiện có, ma trận phủ 33 bài toán, khuyến nghị.
- [Plugin và prompt cache trong các harness](docs/harness-plugin-va-prompt-cache.md): Codex CLI, opencode, DeepSeek Harness và các harness khác lưu, quản lý plugin và tối ưu prompt cache ra sao.

## Phạm vi: 33 bài toán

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

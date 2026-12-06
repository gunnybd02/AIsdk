# Nhật ký thay đổi

Trạng thái của AIsdk theo từng lát. Mỗi lát thêm một mục ở đầu danh sách và sửa phần Hiện trạng; mục cũ không sửa lại. Quyết định
thiết kế của từng lát nằm trong ADR cùng số, xem [mục lục tài liệu](docs/README.md).

## Hiện trạng

Bản `0.1.0`. Viết bằng Python từ 3.11. Giấy phép Apache-2.0 ([LICENSE.txt](LICENSE.txt)).

Trọng tâm là lớp giữa harness và nhà cung cấp model. Gateway hiểu ba kiểu API (Anthropic, Chat, Responses), route theo model và
ghim host, giữ prompt cache, có trần tiền cho cả gateway và cho từng lần chạy, ghi sổ tiền thật, và xuất bản ghi quan sát theo dạng
khai trong cấu hình (preset cho AISDLC; nhãn lần chạy qua header). `aisdk transfer` chuyển skills, server MCP và chỉ dẫn của dự án
sang Codex và dsh. Các đầu ra JSON mà công cụ khác đọc có schema và số phiên bản ([docs/contracts.md](docs/contracts.md)). Cài từ
GitHub theo tag, hoặc chạy gateway bằng Docker ([docs/quickstart.md](docs/quickstart.md)).

Phần SDK agent phủ các bài toán 1, 2, 3, 5, 6, 7, 8, 9, 10, 12, 13, 14, 16, 17, 18, 19, 21, 22, 23, 27 và 28; làm một phần bài 24 và 25 (đánh dấu
không tin cậy và che bí mật bằng mẫu, chưa có kiểm tra đầu vào bằng model), và bài 29 (có model giả, chưa ghi và phát lại). Chưa
có hộp cát và A2A.

Đã chạy thật với một model qua OpenRouter và với một server MCP của bên thứ ba (các ca trong `tests/live`, chỉ chạy khi
`AISDK_LIVE=1`). Chưa thử với API Anthropic thật; các test còn lại dùng phản hồi dựng sẵn và một máy chủ MCP giả chạy thật qua
stdio.

## Bản 0.1.0

Trần tiền cho từng lần chạy (`max_usd_per_run`; lần chạy nêu tên trong header `X-Run-Id`, sổ ghi `run`). Hợp đồng dữ liệu: schema
v1 cho `aisdk transfer --json`, dòng `aisdk gateway report --json` và hai preset quan sát; hai đầu ra đầu có trường `"schema": 1`.
Đóng gói: phiên bản 0.1.0, job CI cài vào môi trường sạch, image gateway (`docker/gateway.Dockerfile`, đẩy lên ghcr.io khi có tag).
Trang [bắt đầu trong 5 phút](docs/quickstart.md); README viết lại quanh gateway, 33 bài toán thành phụ lục của phần SDK agent.

## Chuyển bộ đồ nghề sang Codex và dsh

Module `transfer` và lệnh `aisdk transfer` đọc bộ đồ nghề của một dự án Claude Code (`.mcp.json`, `.claude/skills`, `CLAUDE.md`)
và soạn lại cho Codex hoặc dsh, trỏ vào gateway, trong một thư mục riêng của lần chạy. Không chép bí mật (chỉ chuyển bằng tên),
không ghi vào dự án nguồn hay thư mục cấu hình của người dùng. Harness khác thêm bằng plugin (entry point
`aisdk.transfer.targets`). Hook và subagent không chuyển được (xem [docs/transfer.md](docs/transfer.md)).

## Một gateway cho nhiều lần chạy con

`tags_from_headers` trong `[observe_output]` lấy nhãn của bản ghi quan sát từ header của từng lời gọi (gateway gỡ header trước
khi gửi lên nhà cung cấp). Mỗi lần chạy con tự xưng `sid` của nó, nên một gateway chung phục vụ được mọi lần chạy con. Codex
(`http_headers`, `env_http_headers`), dsh (`headers` của provider) và Claude Code (`ANTHROPIC_CUSTOM_HEADERS`) đều gửi được;
đã thử thật Codex và dsh qua một gateway chung (xem [docs/observe.md](docs/observe.md)).

## Bản ghi quan sát cho harness và công cụ quy trình

`observe = 1` cho gateway ghi thêm, với mỗi lời gọi model, các bản ghi quan sát vào một tệp JSONL. Dạng bản ghi khai trong
`[observe_output]`: preset `aisdk` (cả lời gọi), preset `aisdlc` (hàng cho `pl_usage`, `pl_spans`, `act_tool_calls` của AISDLC),
hoặc tự khai từng trường từ `call.*`, `usage.*`, `tool.*`, `tag.*` và hằng, không sửa code. Sổ và bản ghi có thêm id của câu trả
lời và tên các công cụ model yêu cầu, không bao giờ có tham số. Xem [docs/observe.md](docs/observe.md).

## Khoá cache theo nhóm, làm nóng, Codex thử lại nhiều hơn

Gateway có thêm tuỳ chọn cache, mặc định tắt: `key_scope = "group"` (các phiên cùng model chung một khoá cache, `group_size`
phiên một nhóm, thay cả khoá riêng của harness) và `warmup` (lời đầu của phiên sau chờ lời đầu của phiên dẫn nhóm). Đo với 8
phiên Codex cùng lúc, chúng không giúp lời gọi đầu dùng chung cache, nên vẫn để tắt. Codex trong README và bộ chạy thử lại 20 lần
(`stream_max_retries`): 47/48 lần đạt, không lần nào hỏng vì flex từ chối (xem [báo cáo](docs/experiments/cache-khi-toa-ra.md)).

## Lời trả lời rỗng, sự kiện cuối có tên, MCP sau khi server chết

Gateway đếm riêng lời trả lời rỗng (`empty_answer`: thành công, kết thúc đúng cách, 0 token, không giá), như lời từ chối của tier
flex lúc tải cao; chúng vẫn nằm trong số lời gọi không có giá, nhưng không bị tính tiền. `aisdk gateway report` có cột `empty`, log
của gateway ghi "empty answer". `last_event` giữ tên sự kiện có tên cuối cùng thay vì `[DONE]`. Client MCP báo lỗi ngay mọi lời gọi
sau khi server thoát, thay vì chờ hết timeout; test MCP từng chập chờn nay đạt 24/24 lần khi chạy tám bản cùng lúc.

## Cách luồng kết thúc và tiền thật của Codex

Sổ của gateway ghi cho mỗi lời gọi stream cách nó kết thúc (`stream_end`: `complete`, `upstream_closed`, `harness_closed`,
`upstream_error`) và tên sự kiện cuối; khi harness ngắt, gateway đóng luôn kết nối lên upstream. `aisdk gateway report` có cột
`unfinished`. Đo lại với usage của khoá: các lời gọi không có giá của Codex là lời từ chối của tier flex lúc tải cao, không tốn tiền;
sổ khớp với khoá trong vòng 4% (xem [báo cáo](docs/experiments/codex-loi-goi-do-dang.md)).

## Lớp giữa harness và nhà cung cấp

Gateway xử lý đủ kiểu OpenAI Responses (Codex): ghim host theo route, khoá cache, usage và chi phí từ `response.completed`, tên
agent từ `instructions`, phiên từ header của Codex; khi OpenRouter không nêu host thì ghi `service_tier`. Codex và DeepSeek Harness
chạy qua gateway bằng cấu hình trong README, không sửa harness. Bộ đo harness trung lập đọc mọi số từ sổ của gateway. Thí nghiệm 44
lần: Luna qua Codex rẻ hơn 58% và nhanh hơn 39% so với qua Claude Code; DeepSeek qua dsh và qua Claude Code gần như ngang (xem
ADR 0012 và [báo cáo](docs/experiments/harness-qua-aisdk.md)).

## Báo cáo gateway theo lần chạy

Mỗi dòng sổ của gateway giữ mã băm của phiên (12 ký tự, không bao giờ là mã gốc). `aisdk gateway report --by session` in mỗi lần
chạy một hàng: số lượt, tổng token prefill, prefill mỗi lượt, phần đọc từ cache, phần chưa cache (`fresh`), token ra, chi phí.
Báo cáo theo model đổi cột `in` thành `prefill` và thêm cột `fresh`. Phần gateway của CLI chuyển sang `aisdk.cli.gateway`. Thí
nghiệm [gộp lượt](docs/experiments/gop-luot.md) cho thấy vì sao: lần chạy đắt nhất lại có tỷ lệ cache trúng cao nhất.

## Dọn dẹp sau lát 11

Các luật kiến trúc thành test trong `tests/arch`: tầng, không vòng import, core không tự làm I/O, không hai hàm trùng thân, trần
400 dòng code mỗi tệp, số module mà một module của core được import, `except` rộng chỉ ở chỗ có lý do, tên tệp test, ảnh chụp API
public và schema (`tests/data/public_api.json`), ruff và mypy. Trạng thái chuyển từ README sang tệp này, mục lục tài liệu sang
[docs/README.md](docs/README.md). `aisdk.core.skills` và `aisdk.core.claude_agents` chuyển sang `aisdk.adapters.skills` và
`aisdk.adapters.claude_agents`, vì chúng đọc tệp.

## Lát 11: nhiều agent

Một công cụ `delegate` giao việc cho agent con (song song, có giới hạn độ sâu và số con cùng lúc); tiền của con tính vào usage và
trần của cha, các con chạy cùng lúc chia đều phần còn lại; khoá cache theo tên con; đọc thẳng subagent của Claude Code
(`.claude/agents/*.md`); gateway tách sổ theo từng subagent (xem ADR 0011).

## Lát 10: đầu ra có cấu trúc

`agent.run(task, output=Invoice)` trả `result.output` đã kiểm theo schema (model pydantic hoặc JSON Schema); sai thì model nhận
lỗi kèm đường dẫn trường và tự sửa, hết lượt thì `stop="invalid_output"` (CLI mã 5); ba chế độ `tool`, `native`, `prompted` chạy
được với mọi hãng; `[output]` trong cấu hình và `aisdk run --output-schema` (xem ADR 0010).

## Lát 9: gateway cho mọi harness

`aisdk gateway serve` chạy một gateway cục bộ mà Claude Code, opencode trỏ vào bằng base URL: ghim host theo danh sách có thứ tự
(hết mất cache, giá biết trước), tự thêm dấu cache cho Claude khi harness không đặt, ghi chi phí thật của từng lời gọi vào sổ,
dừng harness bằng lỗi 402 khi hết ngân sách; `aisdk gateway report` tổng sổ (xem ADR 0009).

## Lát 8: cache theo họ model

Luật cache chọn theo họ model trước (Claude, Gemini, Qwen cần dấu, dù gọi qua nhà cung cấp nào), rồi mới theo nhà cung cấp;
adapter kiểu OpenAI gửi `cache_control` trên phần nội dung được đánh dấu, nên Claude qua OpenRouter giờ cache được (lượt hai rẻ
hơn khoảng 10 lần); gửi `prompt_cache_key` cho OpenAI và OpenRouter để giữ các lượt trên một host; sự kiện `ServedByChanged` khi
host đổi. Thêm giấy phép Apache-2.0, trần `pydantic<3` và một job CI chạy với pydantic mới nhất (xem ADR 0008).

## Lát 7: câu trả lời bị cắt

Câu trả lời dừng ở `max_tokens` giờ cho `stop="truncated"`, sự kiện `AnswerTruncated` và mã thoát 4 thay vì giả làm `completed`;
`on_max_tokens = "continue"` tự nhờ model viết tiếp (tối đa `max_continuations` lần); lời gọi công cụ bị cắt dở không bao giờ
chạy. Mã sửa do DeepSeek viết qua chính AIsdk, chấm bằng 17 test nghiệm thu nó không thấy (4 lần làm, $0,0715, một lần đạt trọn;
xem ADR 0007).

## Lát 6: MCP thật và skills thật

Client MCP nối được server `@modelcontextprotocol/server-filesystem` của bên thứ ba (qua `npx`, không phải sửa client); server
công cụ mã chỉ đọc tự viết (`grep` bằng ripgrep, `glob`, `read`, `ls`, `outline`, `bash` hẹp); hai skill thật trong
`examples/skills`; một việc tìm hiểu agent loop trên model thật có bảng chi phí và kiểm trích dẫn `path:line` (chín lần chạy, tổng
$0,0144; số liệu trong ADR 0006).

## Lát 5: chạy thật với OpenRouter

Adapter cho API tương thích OpenAI (preset `openrouter`, `openai`), ghim host (`only`, `allow_fallbacks`) để giữ prompt cache, giữ
`reasoning_details` và gửi lại nguyên vẹn, ghi host đã phục vụ mỗi câu trả lời, chi phí và cache đọc từ usage; bộ công cụ giả kiểu
Claude; 18 ca chạy thật qua OpenRouter (đều đạt, xem ADR 0005).

## Lát 4: chạy bền

Lưu checkpoint sau mỗi bước và mỗi kết quả công cụ (kho bộ nhớ hoặc tệp, ghi nguyên tử, báo xung đột); `resume` chạy tiếp một lần
chạy đã chết mà không lặp công cụ đã xong (công cụ dở dang mặc định báo lỗi chứ không lặp); lời gọi cần duyệt tạm dừng lần chạy
(`paused`) để tắt tiến trình, duyệt sau bằng `resume`.

## Lát 3: phiên và trí nhớ

Lưu và nối tiếp hội thoại theo mã phiên (kho bộ nhớ hoặc tệp, ghi nguyên tử, báo xung đột); sửa hội thoại bị cắt giữa lượt; nén
ngữ cảnh khi quá dài (xoá kết quả công cụ cũ, cắt cửa sổ, hoặc tóm tắt) mà không đổi thứ đã lưu và giữ được cache; bộ nhớ dài hạn
có nguồn gốc và hạn dùng, công cụ `memory_*` và nhớ lại ở đầu lần chạy; tệp rules và skills nạp dần.

## Lát 2: kiểm soát công cụ

Luật cho phép, cấm hoặc hỏi người cho từng công cụ; cổng người duyệt (hỏi ở terminal, hết giờ hoặc huỷ thì từ chối); che bí mật
trong kết quả công cụ và đánh dấu nội dung không tin cậy; client MCP qua stdio; tìm công cụ để chỉ nạp mô tả khi cần.

## Lát 1: lõi chạy agent

Vòng lặp có ngân sách, huỷ và công cụ; hook trước và sau mỗi lời gọi; thử lại, hết giờ và chuỗi model dự phòng; chính sách prompt
cache theo từng hãng và chuẩn hoá token, chi phí; adapter Anthropic; vết OpenTelemetry; model giả để kiểm thử.

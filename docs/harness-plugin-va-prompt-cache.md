# Plugin và prompt cache trong các harness mã nguồn mở

Tình trạng tính đến **02/12/2026**. Tài liệu trả lời hai câu hỏi:
1. Các harness agent mã nguồn mở lưu và quản lý plugin thế nào?
2. Chúng có tối ưu prompt cache không?

Liên quan tới bài 17 (cache) và bài 21 (rules, skills) trong [README](../README.md).

## Tóm tắt

- Cả ba harness chính đều quản lý plugin dưới dạng **gói (bundle)**, cài vào thư mục home và có quản lý phiên bản: **Codex CLI** (OpenAI), **opencode V2**, **DeepSeek Harness (`dsh`)**.
- Cả ba đều **tối ưu prompt cache có chủ đích**. Cách làm khác nhau tuỳ API của hãng đứng sau.
- DeepSeek có harness mã nguồn mở chính thức là `dsh` (MIT, bản xem trước từ 08/2026). Harness này được thiết kế quanh cơ chế cache KV tự động của DeepSeek.
- Xu hướng chung năm 2026:
  - Plugin là một gói skills, hook, agent và MCP. Bố cục của Claude Code đang là chuẩn thực tế; **Agent Plugins 1.0** là chuẩn trung lập mới.
  - Skills nạp dần: chỉ tên và mô tả nằm trong prompt.
  - Giữ tiền tố prompt ổn định: thay đổi giữa chừng được nối vào sau, không sửa phần đầu.
  - Nén ngữ cảnh có tính tới cache.

## 1. Cách lưu và quản lý plugin

| | **Codex CLI** (OpenAI, Rust) | **opencode V2** (anomalyco, TypeScript) | **DeepSeek Harness `dsh`** (MIT, bản xem trước) |
|---|---|---|---|
| Phiên bản | 0.173.0 (02/12/2026) | `@opencode/cli` 2.4.3. Bản viết lại, ra từ 11/09/2026; V1 `opencode-ai` vẫn được vá | `@deepseek-ai/dsh` 0.2.2-rc.5, có trên npm từ 10/08/2026 |
| Plugin là gì | Gói gồm skills, MCP server, app connector và hook. Manifest `plugin.json` theo Agent Plugins v1; đọc cả bố cục `.claude-plugin` và `.cursor-plugin` | Module JS/TS chạy trong tiến trình. API `Plugin.define` có "transform" cho từng phần (agent, command, mcp, model, skill, tool…) và hook (`tool.execute.before/after`, `session.model.request`…) | "Mọi thứ là plugin", chạy trên Cordis: kể cả lớp gọi model, bộ đăng ký công cụ và vòng lặp agent đều là plugin dạng gói npm |
| Lưu ở đâu | Bản đã cài: `$CODEX_HOME/plugins/cache/<marketplace>/<plugin>/<version>/`. Dữ liệu: `plugins/data/`. Bật/tắt: `[plugins."<id>"] enabled` trong `config.toml` | Cấu hình `opencode.json(c)`: toàn cục ở `~/.config/opencode/`, dự án ở `.opencode/`. Đọc cả `.claude/` và `.agents/`. File plugin để trong thư mục `plugin/` hoặc `plugins/` | Thư mục `~/.dsh`. Từng **profile** liệt kê các gói, ghép lớp bằng `cordis.patch.yml` |
| Cài và cập nhật | Từ marketplace JSON (`.agents/plugins/marketplace.json`, danh mục OpenAI chọn sẵn), nguồn npm hoặc tải từ xa. Có nâng cấp marketplace và đồng bộ khi khởi động | Khai báo trong `plugins`: tên gói npm có thể kèm `@version`, tiền tố `-` để gỡ. Tự kiểm bản mới trên npm mỗi 24 giờ. Sửa cấu hình là tự nạp lại (`/reload`) | Plugin Manager có trên giao diện web, CLI `dsh plugin`, và dạng công cụ cho agent tự gọi. Cài bằng pnpm, ghim đúng phiên bản; nguồn git phải ghim đủ commit 40 ký tự |
| Tin cậy | Hook có trạng thái managed / untrusted / trusted / modified, xác định theo hash nội dung plugin. Quản trị viên có thể chỉ cho chạy hook do họ quản lý. AGENTS.md chỉ nạp khi dự án đã được tin cậy | Có luật `plugin.use: deny`. Plugin chạy với toàn quyền của tiến trình, không có hộp cát hay chữ ký | Kiểm tương thích `engines.dsh` trước khi cài; muốn vượt phải chấp nhận rủi ro rõ ràng. Script build cần duyệt. Có hộp cát bwrap/Landlock |
| Skills | `.agents/skills` (dò từ gốc dự án tới thư mục hiện tại), `~/.agents/skills`. Danh mục chiếm 2% cửa sổ ngữ cảnh (mặc định ~8.000 ký tự); nội dung chỉ đọc khi dùng | `SKILL.md` hoặc file `<tên>.md`. Công cụ `skill` nạp nội dung khi cần. MCP server cũng có thể cấp skill | `.dsh/skills`, `.agents/skills`, `~/.agents/skills`. Nội dung nạp khi cần |
| Phần khác | Hook 14 sự kiện, subagent, MCP `[mcp_servers.*]` có thể ẩn sau `tool_search`. Lệnh của plugin được chuyển thành skill khi cài. Có công cụ nhập cấu hình từ Claude Code và Cursor | AGENTS.md, và CLAUDE.md để tương thích. Instruction lồng trong thư mục con được chèn thành tin nhắn khi phát hiện | AGENTS.md/CLAUDE.md, tối đa 64 KB mỗi chuỗi. Có cầu nối chạy hook theo định dạng Claude Code và Codex |

## 2. Tối ưu prompt cache

| | **Codex CLI** | **opencode V2** | **DeepSeek `dsh`** |
|---|---|---|---|
| Cơ chế cache của hãng | OpenAI: tự cache theo tiền tố, định tuyến bằng `prompt_cache_key` | Nhiều hãng nên có chính sách cache riêng cho từng hãng (`@opencode/ai`, `cache-policy`) | DeepSeek: cache KV tự động theo tiền tố, không cần điểm ngắt, không tính phí ghi |
| Khoá và hạn cache | `prompt_cache_key` theo session; subagent dùng chung "họ" khoá với agent cha. Hạn 30 phút hoặc 12 giờ | `prompt_cache_key` = id session, kèm header session affinity. Hạn chỉnh được theo từng model | Không cần |
| Điểm ngắt (kiểu Anthropic) | Không dùng, vì Codex xoay quanh Responses API của OpenAI | Chế độ "auto", tối đa 4 điểm: công cụ cuối, phần system đầu và cuối, đuôi hội thoại (dời theo sau mỗi kết quả công cụ). Với Gemini thì tắt, vì ghi cache mới mỗi bước tốn hơn không cache | Không có |
| Giữ tiền tố ổn định | Chỉ dẫn gốc luôn đứng đầu, ID tính theo hash nội dung. Danh mục skill đổi thì chỉ gửi phần thay đổi. Đổi cấu hình giữa chừng thì nối vào sau | Công cụ đổi thì gửi dấu cập nhật tại chỗ. Instruction đổi thì nối phần chênh lệch vào sau | Mỗi phần trong tài liệu đều có mục "KV Cache effect". System prompt đổi thì nối vào lịch sử. Công cụ đổi thì gửi khối thêm/bớt kèm `defer_loading` |
| Nén ngữ cảnh | Nén phía server (`compaction_trigger`); hãng không hỗ trợ thì nén cục bộ | Chỉ tính trước bản tóm tắt khi cache còn ấm: bỏ qua nếu đã quá thời hạn cache trừ 30 giây (mặc định 5 phút) | Bản tóm tắt phát lại tiền tố đang ấm y nguyên từng byte; chỉ phần chỉ dẫn cuối và bản tóm tắt là không được cache |
| Báo cáo | In "(+ N cached)" ở cuối | Lưu cache đọc/ghi theo session, tính giá, xuất thuộc tính OTel | Đọc `prompt_cache_hit_tokens` |
| Khác | `store: false`, không giữ trạng thái phía server. `previous_response_id` chỉ dùng qua WebSocket, và chỉ khi không đổi gì ảnh hưởng tới cache | Với DeepSeek thì không làm gì đặc biệt, chỉ đếm số token trúng cache | Có issue chưa kiểm chứng báo trúng cache 0% |

## 3. Các harness khác để đối chiếu

| Harness | Plugin | Cache |
|---|---|---|
| **Claude Code** (không phải mã nguồn mở, dùng làm mốc) | `.claude-plugin/plugin.json` kèm `skills/`, `hooks/`, `agents/`, MCP. Thực tế đang là định dạng mà nhiều harness khác copy | Skill, đổi chế độ và hook đều nối vào thành tin nhắn. Có tool search nên danh sách công cụ cố định cả hội thoại. `/usage` hiện tỉ lệ trúng cache và lý do lần trượt gần nhất |
| **Gemini CLI** | `gemini-extension.json`. Hỏi lại người dùng mỗi khi bản cập nhật đổi nội dung | Chỉ dựa vào cache ngầm của Gemini, có hiển thị số token đã cache |
| **goose** | Plugin trong `.agents/plugins`. Extension chính là MCP server, có kiểm mã độc và allowlist | Ngữ nghĩa cache theo từng hãng: tối đa 4 điểm ngắt, hạn chỉnh bằng biến môi trường. Nén ngay trong hội thoại để dùng lại cache |
| **Aider** | Không có hệ plugin (bản fork cecli có) | `--cache-prompts` và ping giữ ấm cache mỗi 295 giây |
| **Crush** | Plugin là script bash | Giữ ấm cache khi công cụ chạy lâu, có tính điểm hoà vốn chi phí |
| **pi** | Extension TypeScript, gói npm | `prompt_cache_key` kèm lưu 24 giờ. System message giữa chừng được chèn đúng chỗ |
| **Qwen Code** | Chuyển đổi được plugin Claude, Gemini và Agent Plugins | Cache của DashScope; nén dùng chung cache với phiên chính |
| **OpenHands** | Tương thích `.claude-plugin` và Agent Plugins | Đánh dấu phần system tĩnh để chia sẻ cache giữa các hội thoại. Lưu 24 giờ với OpenAI |

## 4. Xu hướng chung

### Plugin

1. **Plugin là một gói** gồm manifest JSON và các thư mục quy ước: `skills/`, `hooks/hooks.json`, `agents/`, `commands/`, cấu hình MCP. Bố cục của Claude Code đang là chuẩn thực tế.
2. **Agent Plugins 1.0** (08/2026) là chuẩn trung lập, do Vercel khởi xướng, có Amazon, Cursor, Microsoft và OpenAI, Google làm maintainer. Nó chỉ chuẩn hoá skills và `mcp.json`; hook, lệnh và agent vẫn riêng từng harness. Codex, OpenHands, Qwen Code và Mistral Vibe đã đọc được định dạng này.
3. **Thư mục chung `.agents/`** (`.agents/skills`, `.agents/plugins`) được Codex, dsh, goose, pi, Gemini CLI và OpenHands dùng.
4. **Skills luôn nạp dần:** chỉ tên và mô tả nằm trong prompt, nội dung đọc khi cần.
5. **Plugin chạy code trong tiến trình** (opencode, pi, dsh, Cline) đồng nghĩa với toàn quyền. Chỉ vài harness có cơ chế tin cậy thật: Codex (hash nội dung), Gemini (hỏi lại khi đổi), dsh (kiểm tương thích, ghim commit).

### Cache

1. **Tiền tố ổn định:** công cụ → system → lịch sử chỉ nối thêm. Thay đổi giữa chừng được nối vào sau thay vì sửa phần đầu. Đây là xu hướng chính của năm 2026.
2. **Anthropic:** đặt điểm ngắt ở công cụ, system và đuôi hội thoại, tối đa 4. **OpenAI:** dùng khoá theo session, hạn 30 phút, 12 hoặc 24 giờ.
3. **Hoãn nạp công cụ** để danh sách công cụ không đổi.
4. **Nén ngữ cảnh có tính tới cache:** nén khi cache còn ấm, hoặc phát lại tiền tố đang ấm.
5. **Giữ ấm cache** (Aider, Crush) là một hướng khác với việc tăng thời hạn cache (Claude Code).

## 5. Áp dụng cho AIsdk

- **Bài 21 (rules, skills):**
  - Đọc `.agents/skills` và AGENTS.md.
  - Chấp nhận plugin theo Agent Plugins 1.0 và bố cục `.claude-plugin`.
  - Lưu bản đã cài theo kiểu `<home>/plugins/cache/<nguồn>/<plugin>/<phiên bản>/`.
  - Xét tin cậy theo hash nội dung, như Codex.
- **Bài 17 (cache):** làm một module chính sách cache theo từng hãng, kiểu `cache-policy` của opencode hay `CacheSemantics` của goose:
  - Tự đặt điểm ngắt cho các hãng cần điểm ngắt.
  - Khoá cache theo session, subagent dùng chung với agent cha.
  - Thay đổi ngữ cảnh luôn nối vào sau.
  - Nén có tính tới thời hạn cache.
  - Báo tỉ lệ trúng cache đã chuẩn hoá giữa các hãng.

## Giới hạn

- Trang tài liệu của OpenAI, opencode.ai, DeepSeek và trang GitHub đều bị chặn mạng. Phần lớn kết luận dựa trên đọc mã nguồn (raw GitHub, gói npm và PyPI), nên vài tính năng chưa xác định được ra mắt ở bản nào.
- Giá và thông số cache chính thức của DeepSeek chưa kiểm được; các nguồn bên thứ ba ghi khác nhau.
- Chưa có số liệu đo tỉ lệ trúng cache thực tế cho harness nào.

## Nguồn chính

- Codex CLI:
  - Plugin: [manifest.rs](https://github.com/openai/codex/blob/main/codex-rs/plugin/src/manifest.rs), [marketplace.rs](https://github.com/openai/codex/blob/main/codex-rs/core-plugins/src/marketplace.rs), [store.rs](https://github.com/openai/codex/blob/main/codex-rs/core-plugins/src/store.rs)
  - Skills: [host_roots.rs](https://github.com/openai/codex/blob/main/codex-rs/ext/skills/src/host_roots.rs), [render.rs](https://github.com/openai/codex/blob/main/codex-rs/ext/skills/src/render.rs)
  - Hook: [hooks/src/lib.rs](https://github.com/openai/codex/blob/main/codex-rs/hooks/src/lib.rs)
  - Cache: [client.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/client.rs), [thread_manager.rs](https://github.com/openai/codex/blob/main/codex-rs/core/src/thread_manager.rs), [catalog_delta.rs](https://github.com/openai/codex/blob/main/codex-rs/ext/skills/src/catalog_delta.rs)
- opencode:
  - Mã nguồn và API plugin: [README](https://github.com/anomalyco/opencode/blob/dev/README.md), [Plugin API](https://github.com/anomalyco/opencode/blob/dev/packages/plugin/src/README.md)
  - Gói npm (cache-policy): [@opencode/ai 2.4.3](https://registry.npmjs.org/@opencode/ai/-/ai-2.4.3.tgz), [@opencode/core 2.4.3](https://registry.npmjs.org/@opencode/core/-/core-2.4.3.tgz)
  - V1: [transform.ts v1.19.6](https://github.com/anomalyco/opencode/blob/v1.19.6/packages/opencode/src/provider/transform.ts)
- DeepSeek Harness:
  - [README](https://github.com/deepseek-ai/deepseek-harness/blob/HEAD/README.md), [architecture.md](https://github.com/deepseek-ai/deepseek-harness/blob/HEAD/docs/architecture.md), [system-prompt.md](https://github.com/deepseek-ai/deepseek-harness/blob/HEAD/docs/subsystems/system-prompt.md)
  - Gói npm: [dsh-llm-deepseek](https://registry.npmjs.org/@deepseek-ai/dsh-llm-deepseek/-/dsh-llm-deepseek-0.2.2-rc.5.tgz)
- Claude Code: [prompt-caching](https://code.claude.com/docs/en/prompt-caching.md), [plugins-reference](https://code.claude.com/docs/en/plugins-reference.md)
- Gemini CLI: [extensions reference](https://github.com/google-gemini/gemini-cli/blob/main/docs/extensions/reference.md), [token-caching](https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/token-caching.md)
- goose: [plugins.md](https://github.com/block/goose/blob/main/documentation/docs/guides/context-engineering/plugins.md), [cache_semantics.rs](https://github.com/block/goose/blob/main/crates/oi-kit-provider-types/src/cache_semantics.rs)
- Aider: [caching.md](https://github.com/Aider-AI/aider/blob/main/aider/website/docs/usage/caching.md), [base_coder.py](https://github.com/Aider-AI/aider/blob/main/aider/coders/base_coder.py)
- Crush: [cache_warmer.go](https://github.com/charmbracelet/crush/blob/main/internal/agent/cache_warmer.go)
- pi: [ai/README.md](https://github.com/badlogic/pi-mono/blob/main/packages/ai/README.md), [packages.md](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/packages.md)
- Qwen Code: [extension introduction](https://github.com/QwenLM/qwen-code/blob/main/docs/users/extension/introduction.md), [dashscope.ts](https://github.com/QwenLM/qwen-code/blob/main/packages/core/src/core/openaiContentGenerator/provider/dashscope.ts)
- OpenHands: [plugins.mdx](https://github.com/OpenHands/docs/blob/main/overview/plugins.mdx), [llm.py](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/llm/llm.py)
- Agent Plugins 1.0: [agent-plugins-example](https://github.com/agentplugins/agent-plugins-example/blob/main/README.md), [Google Developers Blog](https://developers.googleblog.com/en/agent-plugins-package-your-skills-tools-and-more/)

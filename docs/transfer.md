# Chuyển bộ đồ nghề sang harness khác

Một dự án làm việc với Claude Code thường có bộ đồ nghề riêng: server MCP trong `.mcp.json`, skill trong `.claude/skills`, chỉ
dẫn trong `CLAUDE.md`. Khi giao việc cho Codex hay dsh, module `transfer` của AIsdk soạn lại bộ đồ nghề đó theo cách harness kia
đọc được, trỏ vào gateway AIsdk, trong một thư mục riêng của lần chạy. Bên dùng chỉ viết một tệp cấu hình, không sửa code.

```bash
aisdk transfer --config transfer.toml
```

Lệnh in ra thư mục đã soạn, các biến cần đặt khi chạy harness (`CODEX_HOME` hoặc `DSH_HOME`) và những gì phải bỏ lại. `--json`
in kết quả dạng JSON, `--home` chọn thư mục khác. Từ Python thì dùng `aisdk.transfer.prepare(load_transfer_config(...))`.

## Cấu hình

```toml
[source]
kind = "claude-code"                 # bố cục dự án của Claude Code
path = "."                           # tính từ thư mục của tệp cấu hình

[target]
harness = "codex"                    # "codex", "dsh", hoặc tên một plugin đăng ký
model = "openai/gpt-6-luna"
effort = "low"
home = "${RUN_DIR}/codex"            # bỏ trống thì tạo thư mục tạm mới

[include]
skills = ["*"]                       # tên skill, hoặc "*" để lấy hết
mcp = ["code"]                       # tên server MCP
instructions = true                  # có chuyển CLAUDE.md không

[gateway]
url = "http://127.0.0.1:8787"
headers = { X-Run-Id = "${RUN_ID}" } # gửi trên mọi lời gọi; ${TÊN} đọc từ môi trường của lần chạy
```

Các tuỳ chọn khác của `[target]`: `sandbox` (mặc định `workspace-write`), `approval` (mặc định `never`), `network` (mặc định bật
trong sandbox). Của `[gateway]`: `key_env`, biến harness đọc khoá (mặc định `AISDK_GATEWAY_KEY`; khoá thật do gateway giữ), và
`stream_retries` (mặc định 20).

## Chuyển được gì

| Đồ nghề | Codex (đã kiểm với 0.174) | dsh (đã kiểm với 0.2.2-rc.5) |
|---|---|---|
| Server MCP stdio | `[mcp_servers.<tên>]`: `command`, `args`, `env`, `env_vars` | một hàng `dsh-mcp-client`, `transport: stdio` |
| Server MCP HTTP | `url`, `bearer_token_env_var`, `http_headers` | một hàng `dsh-mcp-client`, `transport: streamable-http` |
| Skill | chép vào `<thư mục>/skills/`, Codex đọc từ home của nó | chép vào `<thư mục>/skills/`, dsh đọc từ home của nó |
| `CLAUDE.md` | thành `<thư mục>/AGENTS.md` | không chép: dsh tự đọc `CLAUDE.md` của dự án |
| Gateway | provider `aisdk`, kiểu Responses, header, số lần thử lại | route `aisdk` của `llm-pi-ai`, kiểu Chat, header |

**Không chép bí mật.**
- Biến của server có giá trị dạng `${TÊN}`, hoặc có tên giống bí mật (key, token, secret, password, credential, auth), chỉ
  được chuyển bằng tên. Môi trường của lần chạy phải cung cấp giá trị.
- Header chứa bí mật bị bỏ, trừ token bearer được trỏ bằng tên biến.
- Mỗi chỗ như vậy là một dòng cảnh báo trong kết quả.

**Không đụng vào máy của ai.**
- Dự án nguồn chỉ được đọc.
- Thư mục của lần chạy phải mới hoặc trống, và không được là `~/.codex`, `~/.dsh`, `~/.claude`, `~/.agents` hay thư mục home.
- Nhiều lần chạy song song, mỗi lần một thư mục riêng.

## Không chuyển được

- **Hook** (chặn từng lệnh): Codex và dsh không có cơ chế tương đương. Bên giao việc tự kiểm kết quả sau khi chạy: tệp nào đã
  đổi, test có qua không.
- **Quyền chi tiết** của Claude Code: harness đích chỉ có sandbox và chế độ duyệt.
- **Subagent** (`.claude/agents`).
- Cấu hình cấp người dùng của Claude Code (ngoài dự án) không được đọc.

## Thêm harness khác

Một gói khác thêm harness đích bằng cách đăng ký, trong nhóm entry point `aisdk.transfer.targets`, một hàm
`(Toolkit, TransferConfig) -> TransferPlan`. Hàm này trả về tệp cần viết, skill cần chép và biến cần đặt (`{home}` thay cho thư
mục). Không cần sửa AIsdk:

```toml
# pyproject.toml của gói đó
[project.entry-points."aisdk.transfer.targets"]
opencode = "my_package.transfer:write_opencode"
```

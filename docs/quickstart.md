# Bắt đầu trong 5 phút

Từ lúc cài đến lúc biết một lần chạy Codex tốn bao nhiêu: cài AIsdk, bật gateway, chuyển bộ đồ nghề của dự án sang Codex, chạy
Codex, xem tiền. Cần một khoá OpenRouter trong biến `OPENROUTER_API_KEY`.

## 1. Cài

Bằng pip (Python từ 3.11), theo một bản cố định:

```bash
pip install "git+https://github.com/gunnybd02/AIsdk@v0.1.0"
```

Hoặc chỉ chạy gateway bằng Docker, build từ mã nguồn:

```bash
docker build -f docker/gateway.Dockerfile -t aisdk-gateway .
```

## 2. Bật gateway

Ghi `gateway.toml`:

```toml
listen = "127.0.0.1:8787"
upstream = "https://openrouter.ai/api"
key_env = ["OPENROUTER_API_KEY"]       # khoá đọc từ biến này, không bao giờ ghi vào tệp
ledger = ".aisdk/gateway.jsonl"
max_usd = 5.0                          # trần cho cả gateway
max_usd_per_run = 0.5                  # trần cho mỗi lần chạy, nhận ra qua header X-Run-Id

[[routes]]
match = "gpt-6-luna"
hosts = ["openai/flex"]
body = { reasoning = { effort = "low" } }
```

```bash
aisdk gateway serve --config gateway.toml
```

Với Docker, dùng cấu hình mẫu `examples/docker/gateway.toml` và chỉ mở cổng ra máy này:

```bash
docker run --rm -p 127.0.0.1:8787:8787 -e OPENROUTER_API_KEY -v "$PWD/examples/docker:/config:ro" -v "$PWD/.aisdk:/data" aisdk-gateway
```

## 3. Chuyển bộ đồ nghề sang Codex

Ghi `transfer.toml` ở gốc dự án (dự án có `.mcp.json`, `.claude/skills`, `CLAUDE.md`):

```toml
[source]
path = "."

[target]
harness = "codex"
model = "openai/gpt-6-luna"
effort = "low"

[gateway]
url = "http://127.0.0.1:8787"
headers = { X-Run-Id = "${RUN_ID}" }   # mỗi lần chạy tự xưng tên, để có trần tiền và sổ riêng
```

```bash
aisdk transfer --config transfer.toml
```

Lệnh in ra các dòng `export CODEX_HOME=...`. Chạy các dòng đó trong terminal.

## 4. Chạy Codex

```bash
RUN_ID=lan-1 codex exec "thêm hàm tính thuế vào tax.py và chạy test"
```

Mọi lời gọi model của Codex đi qua gateway: host được ghim, cache được giữ. Lần chạy `lan-1` bị chặn khi tiêu quá $0,5.

## 5. Xem tiền

```bash
aisdk gateway report --config gateway.toml --by session
```

Mỗi phiên một dòng: số lời gọi, token, phần đọc từ cache, tiền thật. Thêm `--json` để công cụ khác đọc; dạng dữ liệu được giữ ổn
định, xem [docs/contracts.md](contracts.md).

## Tiếp theo

- [docs/transfer.md](transfer.md): chuyển được gì, không chuyển được gì, dsh, thêm harness khác.
- [docs/observe.md](observe.md): bản ghi quan sát cho công cụ quy trình (AISDLC).
- [examples/gateway.toml](../examples/gateway.toml): mọi tuỳ chọn của gateway.

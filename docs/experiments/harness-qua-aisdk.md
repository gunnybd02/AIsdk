# Mỗi model qua harness của nhà sản xuất nó, đều đi qua AIsdk

Ngày: 04/12/2026. Mọi lần chạy đi theo đường **harness → gateway của AIsdk → OpenRouter → host đã ghim**, và mọi con số đọc từ sổ
của gateway, không đọc từ đầu ra riêng của từng harness. Khung chạy:
- [`tests/experiments/harnesses.py`](../../tests/experiments/harnesses.py): mô tả từng harness;
- [`tests/experiments/harness_replay.py`](../../tests/experiments/harness_replay.py): một lần chạy;
- [`tests/experiments/harness_experiment.py`](../../tests/experiments/harness_experiment.py): cả thí nghiệm.

Số liệu thô: [`harnesses/results.json`](harnesses/results.json), lần chạy thử: [`harnesses/smoke.json`](harnesses/smoke.json).
Quyết định thiết kế: [ADR 0012](../adr/0012-lop-giua-harness-provider.md).

## Cách đo

- **Bốn nhánh:**
  - `Luna · Codex`: GPT-6 Luna (ghim `openai/flex`, effort `low`) qua Codex 0.174.0 của OpenAI, kiểu API Responses;
  - `Luna · Claude Code`: cùng model, qua Claude Code, kiểu API Anthropic Messages;
  - `DeepSeek · dsh`: DeepSeek v4.1 flash (ghim `deepinfra/fp8`) qua DeepSeek Harness 0.2.2-rc.5, kiểu API OpenAI Chat;
  - `DeepSeek · Claude Code`: cùng model, qua Claude Code.
- **11 commit:** 8 commit tính năng và 3 commit refactor đã dùng ở các thí nghiệm trước. Tổng 44 lần chạy, 8 lần cùng lúc.
- **Đề bài như nhau:** test và tiêu đề commit, không chỉ tên tệp. Không harness nào chạy với cờ vượt quyền: Codex và dsh dùng
  sandbox workspace-write của chính chúng, Claude Code chấp nhận sửa tệp với shell hẹp.
- **Chấm hai cách:**
  - *Chấm chặt* là kết quả mỗi lần chạy tự ghi.
  - *Chấm công bằng* gạt ra hai lỗi của khung đo, không phải của model. Một: bộ chấm chuẩn của `2ad2b92` chạy trên cây thư mục
    không phải repo, nên một test cần repo bị bỏ qua ở đó nhưng lại chạy và qua trong mọi workspace (420 so với 419); lỗi này đã
    được sửa. Hai: test `test_a_server_that_dies_in_the_middle_of_a_call…` của MCP tự trượt 10/24 lần khi chạy 8 bản cùng lúc
    trên chính `main`, nên không tính là hồi quy.

## Kết quả theo nhánh

| Model | Harness | Đạt (chấm công bằng) | Đạt (chấm chặt) | Lời gọi | Tổng prefill | Chưa cache | Token ra | Chi phí | Thời gian | Giây mỗi lời gọi |
|---|---|---|---|---|---|---|---|---|---|---|
| Luna | Codex | 11/11 | 10/11 | 163 | 3354857 | 992 | 29690 | $0,0381 | 2210 s | 13,6 |
| Luna | Claude Code | 11/11 | 10/11 | 178 | 8026296 | 528 | 79681 | $0,0915 | 3635 s | 20,4 |
| DeepSeek | dsh | 11/11 | 9/11 | 209 | 7979475 | 433491 | 112318 | $0,0967 | 1314 s | 6,3 |
| DeepSeek | Claude Code | 11/11 | 10/11 | 187 | 7704266 | 432714 | 128045 | $0,1004 | 1549 s | 8,3 |

## Từng commit

Mỗi ô ghi: số lời gọi · thời gian · chi phí.

| Commit | Luna · Codex | Luna · Claude Code | DeepSeek · dsh | DeepSeek · Claude Code |
|---|---|---|---|---|
| `e9c3961` | 7 · 78 s · $0,00163 | 8 · 122 s · $0,00395 | 10 · 42 s · $0,00160 | 7 · 36 s · $0,00271 |
| `5a72aeb` | 13 · 143 s · $0,00382 | 19 · 277 s · $0,00770 | 21 · 72 s · $0,00690 | 13 · 88 s · $0,00660 |
| `5871a97` | 12 · 193 s · $0,00304 | 13 · 256 s · $0,00660 | 16 · 92 s · $0,00976 | 19 · 90 s · $0,00881 |
| `8ef5a5c` | 10 · 134 s · $0,00245 | 17 · 358 s · $0,00922 | 20 · 131 s · $0,01090 | 17 · 104 s · $0,00897 |
| `5d172f8` | 10 · 157 s · $0,00210 | 11 · 220 s · $0,00597 | 15 · 54 s · $0,00569 | 13 · 81 s · $0,00658 |
| `7517b0d` | 11 · 124 s · $0,00231 | 11 · 202 s · $0,00554 | 12 · 58 s · $0,00708 | 6 · 53 s · $0,00562 |
| `45424ec` | 17 · 240 s · $0,00279 | 15 · 453 s · $0,00837 | 17 · 92 s · $0,00839 | 19 · 192 s · $0,01241 |
| `9ecc934` | 23 · 282 s · $0,00538 | 27 · 628 s · $0,01472 | 24 · 238 s · $0,01635 | 27 · 294 s · $0,02054 |
| `937bd94` | 18 · 297 s · $0,00614 | 30 · 498 s · $0,01683 | 34 · 159 s · $0,01532 | 30 · 190 s · $0,01210 |
| `789f9f0` | 29 · 356 s · $0,00589 | 19 · 419 s · $0,00988 | 29 · 212 s · $0,01159 | 24 · 288 s · $0,01242 |
| `2ad2b92` | 13 · 205 s · $0,00259 | 8 · 202 s · $0,00274 | 11 · 165 s · $0,00313 | 12 · 133 s · $0,00367 |

## Trả lời

**1. Chạy qua harness của nhà sản xuất được không? Được, và cả hai đều đi qua AIsdk mà không phải sửa harness.**
- Codex chỉ cần một model provider trỏ `base_url` vào gateway, kiểu API `responses`.
- dsh chỉ cần một route pi-ai trỏ `baseURL` vào gateway, kiểu API `openai-completions`.
- Theo chấm công bằng, cả bốn nhánh đạt 11/11.

**2. Luna qua Codex tốt hơn hẳn qua Claude Code.**
- Rẻ hơn **58%**: $0,0381 so với $0,0915. Con số của Codex là tối thiểu, vì 25 lời gọi không có giá (xem bên dưới). Nếu tính cả
  chúng theo giá trung bình, Codex khoảng $0,0450, vẫn rẻ hơn **51%**.
- Nhanh hơn **39%** tổng thời gian.
- Gửi ít hơn **2,4 lần** token prefill: trung bình 20582 token mỗi lời gọi, so với 45092. System prompt và định nghĩa công cụ của
  Codex gọn hơn nhiều so với của Claude Code.
- Viết ra ít hơn **2,7 lần** token.
- Qua Claude Code, mỗi phiên còn có 3 lời gọi bị từ chối vì "deferred tools", kiểu công cụ chỉ model Anthropic nhận.

**3. DeepSeek qua dsh và qua Claude Code gần như ngang nhau.**
- dsh rẻ hơn **4%**, nhanh hơn **15%**, nhưng nhiều lời gọi hơn **12%**.
- Prefill mỗi lời gọi gần bằng nhau: 38179 so với 41199 token.
- Với DeepSeek, harness nào cũng được.

**4. Những chỗ hỏng mà thí nghiệm lộ ra:**
- **25/163 lời gọi của Codex (15%) không có giá.** Luồng Responses của chúng kết thúc mà không có `response.completed`, nên gateway
  không đọc được usage. Host của những lời gọi này chỉ còn là `tier:auto`, tức tier được yêu cầu chứ không phải tier đã phục vụ.
- **OpenRouter không nêu host trong Responses API.** Gateway dùng `service_tier` thay thế: `tier:flex` cho biết lời gọi đã lên đúng
  host flex.
- **Sandbox của Codex chặn cả mạng nội bộ**, làm pytest treo vì test của repo mở server ở `127.0.0.1`. Phải bật `network_access`
  trong sandbox workspace-write. Quyền ghi vẫn chỉ giới hạn trong workspace.
- **Một test MCP của AIsdk chập chờn** khi chạy song song: một lỗi thật, cần sửa.

## Khuyến nghị

1. **Luna dùng qua Codex** và trỏ vào gateway của AIsdk: rẻ hơn khoảng một nửa và nhanh hơn so với qua Claude Code.
2. **DeepSeek dùng qua harness nào cũng được.** dsh nhanh hơn một chút.
3. **So sánh harness hay model thì đọc số từ sổ của gateway** (`aisdk gateway report --by session`), không đọc từ đầu ra riêng của
   từng harness. Đó là cách đo không bị khoá vào harness.
4. **Việc nên làm tiếp trong gateway:** ghi lời gọi kết thúc mà không có usage, kèm sự kiện cuối cùng, để biết vì sao và để báo
   phần chi phí còn thiếu.

## Giới hạn

- Mỗi tổ hợp chỉ chạy một lần, trên 11 commit. Đây là chiều hướng, không phải thống kê.
- Chi phí của Codex là con số tối thiểu, vì 25 lời gọi không có giá.
- 8 lần chạy cùng lúc làm máy tải nặng. Cả bốn nhánh chịu như nhau, nhưng thời gian tuyệt đối dài hơn khi chạy một mình.
- dsh là bản xem trước. Cấu hình ở đây đúng với bản 0.2.2-rc.5.

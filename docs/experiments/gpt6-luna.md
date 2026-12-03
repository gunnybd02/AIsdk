# Đo GPT-6 Luna (host flex): làm việc được không, effort nào, có cần cầm tay chỉ việc, có làm phụ tá cho Claude được không

Ngày: 03/12/2026. Model: `openai/gpt-6-luna`, ghim host `openai/flex` qua gateway của AIsdk. Giá host này: $0,05 vào, $0,25 ra, $0,005 đọc cache
cho mỗi triệu token. Harness: Claude Code thật. Khung chạy: [`tests/experiments/cc_replay.py`](../../tests/experiments/cc_replay.py) và
[`tests/experiments/luna_assistant.py`](../../tests/experiments/luna_assistant.py). Số liệu thô: [`luna/results.json`](luna/results.json),
[`luna/assistant.json`](luna/assistant.json).

## Cách đo

- **Việc giao:** đúng 8 commit đã dùng để đo DeepSeek ([báo cáo](deepseek-claude-code.md)). Mỗi commit được lùi về commit cha, giữ lại test
  của chính nó, và được chấm bằng test có sẵn.
- **Ba nhóm, chạy song song:**
  - `low`: effort low;
  - `high`: effort high;
  - `low+hints`: effort low, đề bài có thêm danh sách tệp cần sửa (cầm tay chỉ việc thêm một chút).
- Effort được đặt bằng `body` của route trong gateway, nên không phải sửa Claude Code.
- **Phụ tá cho Claude:** Claude Haiku làm agent chính trong Claude Code, trên 2 commit. Hai cách:
  - Claude Haiku làm một mình;
  - Claude Haiku giao phần viết code cho subagent `implementer` chạy bằng Luna, rồi tự chạy lại test.

## Kết quả theo nhóm (24 lần chạy)

| Nhóm | Đạt | Chi phí 8 commit | Thời gian | Lượt | Token ra | Cache trúng | Claude Code tự báo |
|---|---|---|---|---|---|---|---|
| low | 8/8 | $0,072059 | 2195,0 s | 141 | 70988 | 93,4% | $4,65 |
| high | 8/8 | $0,070181 | 2182,6 s | 130 | 75753 | 92,8% | $4,61 |
| low+hints | 8/8 | $0,054801 | 1793,8 s | 101 | 65937 | 90,1% | $3,77 |

Để so: DeepSeek trên cùng 8 commit tốn $0,13156 trong 1044,1 s khi không ghim host, và $0,08039 trong 1044,6 s khi ghim DeepInfra.

## Từng commit

Mỗi ô ghi: số lượt · thời gian · chi phí.

| Commit | low | high | low+hints |
|---|---|---|---|
| `e9c3961` | 6 · 50,4 s · $0,002841 | 7 · 67,0 s · $0,002542 | 6 · 49,6 s · $0,002440 |
| `5a72aeb` | 25 · 251,7 s · $0,011273 | 18 · 215,4 s · $0,007363 | 12 · 158,1 s · $0,005796 |
| `5871a97` | 22 · 351,6 s · $0,010392 | 18 · 303,1 s · $0,009905 | 16 · 278,9 s · $0,007618 |
| `8ef5a5c` | 18 · 282,9 s · $0,009052 | 15 · 235,9 s · $0,008204 | 15 · 236,7 s · $0,008495 |
| `5d172f8` | 10 · 156,8 s · $0,004687 | 11 · 146,8 s · $0,004782 | 9 · 136,5 s · $0,004506 |
| `7517b0d` | 10 · 140,0 s · $0,004976 | 16 · 213,1 s · $0,007637 | 9 · 151,2 s · $0,005527 |
| `45424ec` | 16 · 365,2 s · $0,009577 | 14 · 372,5 s · $0,009639 | 13 · 306,3 s · $0,008098 |
| `9ecc934` | 34 · 596,4 s · $0,019260 | 31 · 628,8 s · $0,020109 | 21 · 476,5 s · $0,012321 |

## Phụ tá cho Claude (Claude Haiku làm chính)

| Commit | Cách | Đạt | Thời gian | Chi phí | Trong đó Claude | Trong đó Luna |
|---|---|---|---|---|---|---|
| `5a72aeb` | Claude một mình | có | 57,3 s | $0,011730 | $0,011730 | $0 |
| `5a72aeb` | Claude giao cho Luna | có | 251,9 s | $0,010284 | $0,005829 | $0,004455 |
| `45424ec` | Claude một mình | có | 119,7 s | $0,019445 | $0,019445 | $0 |
| `45424ec` | Claude giao cho Luna | có | 447,5 s | $0,013894 | $0,006607 | $0,007287 |

## Trả lời bốn câu hỏi

**1. Làm việc được không? Được.** 24/24 lần đạt, không có hồi quy, và lần nào cũng sửa đủ các tệp mà commit gốc đã sửa. Luna rẻ hơn DeepSeek
không ghim host khoảng **45%**, rẻ hơn DeepSeek ghim host khoảng 10%. Nhưng Luna **chậm hơn khoảng 2,1 lần**: trung bình 15,6 giây mỗi lượt,
so với 6,2 giây của DeepSeek. Chỗ chậm là host flex, không phải số lượt.

**2. Effort nào? `low` là đủ.** `high` cho cùng kết quả: chi phí chỉ khác 2,6%, thời gian gần như bằng nhau, token ra nhiều hơn 6,7% và số lượt ít
hơn một chút. Không đáng bật `high` cho loại việc này. `minimal` mới được thử trên câu hỏi ngắn (trả lời đúng), chưa thử trên việc sửa code.

**3. Có cần cầm tay chỉ việc không? Không bắt buộc, nhưng chỉ tên tệp cần sửa thì có lợi rõ.**
- Chỉ cần đưa test và tiêu đề của việc là đạt 8/8.
- Thêm danh sách tệp cần sửa thì rẻ hơn **24%**, nhanh hơn 18%, ít lượt hơn 28%, và không lần nào sửa thừa tệp.
- Lợi nhất ở những việc phải nối nhiều tệp: `5a72aeb` giảm từ 25 xuống 12 lượt, `9ecc934` từ 34 xuống 21 lượt.
- Nên đưa cho Luna: **tiêu chí xong việc** (test, hoặc ví dụ đầu vào và đầu ra), **tiêu đề việc**, và **các tệp sẽ phải sửa** nếu bạn biết. Không
  cần chia nhỏ từng bước.

**4. Làm phụ tá cho Claude được không? Được, rẻ hơn nhưng chậm hơn nhiều.**
- Cả hai commit đều đạt khi Claude giao việc cho Luna.
- Chi phí giảm **12,3%** (`5a72aeb`) và **28,6%** (`45424ec`) so với Claude Haiku làm một mình.
- Nhưng chậm hơn **4,4 lần** và **3,7 lần**.
- Một bẫy quan trọng: trong tệp subagent phải ghi **tên model đầy đủ** (`model: openai/gpt-6-luna`). Ở lần chạy đầu, tệp ghi `model: haiku` và
  `ANTHROPIC_DEFAULT_HAIKU_MODEL` trỏ sang Luna, nhưng Claude Code vẫn chạy subagent bằng chính Claude Haiku. Khi đó giao việc chỉ tốn thêm.
- Ở đây agent chính là Claude Haiku, vốn đã rẻ. Nếu agent chính là Claude Sonnet hay Opus thì khoản tiết kiệm nhiều khả năng lớn hơn, nhưng
  chưa đo.

## Điều khác thấy được

- **Lỗi 400 vô hại ở đầu mỗi phiên:** mỗi lần chạy có đúng 3 lời gọi bị từ chối: "Deferred custom tools are only supported on Anthropic models…".
  Claude Code thử dùng định nghĩa công cụ nạp sau (deferred tools), kiểu này chỉ model Anthropic nhận. Sau đó Claude Code tự gửi lại theo cách
  thường. Không mất tiền. Gateway ghi được lý do này vào sổ nhờ lát này.
- **Con số Claude Code tự báo vẫn sai:** $4,65 cho phần thật tốn $0,072, tức khoảng 64 lần.
- Cache trúng 90–93% ở mọi nhóm: OpenAI tự cache, và ghim host flex giữ cache ổn định.

## Khuyến nghị

1. Dùng Luna flex cho việc **không gấp**: việc chạy nền, việc chạy hàng loạt, phụ tá viết code cho Claude.
2. Để effort ở **`low`**. Đặt bằng route của gateway: `body = { reasoning = { effort = "low" } }`.
3. Giao việc kèm **tiêu chí xong việc và các tệp cần sửa**.
4. Làm subagent cho Claude Code: ghi `model: openai/gpt-6-luna` trong tệp `.claude/agents/*.md`, không dùng bí danh.
5. Việc cần nhanh thì dùng DeepSeek ghim host, hoặc host Fast của Luna (giá gấp 4, chưa đo).

## Giới hạn

- Mỗi tổ hợp chỉ chạy một lần, phụ tá chỉ thử trên 2 commit. Đây là chiều hướng, không phải thống kê.
- Chưa đo host Fast, chưa đo `minimal` và `medium` trên việc thật, chưa đo GPT-6 Sol.
- Test được đưa cho model xem, giống thí nghiệm DeepSeek.

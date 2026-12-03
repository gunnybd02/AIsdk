# ADR 0011: Nhiều agent, subagent dùng chung với Claude Code, cache không nổ bill

Trạng thái: đã chấp nhận (lát 11). Ngày: 03/12/2026.

## Bối cảnh

Bài toán 14 ("chia việc cho nhiều agent") chưa có lời giải. Đây cũng là chỗ dễ làm nổ hoá đơn nhất, vì ba lý do:

- Mỗi agent con bắt đầu với một ngữ cảnh mới, nên cache lạnh.
- Ghi cache cũng mất tiền: với Claude, ghi cache đắt hơn đọc thường khoảng 1,25 lần. Nếu ghi mà không bao giờ đọc lại thì chỉ tốn thêm.
- Không có gì cộng tiền của con vào trần của cha.

Ngoài ra, nhóm dùng Claude Code đã có sẵn subagent trong `.claude/agents/*.md`. Viết lại lần hai cho AIsdk thì hai bản sẽ dần lệch nhau.

## Quyết định

**1. Một công cụ `delegate` cho mọi agent con**, giống công cụ Task của Claude Code. Tham số `agent` là một enum gồm tên các con, kèm `task` và
`context`. Agent cha chỉ có một định nghĩa công cụ dù có bao nhiêu con, nên prompt của cha ngắn và giữ nguyên qua các lần gọi; đó là điều
cache cần. Các lời gọi `delegate` trong cùng một câu trả lời chạy song song, tối đa `max_parallel` con cùng lúc (mặc định 4; con thứ 5 phải
chờ). Con nào có `output` thì trả về dữ liệu có cấu trúc theo lát 10.

**2. Con chỉ thấy phần việc được giao.** Mỗi con chỉ nhận `task` và `context`, không bao giờ nhận hội thoại của cha. System prompt và danh
sách công cụ của con cố định theo định nghĩa. Mặc định con không có công cụ nào; nó chỉ được những công cụ mà định nghĩa của nó nêu tên.

**3. Tiền của con là tiền của cha.**
- Chi phí của con được cộng vào usage của cha (sự kiện `SubagentFinished` mang theo usage, rồi đi vào state qua `ToolsReturned`). Vì vậy
  trần của cha chặn được cả con.
- Mỗi lần gọi con có trần riêng: lấy số nhỏ hơn giữa `max_usd` của con và phần của nó trong số tiền cha còn lại.
- Các con được giao trong cùng một câu trả lời chia đều số tiền còn lại và giữ phần của mình trong lúc chạy (`Purse`). Phần không dùng hết
  được trả lại khi con xong.
- `max_depth` (mặc định 1) chặn đệ quy: mặc định con không được giao tiếp việc cho agent khác.

**4. Cache theo từng con.**
- Khoá cache của một con là tên của nó (`subagent:<name>`), không phải mã lần chạy. Nhờ vậy các lần gọi cùng một con có cùng phần đầu
  prompt và gửi cùng một khoá.
- Đặt `cache = "none"` cho con chỉ gọi một lần: không đặt dấu cache, không gửi khoá, nên không phải trả phí ghi cache.

**5. Dùng chung định nghĩa với Claude Code.**
- AIsdk đọc thẳng tệp `.claude/agents/*.md` (`multiagent.agents_dir`): phần đầu tệp có `name`, `description`, `tools`, `model`, phần còn
  lại là system prompt. Không cần thư viện YAML.
- Tên công cụ của Claude Code (`Read`, `Grep`…) được đổi sang tên công cụ của AIsdk qua `tool_map`.
- Bí danh model (`haiku`, `sonnet`, `opus`) được đổi qua `model_map`; `inherit` nghĩa là dùng model của cha.
- Tệp không có dòng `tools` thì con được dùng mọi công cụ của cha, giống Claude Code.
- Khoá nào AIsdk không dùng (ví dụ `color`) thì được ghi vào cảnh báo, không âm thầm bỏ qua.
- Tệp mẫu nằm ở [`examples/agents/`](../../examples/agents/); chép sang `.claude/agents/` là Claude Code dùng được ngay.

**6. Khi chính Claude Code gọi subagent của nó, gateway tách sổ theo agent.**
- Mỗi dòng sổ có thêm `system_hash` và `agent`.
- Agent của cùng một harness thường bắt đầu system prompt giống nhau. Claude Code ở chế độ `-p` mở đầu bằng một dòng
  `x-anthropic-billing-header: …` rồi đến cùng một câu giới thiệu. Vì vậy gateway đặt tên agent mới bằng dòng đầu tiên mà các agent trước
  chưa có. Với subagent, đó là câu đầu trong phần hướng dẫn riêng của nó.
- `aisdk gateway report --by agent` in tổng theo từng agent.

## Kết quả thật (`tests/live/test_subagents_live.py`, OpenRouter, đều đạt)

**A. Cha giao 2 con song song** (DeepSeek; con `stocker` có công cụ `stock`, con `pricer` có công cụ `price`):
- Trả lời đúng: "There are 7 units of coffee in stock, priced at $9.00 each."
- `pricer` 2 lời gọi, $0,000301; `stocker` 2 lời gọi, $0,000055.
- Hai con hết $0,000356, nằm trong tổng $0,000769 của cả lần chạy.

**B. Gọi một con 4 lần, system prompt dài khoảng 5.000 token:**

| Model | Cách | Lời gọi 1 | Lời gọi 2 | Lời gọi 3 | Lời gọi 4 | Tổng |
|---|---|---|---|---|---|---|
| Claude Haiku | `cache = "auto"` (ghi 5041 rồi đọc 5028 token) | $0,00063263 | $0,00005921 | $0,0000795 | $0,00006168 | $0,000833 |
| Claude Haiku | `cache = "none"` | $0,00050688 | $0,00052618 | $0,00050688 | $0,00052569 | $0,002066 |
| DeepSeek | khoá theo tên con (cả 4 lần ở 1 host: Morph) | $0,00022357 | $0,00021894 | $0,00006346 | $0,00005883 | $0,000565 |
| DeepSeek | khoá mới mỗi lần (3 host: Fireworks, DeepInfra, River) | $0,00055064 | $0,0003516 | $0,00044099 | $0,00003218 | $0,001375 |

- **Claude:** qua 4 lần gọi, có cache rẻ hơn **2,5 lần**. Nhưng lời gọi đầu đắt hơn không cache khoảng **25%** vì phải trả phí ghi cache. Nên
  con chỉ gọi một lần thì đặt `cache = "none"`.
- **DeepSeek:** khoá cache theo tên con giữ cả 4 lần trên một host và rẻ hơn **2,4 lần** so với khoá mới mỗi lần. Khoá mới mỗi lần thì nhảy
  qua 3 host, trả giá của từng host và gần như không trúng cache.

**C. Claude Code thật qua gateway** (DeepSeek, ghim `deepinfra/fp8`), với subagent `reviewer` chép từ `examples/agents/`:
- Sổ tách được hai agent:
  - agent chính: 4 lời gọi, trúng cache 75%, $0,001456;
  - `You review code. List at most three problems…`: 2 lời gọi, trúng cache 90%, $0,000232.
- Tổng $0,001688.
- Lần chạy đầu cho thấy dòng đầu system prompt của Claude Code là header tính tiền, rồi đến một câu giới thiệu chung cho mọi agent. Từ đó mới
  có cách đặt tên ở quyết định 6.

## Khuyến nghị để không nổ bill

1. Dùng **một** công cụ giao việc cho mọi con, không làm một công cụ cho mỗi con.
2. **Khoá cache theo tên con** (mặc định của AIsdk). Với model tự cache như DeepSeek, cách này giữ các lần gọi trên một host; đo được rẻ hơn
   2,4 lần.
3. **Con gọi từ 2 lần trở lên thì để cache bật; con gọi đúng 1 lần thì đặt `cache = "none"`** (với Claude, ghi cache mà không đọc lại đắt
   hơn 25%).
4. Đặt `max_usd` cho từng con và trần cho cha. Các con chạy song song tự chia nhau phần tiền còn lại.
5. Chỉ đưa cho con phần việc và ngữ cảnh nó cần, không đưa cả hội thoại.
6. Subagent của Claude Code: cho Claude Code chạy qua gateway (ghim host, có trần), xem `aisdk gateway report --by agent` để biết subagent
   nào tốn tiền. Dùng model rẻ cho subagent bằng bí danh (`model: haiku`, rồi `ANTHROPIC_DEFAULT_HAIKU_MODEL` trỏ tới model rẻ).

## Đánh đổi và chưa làm

- **Chưa có handoff** (chuyển hẳn quyền điều khiển cuộc hội thoại sang agent khác) và **giao thức agent với agent** (bài 15).
- `max_steps` của cha chỉ đếm lời gọi model của chính cha; lời gọi của con được giới hạn bằng `max_steps` riêng của con.
- Một lời gọi model không dừng được giữa chừng, nên con có thể vượt trần của nó một khoản bằng chi phí của lời gọi cuối.
- Nếu không biết giá (model không báo giá) thì trần `max_usd` được coi là đã chạm, giống mọi lần chạy khác.
- Cách đặt tên agent trong sổ gateway dựa vào thứ tự xuất hiện: agent nào được thấy trước thì được đặt tên bằng dòng đầu chung.
- Mẫu đo nhỏ: mỗi cách chạy một lần.

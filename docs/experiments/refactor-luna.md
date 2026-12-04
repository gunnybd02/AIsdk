# Giao commit refactor cho GPT-6 Luna (flex) và DeepSeek: cần cầm tay chỉ việc đến đâu

Ngày: 04/12/2026. Harness: Claude Code thật, đi qua gateway của AIsdk. Khung chạy:
[`tests/experiments/cc_replay.py`](../../tests/experiments/cc_replay.py) và
[`tests/experiments/refactor_replay.py`](../../tests/experiments/refactor_replay.py). Số liệu thô: [`refactor/results.json`](refactor/results.json).

## Cách đo

- **Hai model:**
  - `Luna`: `openai/gpt-6-luna`, ghim host `openai/flex`, effort `low` (mức đã khuyến nghị trong [báo cáo trước](gpt6-luna.md));
  - `DeepSeek`: `deepseek/deepseek-v4.1-flash-1017`, ghim host `deepinfra/fp8`.
- **Ba commit refactor của chính repo này.** Test của chúng là luật kiến trúc, không phải hành vi:
  - `937bd94`: gỡ vòng import, chuyển phần đọc tệp (skills, subagent) sang adapters, đo thời gian bằng `Clock`. 94 test, cả 94 đỏ trước commit.
  - `789f9f0`: gộp 8 cặp hàm trùng thân. 5 test, 1 đỏ trước commit.
  - `2ad2b92`: sạch lỗi ruff và mypy. 419 test, 1 đỏ trước commit.
- **Ba mức chỉ dẫn:**
  - `task`: test và tiêu đề commit, như các thí nghiệm trước;
  - `files`: thêm tên các tệp src mà commit gốc sửa;
  - `how`: thêm cả phần thân của commit gốc, tức tác giả đã làm như thế nào. Mức này gần như đưa luôn lời giải.
- 2 model × 3 mức × 3 commit = 18 lần chạy, chạy song song 6 luồng.
- Mỗi lần chạy được chấm bằng toàn bộ test của commit gốc, cộng điều kiện không có hồi quy.

## Kết quả theo model và mức chỉ dẫn

| Model | Mức | Đạt | Lượt | Thời gian | Chi phí | Token ra |
|---|---|---|---|---|---|---|
| Luna | task | 3/3 | 80 | 1124 s | $0,0391 | 33844 |
| Luna | files | 2/3 | 72 | 1165 s | $0,0392 | 36862 |
| Luna | how | 2/3 | 89 | 1181 s | $0,0475 | 33098 |
| DeepSeek | task | 2/3 | 134 | 756 s | $0,0501 | 60378 |
| DeepSeek | files | 3/3 | 100 | 838 s | $0,0442 | 55987 |
| DeepSeek | how | 3/3 | 132 | 759 s | $0,0514 | 56667 |

## Từng lần chạy

Mỗi ô ghi: đạt hay không · số lượt · thời gian · chi phí.

| Model | Mức | `937bd94` | `789f9f0` | `2ad2b92` |
|---|---|---|---|---|
| Luna | task | đạt · 19 · 343 s · $0,01279 | đạt · 50 · 543 s · $0,02101 | đạt · 11 · 238 s · $0,00526 |
| Luna | files | không · 26 · 296 s · $0,01538 | đạt · 33 · 609 s · $0,01762 | đạt · 13 · 260 s · $0,00617 |
| Luna | how | không · 2 · 18 s · $0,00148 | đạt · 74 · 926 s · $0,04140 | đạt · 13 · 237 s · $0,00458 |
| DeepSeek | task | đạt · 49 · 264 s · $0,02298 | đạt · 44 · 247 s · $0,01656 | không · 41 · 246 s · $0,01055 |
| DeepSeek | files | đạt · 38 · 303 s · $0,01943 | đạt · 30 · 235 s · $0,01495 | đạt · 32 · 300 s · $0,00980 |
| DeepSeek | how | đạt · 42 · 230 s · $0,01900 | đạt · 67 · 304 s · $0,02660 | đạt · 23 · 225 s · $0,00585 |

**Ba lần không đạt, và cả ba đều không phải do model viết code sai:**

1. **Luna, `files`, `937bd94`: lỗi hạ tầng.** Ở lượt thứ 26, host trả về câu trả lời rỗng ("API returned an empty or malformed
   response (HTTP 200)"), và Claude Code dừng với mã 1. Lúc đó Luna đã sửa đúng 7 tệp.
2. **Luna, `how`, `937bd94`: dừng sau 2 lượt để xin phép dùng skill.** Claude Code có sẵn skill `claude-api`, kích hoạt khi
   repo có code Anthropic. Luna gọi skill đó, nhưng lần chạy không cho phép công cụ `Skill`. Thay vì làm tiếp, Luna dừng và viết:
   "please allow `Skill(claude-api)` and ask me to continue".
   - Luna gọi `Skill` ở 8/9 lần chạy; DeepSeek không gọi lần nào.
   - Ở 7 lần còn lại, Luna bị từ chối rồi vẫn làm tiếp bình thường.
3. **DeepSeek, `task`, `2ad2b92`: qua hết test nhưng sửa ngoài phạm vi.** Đề bài chỉ cho sửa `src/`, nhưng DeepSeek thêm một tệp
   `conftest.py` ở gốc repo để sửa lỗi git trong sandbox.
   - Lỗi git đó là lỗi của khung chạy: `child_env` bỏ các biến `GIT_CONFIG_KEY_*` (vì tên có chữ KEY) nhưng giữ `GIT_CONFIG_COUNT`.
   - Sau khi sửa, một test git vốn bị bỏ qua lại chạy, nên số test qua là 420 thay vì 419. Bộ chấm phát hiện chênh lệch đó và tính
     là không đạt.

## Trả lời

**1. Luna có làm refactor được không? Được.**
- Chỉ cần đề bài và test, Luna đạt cả 3/3 commit.
- Hai lần không đạt của Luna đến từ host flex và từ một skill của Claude Code, không phải từ code nó viết.
- Luna ít lượt hơn DeepSeek: 241 so với 366 lượt.
- Luna rẻ hơn khoảng **14%**: $0,1257 so với $0,1457.
- Nhưng Luna chậm hơn **1,5 lần** về tổng thời gian: 14,4 giây mỗi lượt, so với 6,4 giây của DeepSeek.

**2. Cần cầm tay chỉ việc đến đâu? Với refactor có test làm luật thì chỉ cần đề bài và test.**
- **Thêm tên tệp (`files`):**
  - giúp DeepSeek: 134 → 100 lượt, rẻ hơn 12%;
  - với Luna gần như không đổi: 80 → 72 lượt, chi phí bằng nhau.
- **Thêm cả thân commit gốc (`how`):**
  - không giúp, còn đắt hơn ở `789f9f0` với cả hai model (Luna 74 lượt và $0,0414; DeepSeek 67 lượt);
  - lý do: thân commit tả toàn bộ phần refactor gốc (module HTTP chung, lớp cơ sở cho kho tệp, mixin), nhiều hơn mức test đòi hỏi,
    nên model làm nhiều việc hơn. Chỉ dẫn quá chi tiết làm phạm vi việc rộng ra.

**3. So với DeepSeek?**
- **Chất lượng ngang nhau:** 7/9 so với 8/9.
- **DeepSeek:** cần thêm tên tệp mới đạt chắc, và có lần làm vượt phạm vi để sửa môi trường.
- **Luna:** làm đúng phạm vi hơn và ít lượt hơn, nhưng nhạy với chuyện bên ngoài (host flex, skill của harness), và chậm.

## Khuyến nghị

1. **Giao refactor cho Luna:** đưa đề bài và test, thêm tên tệp nếu biết. Không cần dán cách làm.
2. **Chạy Luna trong Claude Code:** chặn hẳn công cụ `Skill` (`--disallowedTools Skill`) hoặc cho phép nó. Đừng để ở trạng thái bị
   hỏi, vì Luna có thể dừng lại chờ.
3. **Việc gấp dùng DeepSeek ghim host:** nhanh gấp khoảng 2,2 lần mỗi lượt. Nên kèm tên tệp, và dặn rõ không sửa ngoài `src/`.
4. **Khung chạy:** cần sửa `child_env` để bỏ luôn `GIT_CONFIG_COUNT` khi đã bỏ các `GIT_CONFIG_KEY_*`.

## Giới hạn

- Mỗi tổ hợp chỉ chạy một lần, trên 3 commit. Đây là chiều hướng, không phải thống kê.
- Test được đưa cho model xem, giống các thí nghiệm trước. Với refactor, test chính là luật kiến trúc, nên đó vốn đã là một kiểu
  cầm tay chỉ việc.
- Không đo mức effort khác của Luna, cũng không đo host Fast.

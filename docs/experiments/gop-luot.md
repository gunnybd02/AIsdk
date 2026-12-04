# Gộp lượt: nhắc model gọi một lần những gì nó đã biết cần làm

Ngày: 04/12/2026. Model: `deepseek/deepseek-v4.1-flash-1017`, ghim host `deepinfra/fp8` qua gateway của AIsdk. Harness: Claude Code
thật. Khung chạy: [`tests/experiments/cc_replay.py`](../../tests/experiments/cc_replay.py) và
[`tests/experiments/batching.py`](../../tests/experiments/batching.py). Số liệu thô: [`batching/results.json`](batching/results.json).

## Câu hỏi

Mỗi lượt gọi model gửi lại toàn bộ ngữ cảnh (ở đây 11k đến 50k token). Vậy nếu model sửa 3 tệp trong một lượt, thay vì một tệp
mỗi lượt, thì có rẻ và nhanh hơn không? Có làm sai nhiều hơn không?

## Cách đo

- **Việc giao:** đúng 8 commit đã dùng cho các thí nghiệm trước ([DeepSeek](deepseek-claude-code.md), [Luna](gpt6-luna.md)). Mỗi
  commit được lùi về commit cha, giữ lại test của chính nó, và được chấm bằng test có sẵn.
- **Hai nhóm, chỉ khác nhau một câu trong đề bài:**
  - `không nhắc`: đề bài như các lần trước;
  - `có nhắc`: thêm vào cuối đề bài câu sau.

    > When you already know several edits or several files to read, make them in one reply, as several tool calls at once, instead of one per reply.
- Câu nhắc không bảo chạy test ít đi và không chỉ tên tệp, để chỉ đo đúng một yếu tố.
- **Mỗi nhóm chạy 2 lần** trên cả 8 commit, tổng 32 lần chạy. Bốn chuỗi chạy cùng lúc, nên cả hai nhóm chịu cùng tải của host.
- Ngoài đạt hay không, số lượt, chi phí và thời gian, còn đo:
  - số lời gọi công cụ trên mỗi lượt có gọi công cụ;
  - tỷ lệ lượt sửa có từ 2 lệnh sửa trở lên;
  - số lần chạy pytest.

## Kết quả theo nhóm và lần chạy (32 lần chạy)

| Nhóm | Lần | Đạt | Chi phí | Thời gian | Lượt | Lời gọi mỗi lượt | Lượt sửa có từ 2 lệnh sửa | Lần chạy test | Token ra | Cache trúng |
|---|---|---|---|---|---|---|---|---|---|---|
| không nhắc | 1 | 8/8 | $0,0843 | 1297 s | 158 | 1,62 | 24% | 30 | 123409 | 95,7% |
| không nhắc | 2 | 8/8 | $0,0774 | 1132 s | 131 | 1,86 | 32% | 27 | 105892 | 94,1% |
| có nhắc | 1 | 8/8 | $0,0741 | 1183 s | 110 | 2,16 | 50% | 24 | 110377 | 92,7% |
| có nhắc | 2 | 8/8 | $0,0754 | 1222 s | 128 | 1,93 | 30% | 31 | 108311 | 94,1% |

Cộng hai lần của mỗi nhóm, so có nhắc với không nhắc:

- **Lượt:** 289 → 238, ít hơn **17,6%**.
- **Chi phí:** $0,1617 → $0,1495, rẻ hơn **7,5%**.
- **Thời gian:** 2429 s → 2405 s, nhanh hơn **1,0%**.
- **Token ra:** ít hơn 4,6%.

## Từng commit

Mỗi ô ghi: số lượt · chi phí.

| Commit | Không nhắc, lần 1 | Không nhắc, lần 2 | Có nhắc, lần 1 | Có nhắc, lần 2 |
|---|---|---|---|---|
| `e9c3961` | 6 · $0,00218 | 6 · $0,00231 | 9 · $0,00294 | 7 · $0,00232 |
| `5a72aeb` | 37 · $0,01225 | 26 · $0,01016 | 19 · $0,00878 | 26 · $0,01116 |
| `5871a97` | 23 · $0,00963 | 26 · $0,01338 | 18 · $0,00904 | 26 · $0,01036 |
| `8ef5a5c` | 16 · $0,00864 | 17 · $0,00821 | 16 · $0,00939 | 12 · $0,00757 |
| `5d172f8` | 11 · $0,00560 | 14 · $0,00687 | 9 · $0,00520 | 10 · $0,00502 |
| `7517b0d` | 8 · $0,00604 | 11 · $0,00597 | 8 · $0,00808 | 6 · $0,00697 |
| `45424ec` | 20 · $0,01675 | 10 · $0,01111 | 11 · $0,01460 | 17 · $0,01422 |
| `9ecc934` | 37 · $0,02326 | 21 · $0,01939 | 20 · $0,01612 | 24 · $0,01777 |

## Trả lời

**1. Model có làm theo không? Có, vừa phải.**
- Số lời gọi trên mỗi lượt có gọi công cụ tăng từ 1,73 lên **2,04**.
- Tỷ lệ lượt sửa có từ 2 lệnh sửa tăng từ 27% lên **39%**.
- Không có câu nhắc, Claude Code với DeepSeek cũng đã tự gộp một phần.

**2. Có bớt lượt không? Có, khoảng 18%, nhưng mẫu nhỏ.**
- Ít lượt hơn ở 7/8 commit.
- Hai lần chạy của cùng một nhóm đã chênh nhau tới 15–19% số lượt.
- Hai khoảng không chồng lên nhau: nhóm có nhắc 110–128 lượt, nhóm không nhắc 131–158 lượt. Vậy chênh lệch nhiều khả năng là
  thật, nhưng chỉ cỡ bằng độ dao động.

**3. Có rẻ hơn không? Có, khoảng 7,5%, và không phân biệt được với dao động.**
- Chi phí của hai lần không nhắc đã chênh nhau 8,6%.
- Chỉ rẻ hơn ở 4/8 commit. Ở hai commit nhỏ (`e9c3961`, `7517b0d`), có nhắc lại đắt hơn.
- Tiền giảm ít hơn số lượt vì mỗi lượt bớt đi vốn là lượt rẻ: nó chủ yếu đọc lại ngữ cảnh từ cache. Phần đắt là kết quả công cụ
  mới đưa vào và token ra, mà hai phần này gần như không đổi. Chi phí trung bình mỗi lượt vì thế tăng từ 560 lên 628 phần triệu đô.

**4. Có nhanh hơn không? Không.** Tổng thời gian gần như bằng nhau, vì mỗi lượt làm nhiều việc hơn: trung bình 10,1 giây mỗi
lượt, so với 8,4 giây khi không nhắc.

**5. Có làm sai thêm không? Không.** Cả 32/32 lần chạy đều đạt, không có hồi quy.

## Khuyến nghị

1. Câu nhắc gộp lượt vô hại và rẻ: có thể đưa vào system prompt của agent. Nhưng đừng trông đợi nhiều: khoảng 18% lượt, và chưa
   tới 10% tiền.
2. Những thứ đáng làm trước, theo số đo của các thí nghiệm khác: ghim host để giữ cache (rẻ hơn 44,9%), và giao việc kèm tên các
   tệp cần sửa (rẻ hơn 24%, ít lượt hơn 28%).
3. Trong AIsdk, vòng lặp đã chạy song song các lời gọi công cụ của cùng một lượt, nên không cần thêm công cụ "sửa nhiều tệp một
   lần". Khoản tiết kiệm đến từ việc bớt lượt, không đến từ hình dạng của công cụ.

## Giới hạn

- Mỗi nhóm chỉ chạy 2 lần trên 8 commit. Đây là chiều hướng, không phải thống kê.
- Chỉ đo một model (DeepSeek), trên một host, trong một harness. Model suy luận chậm hơn hoặc đắt hơn (Claude, Luna) có thể cho
  kết quả khác: lượt đắt hơn thì bớt lượt lợi hơn.
- Test được đưa cho model xem, giống các thí nghiệm trước.

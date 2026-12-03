# DeepSeek trong Claude Code làm lại 8 commit của AIsdk

Ngày: 03/12/2026. Model: `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter. Harness: Claude Code thật (`claude -p`), không phải AIsdk.
Khung thí nghiệm: [`tests/experiments/cc_replay.py`](../../tests/experiments/cc_replay.py). Số liệu thô:
[`cc-replay/results.json`](cc-replay/results.json), bản vá của từng lần trong [`cc-replay/`](cc-replay/).

## Câu hỏi

Dùng một model rẻ (DeepSeek) trong harness của Claude Code để làm việc thật của repo này thì: **làm đúng tới đâu, tìm đúng chỗ không, mất bao
lâu, cache có ấm không, khi nào nó kém đi, và tốn bao nhiêu?**

## Cách làm

- **Việc giao:** với mỗi commit, dựng một thư mục tạm có mã **trước** commit đó và **test của chính commit đó** (test đỏ ở đó, xanh ở commit gốc;
  đã kiểm cả 8). Đề bài: làm cho các test đó xanh mà không phá test khác, không sửa `tests/`; kèm tiêu đề commit gốc như một ticket.
- **Harness:** Claude Code với cấu hình riêng (không dính hook của phiên này), sửa tệp được tự chấp nhận, shell chỉ được chạy `pytest`, `ls`,
  `git diff`/`git status`; không web, không agent con, không bỏ qua quyền. Mọi lời gọi phụ của Claude Code cũng trỏ về DeepSeek.
  Tiến trình con không mang biến môi trường nào có tên giống khoá; proxy mạng tự gắn khoá OpenRouter.
- **Chấm bằng test có sẵn:** trả test về nguyên gốc nếu bị sửa, chạy cả bộ test, đếm test của commit đạt, test cũ bị hỏng (hồi quy); so tệp
  `src/` nó sửa với tệp commit gốc sửa; đếm số lần đọc hay tìm trước lần sửa đầu tiên.
- **Chi phí thật:** OpenRouter ghi giá của từng lời gọi trong luồng stream (`message_delta.usage.cost`); cộng lại thành chi phí của lần chạy.
  Đối chiếu với hiệu số `usage` của khoá trước và sau. Con số `total_cost_usd` của Claude Code được giữ để so, vì nó tính DeepSeek theo giá Claude.
- **Cache:** từng lời gọi có token vào, đọc từ cache, ghi vào cache, ra. Một lời gọi "mất cache" là lời gọi đọc được ít hơn nửa prompt của lời gọi
  trước nó. Commit `5a72aeb` được chạy lại ngay sau để xem cache có còn ấm giữa hai lần chạy.

## Kết quả

| Lần | Commit | Việc | Dòng gốc | Test | Lượt | Thời gian | Đọc/tìm trước khi sửa | Tệp đúng | Ngữ cảnh lớn nhất | Cache trúng | Lượt mất cache | Chi phí thật | Claude Code tự báo |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `e9c3961` | vòng lặp giữ extra | 2 | 6/6 | 6 | 36,9 s | 5 | 1/1 | 16810 | 81% | — | $0,001543 | $0,103 |
| 2 | `5a72aeb` | sự kiện ServedByChanged | 28 | 8/8 | 42 | 156,5 s | 20 | 3/3 | 67439 | 97% | — | $0,032136 | $0,983 |
| 3 | `5871a97` | dấu cache trong adapter | 40 | 13/13 | 34 | 129,3 s | 7 | 1/1 | 37011 | 96% | — | $0,011872 | $0,557 |
| 4 | `8ef5a5c` | preset OpenRouter | 58 | 17/17 | 22 | 133,8 s | 18 | 2/2 | 45995 | 94% | — | $0,008027 | $0,567 |
| 5 | `5d172f8` | lập kế hoạch resume | 100 | 15/15 | 11 | 50,3 s | 9 | 2/2 | 27884 | 78% | 4 | $0,005324 | $0,358 |
| 6 | `7517b0d` | retry và fallback | 100 | 20/20 | 17 | 44,0 s | 33 | 2/2 | 57358 | 93% | — | $0,012784 | $0,518 |
| 7 | `45424ec` | nén ngữ cảnh | 162 | 21/21 | 10 | 94,5 s | 16 | 1/1 | 46070 | 85% | — | $0,023685 | $0,605 |
| 8 | `9ecc934` | checkpoint trong runner | 159 | 9/9 | 27 | 398,8 s | 31 | 2/2 (+1 thừa) | 88396 | 92% | 5, 17 | $0,036190 | $1,581 |
| 9 | `5a72aeb-run2` | sự kiện ServedByChanged | 28 | 8/8 | 24 | 85,4 s | 14 | 3/3 | 51409 | 94% | — | $0,013256 | $0,595 |

"Dòng gốc" là số dòng thêm và bớt trong `src/` của commit gốc. "Ngữ cảnh lớn nhất" là số token prompt của lời gọi dài nhất.

**Tổng 9 lần:** 193 lượt gọi model, 1129,5 giây (khoảng 19 phút), 7.853.813 token prompt, trong đó 7.354.752 đọc từ cache (**94%**), 120.189
token ra. Chi phí thật **$0,1448** theo giá từng lời gọi; khoá ghi tăng $0,1239 trong các khoảng đo. Claude Code tự báo **$5,87**, gấp
**40,5 lần** số thật.

## Đánh giá theo từng tiêu chí

**Làm đúng: 9/9.** Cả 109 test của 8 commit đều xanh, **không một hồi quy nào**, không lần nào sửa tệp test. Mỗi lần nó tự chạy `pytest` nhiều
lần cho tới khi cả bộ xanh. Lưu ý: test được đưa cho nó xem. Đây là việc dễ hơn thí nghiệm lát 7 (đặc tả và test nghiệm thu giấu kín, 1/4 lần đạt
trọn), nên hai kết quả không so thẳng được.

**Tìm đúng chỗ:** recall 100% ở cả 9 lần: lần nào cũng sửa đủ mọi tệp commit gốc đã sửa. Chỉ một lần sửa thêm một tệp: ở `9ecc934` nó thêm đầu vào
`Resumed` vào vòng lặp thuần (`src/aisdk/core/loop.py`) thay vì chỉ sửa runner như bản gốc. Đó là một thiết kế khác nhưng hợp lệ, test vẫn xanh.
Trước lần sửa đầu tiên nó đọc hoặc tìm từ 5 tới 33 lần; nó dùng `Bash` (pytest, ls) và `Read` nhiều hơn `Grep`.

**Thời gian:** từ 37 giây tới 6,6 phút một commit, trung bình khoảng 2 phút.

**Cache:**
- Trong một lần chạy, cache ấm: 78% tới 97% prompt được đọc từ cache, vì mỗi lượt chỉ thêm vào cuối hội thoại.
- **Giữa hai lần chạy, cache không còn:** lượt đầu của cả 9 lần đều đọc 0 hoặc 512 token từ cache, kể cả lần chạy lại `5a72aeb` ngay sau lần đầu.
  Lượt đầu (khoảng 11.200 token system prompt và công cụ của Claude Code) tốn $0,0007 tới $0,0023 mỗi lần, cộng lại $0,0116.
- **Mất cache giữa chừng:** 3 lượt (lượt 4 của `5d172f8`, lượt 5 và 17 của `9ecc934`) đọc gần như không được gì dù lượt trước vừa có hàng chục
  nghìn token. Claude Code không gửi khoá dính hay ghim host, nên OpenRouter có thể chuyển sang host khác giữa hai lượt. Ba lượt đó tốn $0,0092, tức
  khoảng 6% tổng; riêng ở `9ecc934`, hai lượt mất cache là khoảng 22% chi phí của lần chạy.

**Khi nào kém đi:**
- **Không theo số dòng.** `5a72aeb` chỉ 28 dòng nhưng tốn nhiều lượt nhất (42): việc nối một sự kiện mới qua hợp đồng, export và runner bắt nó
  đọc nhiều tệp. Ba việc thêm module mới, tự đứng được (`5d172f8`, `7517b0d`, `45424ec`, 100 tới 162 dòng) chỉ cần 10 tới 17 lượt.
- **Kém đi khi phải sửa phần lõi đan xen** (`runner.py`): `9ecc934` dài nhất (399 giây), ngữ cảnh lên 88.396 token, có 2 lần mất cache, đắt nhất
  ($0,0362) và là lần duy nhất sửa ngoài phạm vi bản gốc.
- **Viết nhiều thì đắt dù ít lượt:** `45424ec` chỉ 10 lượt nhưng ra 18.341 token (viết trọn một module 160 dòng), nên tốn $0,0237.
- **Dao động lớn giữa hai lần chạy cùng một việc:** `5a72aeb` lần đầu 42 lượt, 156,5 giây, $0,0321; lần hai 24 lượt, 85,4 giây, $0,0133, tức
  chênh khoảng 2,4 lần. Một lần chạy cho mỗi commit chỉ cho thấy chiều hướng.

**Chi phí:** từ $0,0015 tới $0,0362 một commit, trung bình khoảng $0,016. Chi phí tăng theo **số lượt nhân độ dài ngữ cảnh** và theo lượng token
viết ra, không theo số dòng của bản sửa.

## Hai cách đo chi phí lệch nhau

Giá từng lời gọi trong stream ($0,1448) cao hơn hiệu số `usage` của khoá ($0,1239) khoảng 17%. Khoá cập nhật chậm vài giây sau khi lời gọi xong,
nên một lần đo có thể hụt phần đuôi; khung thí nghiệm chờ hai lần đọc liền nhau bằng nhau nhưng vẫn chưa đủ. Báo cáo dùng giá từng lời gọi làm số
chính, vì đó là số OpenRouter tính cho từng lời gọi.

## Giới hạn

- Mỗi commit chạy một lần, riêng một commit chạy hai lần; một model; cùng một máy. Đây là chiều hướng, không phải thống kê.
- Test được đưa cho model xem, và tiêu đề commit gốc là một gợi ý. Việc không có test sẵn sẽ khó hơn.
- Host phục vụ không thấy được qua Claude Code; "mất cache" là suy ra từ số token đọc từ cache.
- Chưa so với chính Claude chạy cùng các việc này (con số Claude Code tự báo chỉ là giá Claude áp lên token của DeepSeek, không phải một lần chạy
  Claude thật).

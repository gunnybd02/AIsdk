# Cache khi nhiều phiên cùng toả ra

Khi 8 phiên Codex bắt đầu cùng lúc, mỗi phiên có khoá cache riêng, nên lời gọi đầu của phiên nào cũng trả đủ giá cho khoảng
10 nghìn token gần như giống nhau. Thí nghiệm này thử hai tuỳ chọn mới của gateway, khoá cache theo nhóm và làm nóng, để các phiên
dùng chung đoạn đó. Cùng lúc, nó thử cho Codex thử lại nhiều hơn khi tier flex từ chối lúc đông.

Số liệu: [`cache-fanout/results.json`](cache-fanout/results.json). Bộ chạy: `tests/experiments/cache_fanout.py`. Model
`openai/gpt-6-luna`, host `openai/flex`, effort `low`, Codex 0.174.0 với `stream_max_retries = 20`. 8 commit tính năng chạy cùng
lúc, mỗi cách 2 lượt, các cách thay phiên nhau (a1 b1 c1 a2 b2 c2).

## Ba cách

- **a**: khoá riêng của từng phiên, như Codex gửi (mặc định của gateway).
- **b**: một khoá cho mỗi nhóm 3 phiên (`key_scope = "group"`, `group_size = 3`) và làm nóng (`warmup = true`): lời đầu của
  phiên thứ hai và thứ ba trong nhóm chờ lời đầu của phiên dẫn xong.
- **c**: một khoá chung cho cả 8 phiên, không làm nóng.

## Kết quả

| Cách | Đạt | Lời gọi | Lời rỗng | Trúng cache cả phiên | Lời đầu đọc từ cache | Tiền (sổ = khoá) |
|---|---|---|---|---|---|---|
| a | 16/16 | 188 | 6 | 90,4% | 10284/164721 | $0,05149 |
| b | 16/16 | 175 | 5 | 89,3% | 0/164759 | $0,05227 |
| c | 15/16 | 189 | 10 | 90,9% | 61706/164682 | $0,04914 |

**1. Codex thử lại 20 lần thì không mất lần chạy nào vì flex từ chối.**
- 47/48 lần đạt. Có 21 lời từ chối rỗng, và Codex vượt qua hết. Ở [lô trước](codex-loi-goi-do-dang.md), Codex chỉ thử lại 5
  lần và 1/8 lần chạy bỏ cuộc.
- Lần không đạt duy nhất (cách c, `9ecc934`) là lỗi của chính model: đạt 7/9 test sau một lần vá hỏng, không liên quan đến từ chối.
- Ở cả 6 lượt, khoá bị tính đúng bằng tổng trong sổ.

**2. Không cách nào làm các phiên dùng chung cache ở lời gọi đầu.**
- 41 lời gọi đầu không bị từ chối trước đó đều đọc 0 token từ cache, ở cả ba cách.
- 7 lời gọi đầu có đọc từ cache thì cả 7 đều đến sau một lời từ chối rỗng của chính lời gọi đó. Lời từ chối dường như đã nạp
  prompt vào cache mà không tính tiền, rồi lần thử lại đọc lại đúng prompt của mình.
- Con số cao của cách c (61706 token) là do cách này gặp nhiều lời từ chối nhất (10), không phải do khoá chung.
- Tỉ lệ trúng cache cả phiên của ba cách gần như bằng nhau, khoảng 89–91%. Chênh lệch tiền nằm trong dao động giữa các việc.

**3. Cơ chế của gateway chạy đúng, và OpenAI có dùng chung cache khi prompt giống nhau.**
- Ở cách b, gateway xếp 8 phiên thành 3 nhóm 3, 3 và 2. Phiên sau chờ phiên dẫn khoảng 10 giây rồi mới gửi.
- Thử riêng với một prompt đơn giản 4016 token và cùng một khoá: lần thứ hai, với câu hỏi khác, đọc 4003 token từ cache. Thêm
  `id` cho từng mục cũng không đổi gì. Đổi sang khoá khác thì đọc 0 token, tức khoá có quyết định chỗ đặt cache.
- Gửi lại hai lời gọi đầu thật của Codex với cùng một khoá thì không trúng. Lời của phiên thứ hai chỉ trúng ở lần thử thứ 3,
  sau hai lời từ chối. Bản sửa cho giống đường dẫn của phiên đầu cũng đọc 0 token.
- Prompt đầu của hai phiên Codex giống nhau 44046 ký tự đầu, rồi khác ở đường dẫn thư mục home riêng của mỗi lần chạy. Vì sao
  phần giống nhau đó vẫn không được dùng chung thì thí nghiệm này chưa tìm ra.

## Khuyến nghị

1. **Đặt `stream_max_retries = 20` cho Codex khi dùng tier flex.** README đã có. Không tốn thêm tiền, vì lời từ chối không bị
   tính tiền.
2. **Giữ khoá nhóm và làm nóng ở chế độ tắt** (mặc định). Với Codex, chúng không làm lời gọi đầu rẻ hơn, và làm nóng còn làm
   phiên sau bắt đầu chậm khoảng 10 giây.
3. **Chỉ bật khi đã đo** với một harness mà các phiên chung một đoạn đầu dài giống hệt nhau, ví dụ subagent cùng loại của
   Claude Code. Với Luna flex, phần có thể tiết kiệm cũng rất nhỏ, khoảng $0,0003 mỗi phiên.

## Giới hạn

- 6 lượt, 48 lần chạy, một model, một harness. Đủ để thấy không có chia sẻ, chưa đủ để tách tác động nhỏ.
- Bộ chạy tạo thư mục home riêng cho mỗi lần chạy Codex. Một dev thật dùng chung `~/.codex`, nên prompt của họ có thể giống nhau
  lâu hơn. Chưa thử trường hợp đó.
- Các phép thử riêng mỗi loại chỉ chạy một lần, nên chỉ là chiều hướng.

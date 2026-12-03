# ADR 0007: Câu trả lời bị cắt ở max_tokens, và để DeepSeek tự sửa

Trạng thái: đã chấp nhận (lát 7). Ngày: 03/12/2026.

## Bối cảnh

Lát 6 làm lộ ra một khe hở của vòng lặp: khi câu trả lời cuối dừng vì `max_tokens`, `src/aisdk/core/loop.py` vẫn kết thúc lần chạy
`stop="completed"`. Người dùng, script hay agent khác tin một câu trả lời cụt là trọn vẹn. Nếu bị cắt giữa một lời gọi công cụ, lời gọi
viết dở vẫn được chạy. Lát này sửa khe hở đó, và dùng chính việc sửa làm một thí nghiệm: **một model rẻ (DeepSeek), chạy qua AIsdk,
sửa được lỗi thật của repo này đến đâu và tốn bao nhiêu?**

## Quyết định

**1. Đặc tả và test nghiệm thu viết trước, giấu kín.** [`docs/specs/max-tokens.md`](../specs/max-tokens.md) nói rõ tên API và hành vi;
17 test nghiệm thu (`tests/experiments/truncation_acceptance.py`) không được pytest gom mặc định và không nằm trong bản sao mà model làm việc.
Mỗi test tự import thứ nó cần, nên một bản làm dở vẫn được chấm điểm từng phần.

**2. Thiết kế của bản sửa.**
- `on_max_tokens = "stop"` (mặc định): lần chạy kết thúc với `RunResult.stop == "truncated"` và sự kiện `AnswerTruncated(step, output_tokens,
  continuing=False)` ngay trước `RunFinished`. `RunFinished` giữ nguyên lược đồ đang ghim (vẫn nói `completed`), như cách đã làm cho `paused`.
- `on_max_tokens = "continue"`: giữ đoạn bị cắt, thêm một tin nhắn người dùng `CONTINUE_PROMPT`, gọi model lại, tối đa `max_continuations`
  lần liên tiếp (mặc định 2). Mỗi lần viết tiếp là một bước, tính vào usage và ngân sách. Văn bản cuối là các đoạn nối liền không ký tự xen.
  Bộ đếm về 0 sau một câu trả lời không bị cắt.
- Lời gọi công cụ trong một câu trả lời bị cắt **không bao giờ chạy**: nó bị bỏ khỏi tin nhắn được giữ lại.
- `aisdk run` và `aisdk resume` thoát mã **4** và in một dòng có `cut at max_tokens`. Checkpoint của lần chạy bền ghi `stop="truncated"`.

**3. Mã trong repo là bản của DeepSeek.** Toàn bộ phần sửa trong `src/` là bản vá của lần làm thứ 4 (DeepSeek, host DeepInfra), áp nguyên văn
không sửa dòng nào. 23 test nó tự viết được giữ, và 17 test nghiệm thu được nối vào cùng `tests/test_truncation.py` để hành vi luôn bị ghim.
Phần của mình: đặc tả, test nghiệm thu, khung thí nghiệm, chấm, soát bản vá, và thử thật. Tắt nhận diện bị cắt trong bản sửa làm 30 trên 40 test đỏ.

## Thí nghiệm

Chi tiết, bảng đầy đủ và bốn bản vá: [`docs/experiments/deepseek-max-tokens.md`](../experiments/deepseek-max-tokens.md).

| Lần | Host | Kết quả | Chi phí |
|---|---|---|---|
| 1 | Sail | 16/17 nghiệm thu, nhưng hết 60 bước trước khi xong, 17 test cũ đỏ; không lần nào chạy test | $0,011204 |
| 2 | Sail | dừng sau 17 lượt gọi, không sửa gì, câu trả lời rỗng | $0,003230 |
| 3 | Sail | 16/17 nghiệm thu, 0 hồi quy; trượt quy tắc "chuỗi bắt đầu lại" | $0,019128 |
| 4 | DeepInfra | **17/17 nghiệm thu, 0 hồi quy**, diff gọn đúng phong cách | $0,037954 |

Tổng **$0,0715**, 18,7 phút. Thành công trọn vẹn 1/4, gần đạt 2/4. Điều phân biệt lần tốt với lần hỏng là **có chạy test hay không**:
hai lần chạy `run_tests` (3 và 4) để bộ test cũ xanh, hai lần không chạy đều không xong. Bốn lần là mẫu nhỏ: chiều hướng, không phải thống kê.

## Thử thật sau khi sửa (model DeepSeek qua OpenRouter, host Sail)

- `max_tokens = 60`: model dùng cả 60 token để suy luận ngầm, **chữ trả ra rỗng**, và lần chạy giờ báo `truncated`. Trước bản sửa nó sẽ là
  `completed` với câu trả lời rỗng. Đây gần như chắc chắn là chuyện đã xảy ra ở lần làm thứ 2 (khung thí nghiệm khi đó chưa ghi lại
  `stop_reason`, nên không chứng minh được trực tiếp).
- `continue` với `max_tokens = 250`, đề "liệt kê 1 đến 150": bị cắt một lần, gọi model 2 lần, đủ 150 số, **không thiếu, không lặp ở chỗ nối**.
- `continue` với `max_tokens = 120`: sau 8 lần viết tiếp mới ra 31 số (đúng thứ tự, không lặp) rồi dừng `truncated`. Với model suy luận ngầm,
  mỗi lần viết tiếp lại tốn phần lớn trần để "nghĩ" lại: **`continue` chỉ hiệu quả khi trần đủ lớn**.
- Câu trả lời vừa trần không bị đụng tới.

## Điều thí nghiệm làm lộ ra (ngoài bản sửa)

- Test "thiếu khoá thì báo lỗi" của lát 5 đọc môi trường thật, nên đỏ ở mọi máy có `OPENROUTERKEY1` (CI không có nên không thấy). Đã sửa cho test
  tự xoá biến.
- Một test của lát 6 ghim số dòng `loop.py:21`. Bản sửa không xê dịch dòng đó nên test vẫn đúng, nhưng ai sửa phần đầu `loop.py` sau này sẽ gặp.
- Bản sao ban đầu thiếu `docs` và `examples` khiến bộ test cũ đỏ sẵn; mốc ban đầu được làm sạch (984 đạt, 0 đỏ) trước khi chấm.

## Đánh đổi và tạm thời

- `RunFinished.stop` vẫn nói `completed` cho một lần chạy bị cắt; muốn biết phải đọc `RunResult.stop` hoặc sự kiện `AnswerTruncated`.
- `continue` nối các đoạn bằng chuỗi rỗng; một model có thể viết lặp vài chữ ở chỗ nối. Ca thật không thấy lặp, nhưng không có gì chặn.
- Thí nghiệm dùng một nhiệm vụ, một model, hai host, bốn lần; test nghiệm thu do mình viết, nên một đặc tả mơ hồ sẽ làm điểm thấp oan (lần 3
  trượt đúng quy tắc khó diễn đạt nhất).
- Không đo được chi phí của chính mình (Claude) để so; chỉ có số của DeepSeek.

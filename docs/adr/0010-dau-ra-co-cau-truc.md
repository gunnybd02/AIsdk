# ADR 0010: Đầu ra có cấu trúc theo schema, tự kiểm và sửa

Trạng thái: đã chấp nhận (lát 10). Ngày: 03/12/2026.

## Bối cảnh

Bài toán 3 ("nhận dữ liệu có cấu trúc thay vì văn bản tự do") chưa có lời giải. Code gọi agent phải tự tách JSON ra khỏi câu trả lời, tự kiểm,
và tự hỏi lại khi model trả sai. Mỗi hãng lại ép schema một kiểu: Anthropic bắt model gọi một công cụ (`tool_choice`), OpenAI và
OpenRouter có chế độ `response_format` dạng JSON schema, còn có model không có cả hai. Nếu viết theo một kiểu thì code bị khoá vào hãng đó.

## Quyết định

**1. Một cách gọi cho mọi hãng.** `agent.run(task, output=Invoice)`. `output` có thể là một model pydantic, một kiểu bất kỳ mà pydantic
đọc được (`list[int]`), một JSON Schema (dict), hoặc một `OutputSpec`. `result.output` là dữ liệu đã kiểm, `result.output_as(Invoice)` trả
về đúng kiểu. Trong tệp cấu hình thì dùng `[output]` (schema viết thẳng trong tệp, `schema_file`, hoặc `model = "module:Class"`); trên dòng
lệnh thì dùng `aisdk run --output-schema FILE`. Kết quả được in ra dạng JSON.

**2. Ba chế độ.**
- `tool` (mặc định): thêm công cụ `final_result` có schema. Model gọi nó khi xong việc, nên vẫn dùng được các công cụ khác trước đó. Chế độ
  này chạy với mọi model có công cụ.
- `native`: gửi `response_format` dạng JSON schema của OpenAI/OpenRouter. Schema cũng nằm trong system prompt, để adapter nào không hỗ trợ
  (như Anthropic) thì model vẫn biết phải trả gì.
- `prompted`: dặn trong system prompt, rồi tách JSON khỏi văn bản: cả câu trả lời, khối code cuối cùng, hoặc đoạn `{...}` rộng nhất.

**3. Luôn kiểm, sai thì trả lại cho model sửa.** Câu trả lời được kiểm theo schema dù ở chế độ nào:
- Nếu `output` là model Python thì pydantic kiểm, nên luật riêng như `field_validator` cũng được áp.
- Nếu `output` là JSON Schema thì bộ kiểm nhỏ trong `core/output.py` kiểm, không thêm phụ thuộc.

Mỗi lỗi kèm đường dẫn tới trường sai (`$.lines[0].price: must be more than 0`). Ở chế độ `tool`, lỗi được trả về làm kết quả của lời gọi
công cụ; ở chế độ văn bản, lỗi được gửi lại dưới dạng tin nhắn. Sau đó model trả lời lại, tối đa `max_retries` lần (mặc định 2). Nếu vẫn
sai thì lần chạy dừng với `stop = "invalid_output"` và CLI thoát mã **5**. Sự kiện `RunFinished` giữ nguyên các giá trị đã ghim (ghi
`error`), giống cách làm với `truncated`.

**4. Các ca biên.**
- Model trả lời bằng văn bản thay vì gọi công cụ: nếu văn bản đó có JSON khớp schema thì nhận luôn; nếu không thì nhắc model và bắt gọi
  `final_result` bằng `tool_choice`. Lần nhắc này tính vào số lần sửa.
- `final_result` hợp lệ đi cùng các lời gọi công cụ khác trong cùng câu trả lời: kết quả được nhận, các lời gọi kia không chạy. Mỗi lời gọi
  vẫn có một tool result, nên hội thoại lưu trong phiên vẫn hợp lệ để chạy tiếp.
- Hình dạng không phải object (`list[int]`) được bọc thành `{"result": ...}` cho công cụ, rồi mở ra lại khi nhận.
- Công cụ của agent trùng tên `final_result` bị từ chối khi tạo agent.

**5. Hợp đồng chỉ thêm.** Thêm `OutputConfig`, `AgentConfig.output`, `ModelRequest.tool_choice` và `response_format`, `RunResult.output`,
`ResultStop` `invalid_output`, hai sự kiện `OutputRejected` và `OutputAccepted`. Chạy không có `output` thì request vẫn y như cũ.

**Tập con JSON Schema được kiểm:** `type`, `properties`, `required`, `additionalProperties`, `items`, `enum`, `const`, `minimum`,
`maximum`, `exclusiveMinimum`, `exclusiveMaximum`, `minLength` và `maxLength`, `pattern`, `minItems` và `maxItems`, `uniqueItems`, `anyOf`, `oneOf`,
`allOf`, `$ref` vào `$defs` hoặc `definitions`, `nullable`. `format` được nhận nhưng không kiểm. Từ khoá nào khác sẽ bị từ chối ngay khi tạo
spec, để không bao giờ có chuyện tưởng là đã kiểm mà thực ra không.

## Kết quả thật (`tests/live/test_structured_live.py`, OpenRouter)

Bốn hoá đơn có bẫy: tiền đồng viết `590.000`, ký hiệu `€`, có giảm giá, không có ghi chú. Hai model, ba chế độ:

| Model | Chế độ | Hợp lệ | Đúng giá trị | Lần sửa | Chi phí 4 hoá đơn | Thời gian |
|---|---|---|---|---|---|---|
| DeepSeek | tool | 4/4 | 4/4 | 0 | $0,000847 | 8,7 s |
| Claude Haiku | tool | 4/4 | 4/4 | 0 | $0,000961 | 8,1 s |
| DeepSeek | native | 4/4 | 4/4 | 0 | $0,001071 | 6,3 s |
| Claude Haiku | native | 4/4 | 4/4 | 0 | $0,000881 | 9,5 s |
| DeepSeek | prompted | 4/4 | 4/4 | 0 | $0,000388 | 10,9 s |
| Claude Haiku | prompted | 4/4 | 4/4 | 0 | $0,000665 | 5,7 s |

Tổng 24/24 hợp lệ và đúng giá trị, hết $0,004813.

**Luật nghiệp vụ mà model không nhìn thấy** (một `field_validator`: mã hoá đơn phải có dạng `ABC-123`), với hoá đơn "Receipt 7781":
- Cả DeepSeek lẫn Claude đều trả `7781` ở lần đầu.
- Cả hai nhận lỗi `$.number: Value error, our invoice numbers look like ABC-123…` rồi sửa thành `REC-7781` ở lượt thứ hai, tức 1 lần sửa.
- Chi phí: DeepSeek $0,00071, Claude $0,000397.

Vòng sửa hoạt động trên model thật, với cả những luật không nằm trong schema.

## Đánh đổi và chưa làm

- **Chưa stream từng phần** của đối tượng đang được viết (partial JSON).
- **`native` cần host có hỗ trợ.** Lần đo này đặt `require_parameters = true` để OpenRouter chỉ chọn host hỗ trợ `response_format`. Với host
  không hỗ trợ, chế độ này vẫn chạy được nhờ schema trong system prompt và vòng sửa, nhưng không có ràng buộc từ phía host.
- **`strict` của OpenAI để tắt.** Bật lên thì schema phải có `additionalProperties: false` ở mọi chỗ.
- **Ép `tool_choice` có thể xung đột với chế độ suy luận mở rộng của một số model.** AIsdk chỉ ép sau khi model đã trả lời bằng văn bản.
- **Chạy tiếp một lần chạy bền** có `output` viết bằng code thì phải đưa `output` vào lại khi resume. Nếu `output` khai trong cấu hình thì
  agent tự dùng lại.
- **Mẫu đo còn nhỏ:** 4 hoá đơn, mỗi tổ hợp model và chế độ chạy một lần.

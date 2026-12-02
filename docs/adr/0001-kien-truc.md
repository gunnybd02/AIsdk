# ADR 0001: Kiến trúc của lõi AIsdk

Trạng thái: đã chấp nhận (lát 1). Ngày: 02/12/2026.

## Bối cảnh

AIsdk là thư viện nằm trong code của từng agent. Nó phải giải 33 bài toán trong [README](../../README.md), và phải
giữ được ba điều khi lớn dần:

- đổi hãng model, kho lưu, sandbox... mà không sửa phần còn lại;
- kiểm thử được mà không tốn tiền gọi model thật;
- lần chạy nào cũng ghi lại đủ để quan sát, đo chi phí và phát lại.

[Phân tích mã nguồn mở](../phan-tich-ma-nguon-mo.md) cho thấy các framework sẵn có hoặc gắn chặt với một hãng, hoặc phải
vá thêm tính năng vào vòng lặp khi cần duyệt công cụ, chạy bền, phát lại. Vì vậy vòng lặp được thiết kế từ đầu để các
việc đó không phải sửa nó.

## Quyết định

**1. Cổng và bộ chuyển (ports and adapters).** Ba lớp và một quy tắc phụ thuộc, được `tests/test_architecture.py` kiểm
trên mã nguồn của mọi module:

| Lớp | Chứa gì | Được import |
|---|---|---|
| `contract/` | kiểu dữ liệu bất biến: tin nhắn, sự kiện, lỗi, cấu hình | không import gì khác của aisdk |
| `ports/` | giao diện: model, công cụ, tracer, đồng hồ | `contract` |
| `core/` | vòng lặp, runner, ngân sách, huỷ, pipeline hook, retry, dự phòng, cache | `contract`, `ports` |
| `adapters/` | hiện thực cụ thể: Anthropic, OpenTelemetry | `contract`, `ports`, `core.cache` (phần thuần) |
| `testkit/` | model giả, đồng hồ giả, bộ kiểm cổng | `contract`, `ports` |

Phần trên cùng (`registry`, `config_loader`, `cli`, `__init__`) ghép các lớp lại và được import mọi thứ. Lõi không bao giờ
import adapter: `registry.py` tìm adapter theo tên khi cấu hình yêu cầu.

**2. Hợp đồng đi trước.** Mọi dữ liệu qua ranh giới là kiểu `frozen`, từ chối trường lạ, và xuất được JSON Schema
(`aisdk.contract.export_schemas()`). Dữ liệu ghi bởi bản này vẫn đọc được khi người dùng bỏ AIsdk.

**3. Vòng lặp thuần, runner có tác dụng phụ.** `core/loop.py: step(state, input, budget)` là hàm thuần: không gọi model,
không chạy công cụ, không đọc đồng hồ. Nó trả ra đúng một việc cần làm (`CallModel`, `RunTools` hoặc `Finish`). `core/runner.py`
mới gọi model, chạy công cụ, canh việc huỷ. Nhờ vậy phát lại, chạy bền và duyệt công cụ ở các lát sau chỉ là cách khác để
cấp đầu vào cho cùng một hàm.

**4. Một luồng sự kiện.** Mọi bước của một lần chạy là một `Event` được đánh số `seq` tăng dần, kèm thời điểm và `run_id`.
Vết OpenTelemetry, luồng cho giao diện, bản ghi trong `RunResult` đều đọc từ luồng này; không có đường riêng nào.
Middleware cũng đưa sự kiện vào luồng bằng `emit()`.

**5. Pipeline hook theo kiểu hành tây.** Mỗi lời gọi model và mỗi lời gọi công cụ đi qua một chuỗi middleware cùng một dạng
`(yêu_cầu, tiếp) -> phản_hồi`, xếp từ ngoài vào trong. Retry, dự phòng, chính sách cache, tính giá đều là middleware; chính
sách và duyệt công cụ ở lát sau cũng sẽ vậy. Thứ tự mặc định của `build_agent`: hook của người dùng, dự phòng, retry,
cache, giá.

**6. Dữ liệu thay đổi nhanh là file dữ liệu.** Bảng khả năng cache theo hãng nằm ở `core/cache/rules.json`, không cứng trong
code. SDK không mang bảng giá: người dùng khai trong cấu hình.

**7. Mặc định an toàn.** Ngân sách mặc định chặn ở 25 lần gọi model. Giới hạn chi phí mà không biết giá thì dừng lần chạy
(giới hạn không kiểm được thì không giới hạn gì). Chi phí chưa biết là `None`, không phải 0.

## Tạm thời ở lát 1

- Adapter nằm trong gói `aisdk` (`aisdk.adapters`), không tách gói riêng, để kiểm thử và phát hành đơn giản. Quy tắc phụ
  thuộc vẫn được kiểm, nên tách ra sau chỉ là việc di chuyển file.
- Adapter Anthropic dùng `urllib` thay vì thư viện HTTP, để lõi không phụ thuộc gì ngoài `pydantic`. Cái giá là nó chạy
  trong luồng phụ, và chưa có HTTP/2 hay tái dùng kết nối.
- Chưa thử với API Anthropic thật (cần khoá). Test dùng phản hồi dựng sẵn và một máy chủ HTTP cục bộ. Định dạng thực tế
  có thể lệch; lần thử đầu với khoá thật nên làm trước khi dựa vào adapter.
- Chưa có tệp LICENSE đầy đủ. `pyproject.toml` ghi Apache-2.0 như dự kiến; văn bản giấy phép cần được thêm nguyên văn.

## Đã cân nhắc và không chọn

- **Bọc một framework có sẵn** (Pydantic AI, AI SDK): những thứ làm AIsdk khác biệt (chính sách tất định, ngân sách bốn
  trục, phát lại) phải nằm trong vòng lặp. Bọc framework thì mỗi tính năng phải đi vòng qua họ. Framework vẫn dùng được
  bằng cách làm adapter ở lớp ngoài.
- **Lớp cơ sở `BaseAgent` với nhiều lớp con:** khó thay từng phần và khó kiểm thử chéo.
- **Một file lớn rồi tách sau:** các framework hiện có cho thấy cái giá là middleware và chạy bền phải vá vào vòng lặp.

## Hệ quả

- Thêm một nhà cung cấp là thêm một adapter, rồi một dòng trong `rules.json`; không sửa lõi.
- Mỗi cổng có một bộ kiểm dùng chung trong `testkit/`; adapter nào cũng phải qua.
- Đổi hợp đồng cần một ADR mới, vì dữ liệu đã lưu phải còn đọc được.
- Ngân sách thời gian chỉ kiểm giữa các bước; một lời gọi đang chạy bị giới hạn bởi thời gian chờ của retry, không bởi ngân sách.

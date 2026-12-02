# ADR 0002: Chính sách công cụ, duyệt và MCP

Trạng thái: đã chấp nhận (lát 2). Ngày: 02/12/2026.

## Bối cảnh

Sau lát 1, agent chạy được công cụ nhưng không có luật nào kiểm soát chúng. Lát 2 giải các bài toán 8 (dùng công cụ ở nơi
khác), 9 (quá nhiều công cụ), 10 (duyệt công cụ nguy hiểm), 24 và 25 (đầu vào, đầu ra không tin cậy, bí mật), 27 (chính sách
công ty). Ràng buộc từ [ADR 0001](0001-kien-truc.md): vòng lặp thuần không đổi, mọi tính năng cắt ngang là middleware.

## Quyết định

**1. Chính sách là dữ liệu, kiểm tất định.** `PolicyConfig` gồm danh sách luật `{tool, when, action, reason, name}` và một
`default`. `tool` là mẫu tên (`*`, `?`); `when` là điều kiện trên tham số (mọi điều kiện đều phải khớp; tham số vắng thì
không khớp). Luật đầu tiên khớp thắng. Không gọi model, nên cùng một lời gọi luôn cùng một phán quyết. Kết quả của mỗi
phán quyết là sự kiện `policy_decided` trong luồng.

**2. Hành động `ask` đi qua cổng `Approver`.** Cổng nằm ở `ports/approval.py` (một phương thức `ask(request) -> decision`).
Lõi không biết người duyệt là ai: terminal, chat, trang web, hay bộ giả trong test. Middleware `core/approval.make_ask`
phát `approval_requested`, chờ, rồi phát `approval_decided`. Chờ quá `approval_timeout_s`, người duyệt lỗi, hoặc lần chạy
bị huỷ đều là **từ chối**, và vẫn được ghi vào luồng. Không có người duyệt thì `ask` bị từ chối: một luật cần người không
bao giờ biến thành "cứ chạy".

**3. Bảo vệ kết quả công cụ.** `core/guards.py` che các mẫu bí mật có hình dạng nhận ra được (khoá API, token, khoá riêng,
JWT...) và gói kết quả của các công cụ người dùng chỉ định trong thẻ `<untrusted>`, không cho nội dung tự đóng thẻ. Che
bằng mẫu sẽ sót một số bí mật và có thể che nhầm chữ vô hại, nên danh sách mở rộng được và tắt được (`redact_builtin`).
Đánh dấu không tin cậy chỉ nói "đây là dữ liệu"; nó không ngăn một model làm theo chỉ dẫn trong đó.

**4. Mặc định của `build_agent`.** Che bí mật **bật** mặc định; chính sách chỉ được thêm khi có luật hoặc `default` khác
`allow`. Thứ tự middleware công cụ, từ ngoài vào: của người dùng, chính sách, bảo vệ kết quả. Lệnh bị từ chối vì thế không
đi qua lớp che; lời của công cụ thì có.

**5. MCP là adapter, không là lõi.** `adapters/mcp.py` nói JSON-RPC theo dòng trên stdio với một tiến trình con, chỉ bằng
thư viện chuẩn. Mỗi công cụ của máy chủ thành một `Tool` tên `<máy chủ>__<công cụ>`, nên chính sách, duyệt và bảo vệ áp
dụng y như công cụ thường. Hỗ trợ ba phiên bản giao thức (2025-06-18, 2025-03-26, 2024-11-05); máy chủ trả phiên bản khác
thì từ chối khi khởi động. Mọi yêu cầu đều có hạn chờ; máy chủ chết giữa chừng biến mọi lời gọi đang chờ thành lỗi model đọc
được. Vì khởi động máy chủ cần vòng sự kiện, cấu hình có khối `[[mcp]]` dựng bằng `async with open_agent(config)`, và
`build_agent` báo lỗi nêu `open_agent`.

**6. Tìm công cụ là hàm của hội thoại.** Khi bật `tool_search`, model lúc đầu chỉ thấy các công cụ ghim và `tool_search`;
công cụ tìm thấy hiện từ lượt sau. Tập công cụ đang hiện được tính từ các kết quả `tool_search` trong chính các tin nhắn,
không lưu trạng thái riêng, nên một lần chạy dựng lại từ tin nhắn thấy đúng những công cụ như trước. Công cụ chỉ được thêm
vào cuối, theo thứ tự tìm thấy. Cổng `ToolSelector` (`ports/tools.py`) cho phép đổi cách chọn mà không sửa runner.

## Hợp đồng

Chỉ **thêm** kiểu: sự kiện `policy_decided`, `approval_requested`, `approval_decided`; cấu hình `PolicyRule`, `PolicyConfig`,
`McpServerConfig`, `ToolSearchConfig`, và ba trường mới (có mặc định) của `AgentConfig`. Test `test_contract_slice2.py`
ghim JSON Schema của mọi kiểu lát 1 không đổi và kiểm cấu hình cũ vẫn đọc được.

## Tạm thời ở lát 2

- MCP chỉ qua stdio; chưa có HTTP streamable, OAuth, hay chạy làm máy chủ MCP. Chỉ có công cụ, chưa có tài nguyên và prompt.
- Chưa thử với máy chủ MCP thật của bên thứ ba: test dùng một máy chủ giả chạy thật qua stdio, viết theo đặc tả.
- Duyệt chờ trong cùng tiến trình. Tạm dừng bền (tắt tiến trình rồi duyệt sau, chạy tiếp) cần chạy bền của lát 4.
- `TerminalApprover` đọc stdin bằng một luồng; huỷ lúc đang chờ gõ phím phải chờ người dùng gõ xong dòng đó trước khi thoát.
- Tìm công cụ làm mất cache của system và tin nhắn ở lượt có công cụ mới hiện (công cụ nằm trước trong tiền tố). Chỉ đáng
  khi có nhiều công cụ mà mỗi lần chạy dùng ít.
- `fnmatch` cho mẫu tên và tham số: chưa có biểu thức phức tạp (so sánh số, JSONPath). Cần thì thêm một loại điều kiện.

## Đã cân nhắc và không chọn

- **Để model tự quyết có cần hỏi hay không:** chính sách phải tất định và kiểm được; model không phải chỗ để áp luật công ty.
- **Gắn người duyệt vào vòng lặp thuần:** sẽ buộc vòng lặp biết về I/O. Là middleware thì vòng lặp không đổi.
- **Dùng SDK MCP chính thức:** thêm phụ thuộc lớn cho một phần nhỏ giao thức; lõi vẫn chỉ phụ thuộc `pydantic`.
- **Lưu danh sách công cụ đã hiện trong runner:** thêm trạng thái ẩn và làm phát lại, chạy tiếp lệch với lần chạy gốc.

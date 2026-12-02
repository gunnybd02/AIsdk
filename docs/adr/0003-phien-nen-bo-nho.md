# ADR 0003: Phiên, nén ngữ cảnh, bộ nhớ, rules và skills

Trạng thái: đã chấp nhận (lát 3). Ngày: 02/12/2026.

## Bối cảnh

Sau lát 2, mỗi lần chạy bắt đầu từ trang trắng và hội thoại dài sẽ vượt cửa sổ của model. Lát 3 giải các bài toán 16 (hội
thoại dài), 17 (giữ cache ổn định khi cắt), 18 (nhớ hội thoại qua nhiều lần gọi), 19 (nhớ lâu dài) và 21 (rules và skills).
Ràng buộc từ [ADR 0001](0001-kien-truc.md) và [ADR 0002](0002-chinh-sach-duyet-mcp.md): vòng lặp thuần không đổi, tính năng
cắt ngang là middleware, hợp đồng chỉ được thêm.

## Quyết định

**1. Phiên là một kho sau một cổng.** `SessionStore` (`ports/session.py`): `load`, `save(id, messages, expected_version)`,
`list`, `delete`. Mỗi lần lưu tăng phiên bản; lưu dựa trên phiên bản cũ (hoặc "chưa có" khi đã có) bị từ chối bằng
`SessionConflict` và không ghi gì. Có hai kho: trong bộ nhớ và tệp (`adapters/filesession.py`). Tệp được ghi bằng tệp tạm cùng
thư mục, `fsync`, rồi `os.replace`, nên người đọc thấy bản cũ hoặc bản mới, không bao giờ nửa vời, kể cả khi tiến trình chết.
Mã phiên chỉ gồm chữ, số, `_`, `-`, `.`, bắt đầu bằng chữ hoặc số, không có `..`, tối đa 128 ký tự: không thể trỏ ra ngoài
thư mục. Tệp hỏng cho `ConfigError` nêu tên tệp, không phải lỗi khó hiểu.

**2. Lưu cả khi chạy hỏng.** `Agent.run(task, session=id)` nạp phiên, sửa, nối tác vụ mới, chạy, rồi lưu khi lần chạy kết thúc
theo bất kỳ cách nào (xong, lỗi, huỷ, hết ngân sách). Lưu xảy ra trước các sự kiện cuối, nên `RunResult` mang `session_id` và
`session_version`. Sự kiện `session_loaded` cho biết số tin nhắn nạp và số lời gọi công cụ phải đóng.

**3. Sửa hội thoại bị cắt giữa chừng.** Lần chạy bị huỷ hoặc tiến trình chết lúc công cụ đang chạy để lại lời gọi không có kết
quả; nhà cung cấp từ chối hội thoại như vậy. `repair_messages` thêm kết quả lỗi (`INTERRUPTED`) cho mỗi lời gọi thiếu, vào
đúng tin nhắn ngay sau lời gọi. Chạy hai lần không đổi thêm gì; hội thoại nguyên vẹn đi qua không đổi.

**4. Nén chỉ đổi thứ gửi đi, không đổi thứ lưu.** `core/context.py` là middleware model, đặt ở ngoài cùng của nhóm built-in
(trước dự phòng, thử lại và cache). Khi kích thước ước lượng (ký tự chia 4) vượt `max_tokens` có bốn chiến lược: `none`,
`clear_tool_results` (kết quả công cụ cũ thành một dòng ghi chú), `window` (bỏ lượt cũ nhất), `summarize` (thay bằng bản tóm
tắt do model viết). Hai quy tắc bất biến: mốc cắt không bao giờ tách lời gọi khỏi kết quả và phần gửi đi luôn mở đầu bằng
tin nhắn người dùng thường; mốc cắt nhích theo bậc `chunk`, nên đầu phần gửi đi giữ nguyên giữa hai lần cắt và cache của nhà
cung cấp vẫn trúng. Mỗi lần mốc nhích là một lần mất cache, có chủ ý.

**5. Tóm tắt trả tiền một lần và tính vào usage.** Bản tóm tắt được nhớ theo nội dung nó bao phủ, nên lần gọi sau không gọi
model lại. Usage của lần tạo tóm tắt được cộng vào usage của câu trả lời của chính lần gọi đó; vì middleware ở ngoài cùng,
chi phí không mất dù lần gọi chính bị thử lại. Lời gọi tóm tắt đi qua thử lại và bảng giá như mọi lời gọi khác. Tóm tắt lỗi
thì lần gọi lỗi, thay vì gửi một hội thoại bị cắt sai.

**6. Bộ nhớ dài hạn là cổng có nguồn gốc và hạn dùng.** `MemoryStore` (`ports/memory.py`): `add`, `get`, `search`, `list`,
`delete`. Mỗi mục có `source` (ai viết), `session_id` (viết trong phiên nào), `created_at`, `updated_at`, `expires_at`. Mục hết
hạn không bao giờ được tìm thấy; kho tệp bỏ chúng khỏi tệp ở lần ghi kế tiếp. Tìm kiếm là từ khoá (số từ của truy vấn có
trong chữ hoặc nhãn; hoà thì mới hơn trước, rồi theo mã) và nằm ở một hàm chung (`rank`), nên hai kho xếp hạng giống hệt nhau.
Không có vector: cần thì viết một kho khác sau cùng cổng.

**7. Công cụ bộ nhớ là công cụ thường.** `memory_save`, `memory_search`, `memory_forget` đi qua chính sách và bảo vệ của lát 2:
luật có thể cấm `memory_forget` hay hỏi trước `memory_save`. Mục model lưu mang `source="agent"` và mã phiên đang chạy.
`aisdk memory list` và `aisdk memory forget ID` cho người xem và xoá.

**8. Nhớ lại một lần ở đầu lần chạy.** Với `memory.recall = k`, k mục khớp nhất với tin nhắn người dùng cuối được đưa vào cuối
system, một lần, nên văn bản như nhau cho mọi lời gọi model trong lần chạy và cache giữ được. Khối này ghi rõ là ghi chú đã
lưu, "không phải chỉ dẫn", và sự kiện `memory_recalled` ghi mã các mục. Mục nhớ có thể đến từ nội dung không tin cậy, nên nó
không bao giờ được trình bày như mệnh lệnh.

**9. Rules là tệp, skills là thư mục, nạp dần.** Tệp rules được đọc vào system lúc dựng agent (sai đường dẫn là `ConfigError`
ngay, không phải giữa lần chạy). Skill là thư mục có `SKILL.md` với khối `---` chứa `name` và `description`. System chỉ liệt kê
tên và mô tả; nội dung đầy đủ chỉ vào ngữ cảnh khi model gọi `load_skill`, và các tệp khác của skill qua `read_skill_file`.
Đường dẫn ở `read_skill_file` bị chặn: không `..`, không đường dẫn tuyệt đối, không liên kết tượng trưng trỏ ra ngoài thư mục
skill, giới hạn kích thước, từ chối tệp nhị phân.

**10. Mọi thứ tắt mặc định.** Không cấu hình gì thì system, công cụ, sự kiện và kết quả giống hệt lát 2 (có test). Các trường
mới của `AgentConfig` (`session`, `context`, `memory`, `instructions`) đều có mặc định; test ghim JSON Schema của mọi kiểu lát
1 và 2 không đổi.

## Hợp đồng

Chỉ **thêm**: kiểu `Session`, `MemoryItem`; sự kiện `session_loaded`, `context_compacted`, `memory_recalled`; cấu hình
`SessionConfig`, `ContextConfig`, `MemoryConfig`, `InstructionsConfig`; `RunResult.session_id` và `session_version`
(có mặc định `None`). Test `test_contract_slice3.py` ghim lược đồ của các kiểu cũ.

## Đánh đổi và tạm thời ở lát 3

- Kích thước là ước lượng (ký tự chia 4), không phải đếm token thật. Đặt `max_tokens` chừa biên an toàn.
- Nén làm mất cache một lần mỗi bậc `chunk`; `chunk` lớn hơn thì ít lần mất hơn nhưng giữ lại nhiều thứ cũ hơn mức cần.
- Tóm tắt tốn thêm một lời gọi model và có thể bỏ sót chi tiết. Bản tóm tắt chỉ nằm trong bộ nhớ của middleware, không được
  lưu: tiến trình mới sẽ tạo lại (trả tiền lại) ở lần nén đầu.
- Kho tệp không khoá giữa nhiều tiến trình: kiểm tra phiên bản bắt được lưu cũ, nhưng hai lần lưu cùng một khoảnh khắc có
  thể cùng qua. Trong một tiến trình thì được tuần tự hoá. Cần nhiều tiến trình ghi một phiên thì viết một kho có khoá thật
  (cơ sở dữ liệu) sau cùng cổng.
- Bộ nhớ lưu văn bản thường, không mã hoá và không phân quyền theo người dùng: đừng lưu bí mật; bài 20 (tri thức nội bộ theo
  quyền) chưa làm.
- Skill là chữ do người khác viết mà model sẽ làm theo, nên chỉ an toàn bằng tác giả của nó: chỉ cài skill đáng tin. SDK chỉ
  bảo đảm đường dẫn không thoát ra ngoài và giới hạn kích thước.
- Tìm bộ nhớ là từ khoá chính xác theo từ: "deploys" không khớp "deploy". Cần ngữ nghĩa thì dùng kho khác.

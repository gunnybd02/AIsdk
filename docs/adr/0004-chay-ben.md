# ADR 0004: Chạy bền, chạy tiếp và tạm dừng chờ duyệt

Trạng thái: đã chấp nhận (lát 4). Ngày: 02/12/2026.

## Bối cảnh

Sau lát 3 một lần chạy vẫn sống trong một tiến trình: tiến trình chết là mất hết, và công cụ cần người duyệt buộc tiến trình
phải ngồi chờ ([ADR 0002](0002-chinh-sach-duyet-mcp.md) đã ghi đây là việc của lát này). Lát 4 giải bài toán 22 (lần chạy dài
bị gián đoạn: lưu trạng thái, chạy tiếp, không lặp hành động đã xong) và hoàn thành bài 10 (duyệt công cụ: tạm dừng, chờ,
chạy tiếp hoặc huỷ). Ràng buộc từ [ADR 0001](0001-kien-truc.md): vòng lặp thuần không đổi, một luồng sự kiện, hợp đồng chỉ thêm.

## Quyết định

**1. Checkpoint là toàn bộ thứ vòng lặp biết, cộng nhật ký của lô công cụ đang chạy.** `RunCheckpoint` (`contract/durable.py`)
giữ tin nhắn, usage, số bước, thời gian đã dùng, `done_results` (kết quả đã có của từng lời gọi, theo mã), `started` (lời gọi
đã bắt đầu mà chưa có kết quả), `pending` (lời gọi đang chờ người) và `status` (`running`, `paused`, `finished`). Runner lưu sau
mỗi lần model trả lời, mỗi khi một lời gọi công cụ bắt đầu và mỗi khi nó trả về. Vòng lặp (`core/loop.py`) không đổi một dòng:
nó vẫn là hàm thuần, và chạy tiếp chỉ là dựng lại `RunState` từ checkpoint.

**2. Hàm thuần `plan_resume` quyết định việc kế tiếp.** Từ tin nhắn cuối và nhật ký, nó ra một trong ba việc: gọi model, chạy
các lời gọi còn thiếu, hoặc "đã xong". Lời gọi **đã có kết quả thì không bao giờ chạy lại**. Test chạy hàm này ở mọi vị trí cắt.

**3. Lời gọi đã bắt đầu mà không có kết quả: mặc định không lặp.** Nếu tiến trình chết giữa lúc công cụ chạy, không ai biết nó
đã có tác dụng hay chưa (đã trừ tiền chưa?). `unfinished = "fail"` (mặc định) đóng lời gọi bằng một kết quả lỗi nói rõ điều đó
để model hoặc người quyết định; `"rerun"` chạy lại, cho công cụ vốn idempotent. SDK **không** hứa "đúng một lần" với hệ thống
bên ngoài: nó chỉ hứa không tự lặp công cụ đã ghi kết quả.

**4. Tạm dừng bền cho `ask`.** Trong chạy bền không có người duyệt thì `ResumeApprover` ném `PauseRequested`; `make_ask` cho nó
đi qua (không thành "từ chối"); runner cho các lời gọi khác của lô chạy xong, lưu `paused` với danh sách chờ rồi **kết thúc lần
chạy** với `stop="paused"` và sự kiện `run_paused`. Tiến trình có thể tắt. `Agent.resume(run_id, decisions={mã: True|False})`
chạy tiếp: duyệt thì công cụ chạy, từ chối thì model đọc lý do; mã không có quyết định thì tạm dừng lại. Có `approver` trong
code thì vẫn hỏi ngay như cũ.

**5. Kho lần chạy sau một cổng.** `RunStore` (`ports/runstore.py`): `load`, `save(checkpoint, expected_version)`, `list`,
`delete`; hai kho (bộ nhớ, tệp ghi nguyên tử bằng tệp tạm, `fsync`, `os.replace` như kho phiên). Lưu dựa trên phiên bản cũ bị
từ chối bằng `RunConflict`, nên hai tiến trình cùng resume một lần chạy thì chỉ một đi tiếp. Mã lần chạy theo luật của mã phiên.
Lỗi kho (đĩa đầy) làm lần chạy dừng ồn ào, không chạy tiếp mà không có checkpoint.

**6. Thời gian và ngân sách cộng dồn.** `elapsed_s` được lưu; khi chạy tiếp, `started_at` dựng lại sao cho trần thời gian đếm
tiếp qua tiến trình. Số bước và usage cộng dồn (có test: hai lần 10 token thành 20).

**7. Hợp đồng chỉ thêm, `RunFinished` giữ nguyên.** Lần chạy tạm dừng không kết thúc bằng `run_finished` mà bằng `run_paused`,
và `RunResult.stop` có thêm `paused` cùng `pending`. Nhờ vậy lược đồ `RunFinished` của lát 1 không đổi và test ghim vẫn qua.
Lần chạy tiếp mở bằng `run_resumed` (số lời gọi bỏ qua, chạy lại, đóng bằng lỗi) thay vì `run_started`.

**8. Mặc định tắt.** Không có `durable.dir` thì runner không lưu gì và dòng sự kiện y như lát 3 (có test so sánh).
Dòng lệnh: `aisdk run --durable`, `aisdk runs`, `aisdk resume ID --approve|--deny CALL_ID`; mã thoát 3 là "đang chờ duyệt".

## Hợp đồng

Chỉ **thêm**: `RunCheckpoint`, `PendingApproval`, `DurableConfig`, sự kiện `run_resumed` và `run_paused`, `RunResult.pending`
và giá trị `paused` của `RunResult.stop`, trường `durable` của `AgentConfig`. Test `test_contract_slice4.py` ghim lược đồ
của mọi kiểu lát 1 đến 3 không đổi.

## Kiểm chứng

`test_resume_agent.py` giết tiến trình giả (một `BaseException`, không code nào được nuốt) tại **từng lần lưu** của một lần
chạy hai công cụ song song, ở cả hai chính sách, rồi resume và kiểm: kết quả cuối đúng, steps và usage cộng dồn, không công
cụ nào chạy quá giới hạn, công cụ đã có kết quả không chạy lại. Đột biến (bỏ ghi kết quả vào nhật ký) làm sáu test đỏ.

## Đánh đổi và tạm thời ở lát 4

- Lời gọi model dở dang khi chết được gọi lại từ đầu và tốn tiền lần nữa; luồng token đã stream dở không phát lại.
- Nhật ký chỉ biết "đã bắt đầu" và "có kết quả". Công cụ có tác dụng phụ cần khoá idempotency riêng của hệ thống bên ngoài nếu
  muốn đúng một lần thật sự.
- Kho tệp không khoá giữa nhiều tiến trình thật: kiểm tra phiên bản bắt được lưu cũ, nhưng hai lần lưu cùng một khoảnh khắc
  có thể cùng qua. Cần thì viết một kho có khoá thật (cơ sở dữ liệu) sau cùng cổng.
- Không có hàng đợi, lịch hay worker nền: người dùng hoặc hệ thống của họ tự gọi `resume`. Lần chạy bị huỷ coi là đã xong, không resume.
- Phiên và checkpoint là hai kho riêng: phiên chỉ được lưu khi lần chạy kết thúc. Khi resume, phiên được nạp lại để lấy phiên bản
  hiện tại; nếu ai đó đã lưu phiên đó trong lúc lần chạy tạm dừng, lần lưu cuối vẫn dựa trên bản mới nhất, không báo xung đột.
- Ghi chú bộ nhớ nhắc lại ở đầu lần chạy được tính lại khi resume, nên có thể khác lần chạy đầu nếu bộ nhớ đã đổi (mất cache một lần).
- Checkpoint chứa toàn bộ tin nhắn và kết quả công cụ dưới dạng chữ thường, không mã hoá: bảo vệ thư mục `durable.dir`.

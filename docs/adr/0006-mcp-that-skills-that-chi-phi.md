# ADR 0006: MCP thật, skills thật và chi phí của một việc tìm hiểu mã

Trạng thái: đã chấp nhận (lát 6). Ngày: 02/12/2026.

## Bối cảnh

Sau lát 5 SDK đã gọi model thật, nhưng client MCP mới chỉ nói chuyện với một server giả tự viết, và skills mới chạy trên tệp tạm. Lát 6 thử ba thứ
cùng lúc trên một việc thật: **tìm hiểu tính năng agent loop trong chính repo này**, bằng model DeepSeek qua OpenRouter, hai server MCP, hai skill
thật, rồi đo chi phí và kiểm trích dẫn.

## Quyết định

**1. Hai server MCP, một của bên thứ ba.** `@modelcontextprotocol/server-filesystem` (chạy bằng `npx`) cho đọc tệp, liệt kê, cây thư mục; và
`tests/servers/codetools_server.py` (tự viết, thư viện chuẩn) cho thứ server kia không có: **tìm theo nội dung**. Server kia chỉ khớp *đường dẫn* bằng glob
(`search_files`), không bao giờ nhìn vào trong tệp, nên một model muốn `grep` phải có công cụ khác. Công cụ tự viết gồm `grep` (ripgrep thật, có bản
Python dự phòng cho cùng đầu ra), `glob`, `read` (có số dòng, `offset`/`limit`), `ls`, `outline` (danh sách lớp và hàm kèm dòng, bằng `ast`) và `bash` chỉ đọc.

**2. Chỉ đọc và nhốt trong gốc, kiểm bằng tấn công.** Mọi đường dẫn được `resolve` (kể cả liên kết tượng trưng) và phải nằm trong gốc; không công cụ nào gọi shell;
`bash` chỉ có `wc`, `head`, `tail`, `cat`, `pwd` và ba lệnh chỉ đọc của hệ quản lý phiên bản, kiểm từng từ; mẫu tìm kiếm luôn đi sau `-e` nên `--pre=sh` chỉ là
một mẫu; đường dẫn hay glob bắt đầu bằng `-` bị từ chối; kết quả bị cắt ở 30 000 ký tự. Tắt chốt gốc làm 28 test đỏ. Với server của bên thứ ba, quyền ghi bị **chính sách**
của SDK chặn (`write_file`, `edit_file`, `move_file`, `create_directory`), và test thật chứng minh lời gọi không bao giờ tới server.

**3. Hai skill thật nằm trong repo.** `examples/skills/search-codebase` (cách tìm mã: bắt đầu từ tên, `outline` trước khi `read`, đọc đoạn hẹp, tối đa chừng mười lần gọi; kèm bản đồ các
tầng và tệp phụ `strategies.md`) và `examples/skills/answer-with-citations` (khuôn trả lời: Summary, Flow, Tests, Not verified; mỗi ý một trích dẫn `path:line`; dưới 300 từ).
Test kiểm skill **nói thật về repo**: mọi đường dẫn nêu trong skill phải tồn tại, mọi "mốc" (tệp X định nghĩa Y) phải còn đúng, công cụ nhắc tên phải có trong server.
Đổi tên một tệp mà không sửa skill làm test đỏ (đã thử).

**4. Báo cáo chi phí lấy từ sự kiện của chính lần chạy.** `tests/live/costreport.py` gom `ModelResponded` theo bước: token vào/ra, token đọc từ cache, `cost_usd` do OpenRouter báo,
công cụ được gọi, host phục vụ; cộng thêm tổng, tỉ lệ trúng cache, thời gian, và độ chính xác của trích dẫn. Một trích dẫn đúng khi tệp có thật, có dòng đó và dòng không trống;
tên tệp ngắn (`budget.py:24`) được nhận khi duy nhất trong repo. Ca thật cũng băm toàn bộ `src`, `tests`, `docs`, `examples` trước và sau để chứng minh model không đổi gì.

## Kết quả thật

Model `deepseek/deepseek-v4.1-flash-1017`, câu hỏi: *giải thích agent loop hoạt động ra sao: một lần chạy bắt đầu thế nào, mỗi bước quyết định gì, công cụ chạy ra sao, kết thúc thế nào gồm ngân sách và huỷ.*
Hai server cùng lúc (20 công cụ), chính sách chỉ đọc, trần $0,05 mỗi lần. Chín lần chạy (ba lượt, ba cấu hình), **tổng $0,0144**.

| Cấu hình | Lượt | Gọi model | Gọi công cụ | Chi phí | Thời gian | Trích dẫn đúng |
|---|---|---|---|---|---|---|
| Không skill, Sail | 1 | 14 | 23 | $0,001480 | 48,6 s | không có |
| | 2 | 17 | 26 | $0,001710 | 57,2 s | không có |
| | 3 | 13 | 27 | $0,001613 | 44,2 s | không có |
| Có skill, Sail (fp4) | 1 | 12 | 16 | $0,000974 | 34,8 s | 5/46 (xem dưới) |
| | 2 | 11 | 18 | $0,000983 | 32,7 s | 33/33 |
| | 3 | 16 | 25 | $0,001291 | 47,7 s | 29/29 |
| Có skill, DeepInfra (fp8) | 1 | 8 | 17 | $0,002099 | 19,3 s | 45/45 |
| | 2 | 10 | 18 | $0,002291 | 31,7 s | 25/25 |
| | 3 | 7 | 14 | $0,001994 | 23,6 s | 41/41 |

Trung bình ba lượt: không skill $0,00160 (14,7 lần gọi model, 25,3 lần gọi công cụ, 50 s); có skill trên Sail **$0,00108** (13,0; 19,7; 38 s); có skill trên DeepInfra $0,00213 (8,3; 16,3; 25 s).
Cache trúng 83% đến 91% ở mọi cấu hình (prefix dài, host ghim). Ba lượt là mẫu nhỏ: các con số cho thấy chiều hướng, không phải thống kê.

**Điều thấy được:**

- **Skill đổi hình dạng của câu trả lời, không chỉ chi phí.** Cả ba lần không skill, model viết câu trả lời dạng bảng và tiêu đề, **không có trích dẫn `path:line` nào**, và **cả ba lần bị cắt ở `max_tokens`**
  (1 500 ở lượt đầu, 3 000 ở hai lượt sau; phần còn lại được ghi nhận là 290, 967 và 668 từ). Có skill, câu trả lời 357 đến 656 từ, đúng khuôn Summary/Flow, và mỗi lần chạy có từ 25 đến 46 trích dẫn;
  ở sáu lần có skill, năm lần cho 100% trích dẫn trỏ đúng dòng (lần còn lại xem bên dưới).
- **Skill rẻ hơn khoảng một phần ba trên cùng host** (Sail: $0,00108 so với $0,00160) vì ít bước hơn và câu trả lời ngắn hơn, dù có thêm lần nạp skill.
- **Cùng một model, hai host, hai tính cách.** DeepInfra (fp8) dùng ít lượt gọi hơn hẳn (8,3 so với 13) và thời gian ngắn hơn, nhưng mỗi lần chạy đắt gần gấp đôi ($0,0021 so với $0,0011) vì giá token cao hơn.
  Ở lượt đầu Sail (fp4) chép tên tệp ngắn (`budget.py:3`) thay vì đường dẫn từ gốc, nên 5/46 trích dẫn đúng theo bộ kiểm lúc đó; hai lượt sau nó viết đường dẫn đầy đủ và đúng hết. Hành vi của model không tất định.
- **Không công cụ ghi nào chạy ở cả chín lần**, và băm của repo không đổi.

**Điều lần chạy thật làm lộ ra (đã sửa hoặc ghi lại):**

1. **Ripgrep không biết `node_modules` và `__pycache__`** khi không có `.gitignore`: bản rg trả cả `node_modules` còn bản Python bỏ qua. Đã bắt rg loại cùng danh sách thư mục.
2. **Bản Python dự phòng của `grep` khác rg hai chỗ**: chèn `--` ngay cả khi không có ngữ cảnh (và thiếu `--` giữa các tệp khi có), và không hiểu glob phủ định `!*.md`. Đã sửa; test so hai bản cho cùng đầu ra trên mười truy vấn.
3. **`tests/live/conftest.py` bỏ qua *mọi* test trong thư mục `live`** vì `item.keywords` cũng chứa tên thư mục. Test offline đặt cạnh test thật bị bỏ qua lặng lẽ. Đã đổi sang `get_closest_marker("live")`.
4. **Server filesystem của bên thứ ba**: client nối được ngay lần đầu (giao thức 2025-06-18, 14 công cụ) mà không phải sửa dòng nào. Hai đặc điểm của server đó: `search_files` chỉ khớp đường dẫn (`**/*loop*`, không phải `loop`), và `tail` đếm cả phần rỗng sau dấu xuống dòng cuối (`tail=1` trả chuỗi rỗng).
5. **Khe hở của SDK: một câu trả lời bị cắt vẫn là `stop="completed"`.** Khi lời gọi model cuối dừng vì `max_tokens`, vòng lặp kết thúc "completed" như thể xong. Người dùng chỉ biết qua `stop_reason` của `ModelResponded`. Chưa sửa trong lát này (đụng `core/loop.py` và hợp đồng `RunResult`); báo cáo chi phí hiện đánh dấu "ANSWER CUT AT max_tokens".

## Đánh đổi và tạm thời ở lát 6

- Kết quả phụ thuộc vào model, host và thời điểm; ca thật đặt điều kiện lỏng (đã hoàn thành, dưới trần chi phí, có đọc mã, repo không đổi, trích dẫn đúng) và in số ra thay vì ghim số.
- Độ chính xác trích dẫn chỉ kiểm *dòng có tồn tại và không trống*, chưa kiểm dòng đó có đúng là chỗ được mô tả.
- Server `codetools` nằm trong `tests/servers` (dùng cho thử nghiệm), chưa là một phần của gói; `bash` của nó cố ý rất hẹp.
- Ca có mạng cần `npx`, registry npm và khoá OpenRouter; chỉ chạy với `AISDK_LIVE=1`, nên CI thường vẫn offline.
- Mới thử một câu hỏi, một repo, một model, hai host. Chưa thử MCP qua HTTP hay OAuth, và chưa thử Anthropic thật.

Chạy lại: `AISDK_LIVE=1 python -m pytest tests/live/test_mcp_real_live.py tests/live/test_agent_loop_search_live.py -q -s`.

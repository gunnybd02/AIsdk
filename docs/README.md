# Tài liệu

Mục lục các tài liệu của AIsdk. ADR và báo cáo thí nghiệm không sửa sau khi merge; trạng thái hiện tại nằm trong
[CHANGELOG.md](../CHANGELOG.md).

## Quyết định thiết kế (ADR)

- [ADR 0001: kiến trúc của lõi](adr/0001-kien-truc.md): cổng và bộ chuyển, vòng lặp thuần, một luồng sự kiện, pipeline hook.
- [ADR 0002: chính sách công cụ, duyệt và MCP](adr/0002-chinh-sach-duyet-mcp.md): luật tất định, cổng người duyệt, bảo vệ kết quả, client MCP, tìm công cụ.
- [ADR 0003: phiên, nén ngữ cảnh, bộ nhớ, rules và skills](adr/0003-phien-nen-bo-nho.md): kho phiên và xung đột, sửa lượt bị cắt, nén giữ cache, tóm tắt tính vào usage, bộ nhớ có nguồn gốc, skills nạp dần.
- [ADR 0004: chạy bền, chạy tiếp và tạm dừng chờ duyệt](adr/0004-chay-ben.md): checkpoint và nhật ký công cụ, không lặp việc đã xong, công cụ dở dang, tạm dừng bền, xung đột phiên bản.
- [ADR 0005: adapter OpenRouter và lần chạy thật đầu tiên](adr/0005-openrouter-chay-that.md): ghim host, reasoning_details quay vòng, kết quả chạy thật gồm số liệu cache theo host.
- [ADR 0006: MCP thật, skills thật và chi phí của một việc tìm hiểu mã](adr/0006-mcp-that-skills-that-chi-phi.md): hai server, hai skill, bảng chi phí chín lần chạy có và không skill, và những gì lần chạy thật làm lộ ra.
- [ADR 0007: câu trả lời bị cắt ở max_tokens, và để DeepSeek tự sửa](adr/0007-max-tokens-deepseek.md): `truncated` và `continue`, thí nghiệm bốn lần DeepSeek làm, thử thật; [bảng thí nghiệm và bản vá](experiments/deepseek-max-tokens.md), [đặc tả](specs/max-tokens.md).
- [ADR 0008: prompt cache theo họ model, khoá cache và cảnh báo đổi host](adr/0008-cache-theo-ho-model.md): ba trục (kiểu API, họ model, host), bảng luật, dấu `cache_control` qua OpenRouter, `prompt_cache_key`, `ServedByChanged`, số đo thật.
- [ADR 0009: gateway cho mọi harness](adr/0009-gateway.md): vì sao ghim host quan trọng hơn cache, chỗ của từng phần, route có thứ tự, dấu cache tự thêm, sổ và trần 402, kết quả chạy thật với Claude Code.
- [ADR 0010: đầu ra có cấu trúc theo schema, tự kiểm và sửa](adr/0010-dau-ra-co-cau-truc.md): ba chế độ, vòng sửa, tập con JSON Schema, kết quả 24/24 trên DeepSeek và Claude, luật ẩn được sửa sau một lần.
- [ADR 0011: nhiều agent, subagent dùng chung với Claude Code, cache không nổ bill](adr/0011-nhieu-agent.md): công cụ `delegate`, tiền của con trong trần của cha, khoá cache theo con, đọc `.claude/agents`, sổ theo agent, số đo và sáu khuyến nghị.
- [ADR 0012: AIsdk là lớp giữa harness và nhà cung cấp](adr/0012-lop-giua-harness-provider.md): ba kiểu API, gateway làm gì thay harness, số đo từ sổ của gateway, cách thêm một harness mới.

## Hướng dẫn

- [Bắt đầu trong 5 phút](quickstart.md): cài, bật gateway, chuyển bộ đồ nghề sang Codex, chạy, xem tiền.
- [Hợp đồng dữ liệu cho bên tích hợp](contracts.md): các đầu ra JSON công cụ khác được dựa vào, schema và số phiên bản.
- [Bản ghi quan sát của gateway](observe.md): `observe = 1`, sink, preset `aisdk` và `aisdlc`, tự khai dạng bản ghi trong cấu
  hình; cách AISDLC ghi lại các lần chạy Codex và dsh.

- [Chuyển bộ đồ nghề sang harness khác](transfer.md): `aisdk transfer` soạn skills, server MCP và chỉ dẫn của dự án cho Codex
  hay dsh, trỏ vào gateway, không chép bí mật; thêm harness khác bằng plugin.

## Thí nghiệm có số đo

- [DeepSeek tự sửa lỗi max_tokens qua AIsdk](experiments/deepseek-max-tokens.md): bốn lần làm, chấm bằng 17 test nghiệm thu, bảng chi phí và bản vá; [đặc tả](specs/max-tokens.md).
- [DeepSeek trong Claude Code làm lại 8 commit](experiments/deepseek-claude-code.md): 9/9 lần đạt bằng test có sẵn, không hồi quy, cache trúng 94%, tổng $0,1448 (Claude Code tự báo $5,87); kém đi khi phải sửa phần lõi đan xen.
- [Thí nghiệm proxy: ghim host và khoá cache](experiments/deepseek-cache-proxy.md): ghim một host thì hết mất cache và rẻ hơn 44,9% (chỉ 11,8% nhờ cache, phần lớn còn lại nhờ đơn giá host); khoá cache một mình gần như không giúp; lượt đầu lạnh do system prompt của Claude Code đổi theo thư mục.
- [Đo GPT-6 Luna (host flex)](experiments/gpt6-luna.md): 24/24 commit đạt, rẻ hơn DeepSeek không ghim khoảng 45% nhưng chậm khoảng 2,1 lần; effort `low` là đủ; chỉ tên tệp cần sửa thì rẻ hơn 24%; làm phụ tá cho Claude Haiku rẻ hơn 12–29% nhưng chậm gấp khoảng 4 lần (tệp subagent phải ghi tên model đầy đủ).
- [Gộp lượt: nhắc model gọi một lần những gì đã biết](experiments/gop-luot.md): ít lượt hơn khoảng 18% và rẻ hơn khoảng 7,5% (cỡ bằng dao động giữa hai lần chạy), không nhanh hơn, không làm sai thêm; 32/32 lần đạt.
- [Mỗi model qua harness của nhà sản xuất nó, đều đi qua AIsdk](experiments/harness-qua-aisdk.md): Luna qua Codex rẻ hơn 58% và nhanh hơn 39% so với qua Claude Code; DeepSeek qua dsh và qua Claude Code gần như ngang; 44/44 đạt khi gạt ra hai lỗi của khung đo.
- [Cache khi nhiều phiên cùng toả ra](experiments/cache-khi-toa-ra.md): khoá nhóm và làm nóng không giúp lời gọi đầu của Codex
  dùng chung cache; cho Codex thử lại 20 lần thì 47/48 đạt, không lần nào hỏng vì flex từ chối.
- [Những lời gọi không có giá của Codex](experiments/codex-loi-goi-do-dang.md): không phải luồng bị cắt mà là lời từ chối của tier flex
  lúc tải cao (luồng 200 rỗng, `tier:auto`), không tốn tiền: khoá bị tính đúng bằng sổ; gateway nay ghi cách mỗi luồng kết thúc.
- [Giao commit refactor cho GPT-6 Luna và DeepSeek](experiments/refactor-luna.md): chỉ cần đề bài và test; Luna đạt 3/3 ở mức đó, rẻ hơn DeepSeek khoảng 14% nhưng chậm hơn 1,5 lần; dán cả cách làm của commit gốc làm việc rộng ra và đắt hơn; chặn công cụ Skill khi chạy Luna trong Claude Code.

## Phân tích

- [Phân tích mã nguồn mở cho AIsdk](phan-tich-ma-nguon-mo.md): các SDK agent và thư viện hiện có, ma trận phủ 33 bài toán, khuyến nghị.
- [Plugin và prompt cache trong các harness](harness-plugin-va-prompt-cache.md): Codex CLI, opencode, DeepSeek Harness và các harness khác lưu, quản lý plugin và tối ưu prompt cache ra sao.

## Ví dụ

- [Ví dụ](../examples/hello.py), [chính sách và duyệt](../examples/policy.py), [phiên và bộ nhớ](../examples/session.py), [chạy bền](../examples/durable.py), [OpenRouter](../examples/openrouter.py), [đầu ra có cấu trúc](../examples/structured.py), [nhiều agent](../examples/subagents.py), [skills thật](../examples/skills/search-codebase/SKILL.md) và [cấu hình mẫu](../examples/aisdk.toml).

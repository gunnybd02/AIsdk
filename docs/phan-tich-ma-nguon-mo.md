# Phân tích mã nguồn mở cho AIsdk

Tình trạng tính đến **02/12/2026**. Phạm vi: 33 bài toán trong [README](../README.md).

## Tóm tắt

- **Chưa có dự án nào phủ đủ 33 bài toán.** Ứng viên rộng nhất là Pydantic AI 2.x với khoảng 25 bài phủ đầy đủ, rồi đến Mastra (khoảng 23) và Strands Agents (khoảng 21).
- **7 bài gần như chưa ai làm tốt:**
  - #13: trần đủ cả bước, token, thời gian và chi phí.
  - #15: A2A có xác thực hai phía.
  - #17: báo tỉ lệ trúng cache.
  - #19: bộ nhớ có đủ nguồn gốc, hạn dùng và tách người dùng.
  - #20: truy hồi lọc theo quyền.
  - #26: uỷ quyền ngắn hạn.
  - #29: ghi lại và phát lại lần chạy.

  Đây là phần AIsdk phải tự làm, và cũng là chỗ tạo khác biệt.
- **Các chuẩn mở đã rõ ràng:** MCP (công cụ), A2A 1.0 (agent với agent), AG-UI 1.0 (đẩy sự kiện lên giao diện), OpenTelemetry GenAI (vết chạy), Agent Skills và AGENTS.md (rules, skills), OAuth 2.1 với RFC 8693 (uỷ quyền). MCP, A2A, AGENTS.md và Agent Skills đều đã về Agentic AI Foundation (AAIF), thuộc Linux Foundation.
- **Khuyến nghị:** AIsdk tự giữ hợp đồng của mình, gồm kiểu dữ liệu, sự kiện, hook, chính sách và lỗi, và dùng chuẩn mở làm định dạng. Còn framework và thư viện thì đặt sau adapter để thay được.
  - Nếu chọn Python: lấy Pydantic AI 2.x làm runtime tham chiếu.
  - Nếu chọn TypeScript: lấy Vercel AI SDK 7 làm lớp model, giao diện và vết chạy.
- **Rủi ro lớn của năm 2026:**
  - Chuỗi cung ứng: LiteLLM bị phát hành bản độc hại hai lần, hơn 140 gói `@mastra/*` bị cài cửa sau.
  - Mua bán: Portkey, Langfuse, promptfoo, Traceloop và Protect AI đều đã đổi chủ.
  - License không phải mã nguồn mở: Restate (BSL), Inngest (SSPL), Phoenix (ELv2), Claude Agent SDK (điều khoản thương mại), Daytona (đã đóng mã).

## 1. Các SDK agent tổng quát

Ký hiệu cột **Ổn định**: "semver" là có cam kết không phá giao diện trong bản minor. "0.x" là bản minor vẫn có thể phá.

### Python

| SDK | License | Bản mới nhất | Ổn định | Ghi chú |
|---|---|---|---|---|
| Pydantic AI (+ Harness) | MIT | 2.77.0 (28/11) | semver, V2 từ 23/06/2026 | Phủ rộng nhất. Chính sách phiên bản rõ. Xuất OTel GenAI chuẩn. Hỗ trợ 9 engine chạy bền |
| LangChain v1 + LangGraph | MIT | 1.5.2 / 1.2.25 | semver, LTS | Middleware và checkpointer mạnh. A2A, chi phí và eval nằm trong LangSmith (trả phí) |
| Strands Agents (AWS) | Apache-2.0 | 1.68.0 (27/11) | semver, có chính sách ngừng hỗ trợ | Hơn 12 nhà cung cấp model, chuỗi model dự phòng, ước tính USD, A2A, eval |
| Microsoft Agent Framework | MIT | 1.26.0 (12/11) | GA 02/04/2026 | Nén ngữ cảnh, skills, checkpoint, middleware. Connector ngoài Microsoft còn beta. Semantic Kernel và AutoGen đã vào chế độ bảo trì |
| Google ADK | Apache-2.0 | 2.15.1 (25/11) | 2.0 GA 05/2026, có thay đổi phá | Mạnh về OTel GenAI, A2A và eval. Nhiều tính năng tốt chỉ có với Gemini hoặc Google Cloud |
| OpenAI Agents SDK | MIT | 0.26.2 (01/12) | 0.x | Duyệt tool tốt, hộp cát, session, model giả. Thiên về OpenAI, không có A2A |
| Claude Agent SDK | Theo điều khoản thương mại của Anthropic | 0.2.189 (25/11) | 0.x, "Alpha" | Chỉ dùng model Claude. Chạy Claude Code như một tiến trình con. Không phải lõi trung lập |
| Haystack | Apache-2.0 | 3.5.0 (10/11) | semver | 3.0 ra 07/2026 với hook, nén ngữ cảnh, tìm công cụ |
| Agno | Apache-2.0 | 3.2.1 (17/11) | 2 bản major trong khoảng một năm | Đủ tính năng nhưng gắn với AgentOS |
| CrewAI | MIT | 1.15.47 (30/11) | từng phá giao diện ngay trong bản vá | Phát hành gần như mỗi ngày |
| LlamaIndex | MIT | core 0.14.26 (13/11) | 0.x, chậm lại | Chuyển trọng tâm sang agent xử lý tài liệu |
| smolagents | Apache-2.0 | 1.26.0 (29/05) | không phát hành từ 06/2026 | Gần như đứng yên |

### TypeScript

| SDK | License | Bản mới nhất | Ổn định | Ghi chú |
|---|---|---|---|---|
| Vercel AI SDK 7 | Apache-2.0 | 7.0.187 (01/12) | semver, có chính sách phiên bản | Lớp model, giao thức UI và OTel GenAI tốt nhất. Chạy bền qua WorkflowAgent. Chỉ ESM, Node ≥22 |
| Mastra | Apache-2.0, trừ thư mục `ee/` (thương mại) | 1.86.0 (25/11) | semver, nhưng nhiều tính năng beta/alpha | Phủ rộng nhất ở TS. Bị tấn công chuỗi cung ứng 06/2026 |
| LangChain.js + LangGraph.js | MIT | 1.6.9 / 1.7.6 | semver | Chạy bền và middleware mạnh |
| OpenAI Agents JS | MIT | 0.23.1 | 0.x | Như bản Python |
| Google ADK TS | Apache-2.0 | 2.5.0 | 2.0 phá giao diện 4 tháng sau 1.0 | Chọn được nhiều cách nén ngữ cảnh. Có A2A |
| Strands Agents TS | Apache-2.0 | 1.27.0 | semver | Đa nhà cung cấp, OTel GenAI |
| TanStack AI | MIT | 1.11.0 | 1.0 từ 22/10/2026 | Mới, gọn, có tìm công cụ và model giả |
| VoltAgent | MIT | 2.11.1 | bản 3.0 treo ở prerelease từ 07/2026 | Vẫn kẹt ở AI SDK v6 |
| Inngest AgentKit | Apache-2.0 | 0.13.2 (11/2025) | không phát hành trong nửa cuối 2026 | Tránh dùng |

## 2. Ma trận phủ 33 bài toán

Ký hiệu: ● đầy đủ · ◐ một phần · ○ không có · ? chưa kiểm được.

Ma trận này gộp đánh giá từ tài liệu của từng dự án, không chạy thử. Ba bài được chấm chặt hơn đề bài:
- **#15:** chỉ có A2A mà không có xác thực hai phía thì tính ◐.
- **#17:** không có sẵn tỉ lệ trúng cache thì tính ◐.
- **#29:** chỉ có model giả mà không ghi lại và phát lại được thì tính ◐.

| # | Bài toán | Pydantic AI | LangChain + LangGraph | OpenAI Agents | ADK | MS Agent FW | Strands | Claude SDK | AI SDK 7 | Mastra |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Giao diện chung đa nhà cung cấp | ● | ● | ◐ | ● | ● | ● | ○ | ● | ● |
| 2 | Streaming gồm lời gọi công cụ | ● | ● | ● | ● | ● | ● | ● | ● | ● |
| 3 | Đầu ra theo schema, tự sửa khi sai | ● | ● | ◐ | ◐ | ◐ | ● | ● | ◐ | ◐ |
| 4 | Ảnh, tệp, âm thanh | ● | ● | ● | ● | ◐ | ● | ◐ | ● | ● |
| 5 | Thử lại, hết giờ, model dự phòng | ● | ● | ◐ | ◐ | ? | ● | ● | ◐ | ● |
| 6 | Token và chi phí mỗi lời gọi | ● | ◐ | ◐ | ◐ | ◐ | ● | ● | ◐ | ● |
| 7 | Khai báo công cụ, tự chạy | ● | ● | ● | ● | ● | ● | ● | ● | ● |
| 8 | Client MCP | ● | ● | ● | ● | ● | ● | ● | ● | ● |
| 9 | Nạp và tìm công cụ khi cần | ● | ● | ◐ | ○ | ? | ◐ | ● | ● | ● |
| 10 | Duyệt công cụ nguy hiểm | ● | ● | ● | ● | ● | ● | ● | ● | ● |
| 11 | Chạy mã trong hộp cát | ● | ◐ | ● | ◐ | ◐ | ◐ | ● | ◐ | ◐ |
| 12 | Vòng lặp có điều kiện dừng | ● | ● | ● | ● | ● | ● | ● | ● | ● |
| 13 | Trần bước, token, thời gian, chi phí | ● | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ | ● |
| 14 | Agent con, chuyển giao | ● | ● | ● | ● | ● | ● | ● | ◐ | ● |
| 15 | A2A có xác thực hai phía | ? | ◐ | ○ | ◐ | ◐ | ◐ | ○ | ○ | ◐ |
| 16 | Nén lịch sử theo chiến lược | ● | ● | ◐ | ● | ● | ● | ◐ | ◐ | ● |
| 17 | Tận dụng cache, báo tỉ lệ trúng | ◐ | ◐ | ◐ | ◐ | ? | ◐ | ◐ | ◐ | ◐ |
| 18 | Kho phiên thay được | ◐ | ● | ● | ● | ● | ● | ● | ◐ | ● |
| 19 | Bộ nhớ dài hạn: nguồn gốc, hạn, sửa, xoá | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ |
| 20 | Truy hồi lọc theo quyền | ○ | ○ | ○ | ? | ◐ | ◐ | ○ | ○ | ● (alpha) |
| 21 | Nạp rules và skills chuẩn mở | ● | ◐ | ◐ | ● | ● | ● | ● | ◐ | ● |
| 22 | Lưu trạng thái, chạy tiếp không lặp | ● | ● | ● | ● | ● | ◐ | ◐ | ● | ● (beta) |
| 23 | Huỷ giữa chừng, dọn dẹp | ◐ | ◐ | ● | ◐ | ◐ | ● | ● | ● | ● |
| 24 | Chặn chỉ dẫn độc hại ở đầu vào | ● | ◐ | ◐ | ◐ | ● | ◐ | ◐ | ○ | ● |
| 25 | Che bí mật và PII ở đầu ra | ● | ● | ◐ | ◐ | ◐ | ◐ | ◐ | ◐ | ● |
| 26 | Uỷ quyền ngắn hạn thay người dùng | ◐ | ◐ | ○ | ◐ | ◐ | ◐ | ◐ | ? | ◐ |
| 27 | Hook trước và sau lời gọi model, công cụ | ● | ● | ● | ● | ● | ● | ◐ | ● | ● |
| 28 | Vết chạy theo OTel GenAI | ● | ◐ | ◐ | ● | ● | ● | ◐ | ● | ◐ |
| 29 | Model giả, ghi lại và phát lại | ◐ | ◐ | ◐ | ? | ? | ? | ○ | ◐ | ◐ |
| 30 | Chạy eval, gắn điểm vào vết | ● | ◐ | ○ | ● | ◐ | ● | ○ | ○ | ● |
| 31 | Đẩy sự kiện lên giao diện | ● | ● | ◐ | ● | ● | ● | ◐ | ● | ● |
| 32 | Máy chủ, serverless, edge, container | ● | ● | ● | ● | ● | ● | ◐ | ● | ◐ |
| 33 | Kiểu chặt, giao diện ổn định, lộ trình ngừng hỗ trợ | ● | ● | ◐ | ◐ | ◐ | ● | ◐ | ● | ◐ |
| | **Số ô ●, khoảng** | **25** | **19** | **13** | **17** | **16** | **21** | **14** | **15** | **23** |

Các framework khác, đếm sơ bộ:
- Haystack 3.x và Agno 3.x: khoảng 14–17 ô ●.
- CrewAI: khoảng 14.
- LlamaIndex, smolagents, DSPy: chỉ có phần cơ bản (model, công cụ, vòng lặp).

## 3. Thư viện chuyên biệt theo nhóm

### Kết nối model (bài 1–6)

| Việc | Nên dùng | Lưu ý |
|---|---|---|
| Giao diện đa nhà cung cấp | **any-llm** 1.56.0 (Apache-2.0, Mozilla). Dùng SDK gốc của từng hãng, không cần proxy. Hoặc dùng lớp provider sẵn có của framework đã chọn | **LiteLLM** 1.112.0: phần lõi MIT, riêng thư mục `enterprise/` có license khác. Bị phát hành bản độc hại hai lần (03/2026 và 10/2026), nếu dùng phải ghim phiên bản kèm hash. **Portkey** đã về Palo Alto Networks (05/2026), bản 2.0 vẫn đang pre-release. **Open Responses** đã vào AAIF nhưng Anthropic và Google chưa theo |
| Đầu ra có cấu trúc | Chế độ schema chặt của từng hãng, cộng **Instructor** 1.18.0 (MIT) để kiểm tra và hỏi lại khi sai | BAML giờ là một ngôn ngữ riêng, dễ bị khoá chặt. Outlines chỉ dùng được với model tự chạy |
| Giá và chi phí | `genai-prices` (Pydantic), bộ dữ liệu giá của Portkey | Mỗi hãng tính token đầu vào khác nhau, nên AIsdk phải tự chuẩn hoá |

### Công cụ (bài 7–11)

| Việc | Nên dùng | Lưu ý |
|---|---|---|
| MCP | SDK chính thức tier 1, bản v2: TS 2.4.0, Python `mcp` 2.3.0, Go, C#. Rust `rmcp` cũng đã tier 1 | Spec **2026-07-28** phá tương thích: bỏ session và bước `initialize`, thay elicitation bằng "Multi Round-Trip Requests", ngừng dùng Dynamic Client Registration (DCR). Có cửa sổ 12 tháng cho tính năng bị ngừng, nên phải nói được cả hai phiên bản spec. Chưa xác nhận được Python `mcp` 2.3.0 đã theo spec mới |
| Tìm công cụ | Cờ `defer_loading` phía nhà cung cấp (OpenAI, Anthropic), `toolSearch()` của AI SDK 7, Pydantic AI | MCP chưa chuẩn hoá, mới có nhóm làm việc đang thử |
| Duyệt công cụ | Không có chuẩn. Mẫu chung: chính sách trả về duyệt/chặn/hỏi → lưu trạng thái → kết thúc lần chạy với các yêu cầu chờ → chạy tiếp với quyết định. Tham số hỏng thì mặc định chặn | Ngắt (interrupt) của AG-UI 1.0 là chuẩn gần nhất ở phía giao diện |
| Hộp cát | **E2B infra** (Apache-2.0, Firecracker, tự host được), **OpenSandbox** (Apache-2.0, AAIF, có kho credential), **microsandbox** (Apache-2.0, nhúng được), **k8s agent-sandbox** (dùng gVisor hoặc Kata) | **Daytona đóng mã từ 06/2026**, bản mở cuối dùng AGPL, nên tránh. `srt` của Anthropic còn là bản xem trước |

### Vòng lặp và nhiều agent (bài 12–15)

| Việc | Nên dùng | Lưu ý |
|---|---|---|
| A2A | Spec 1.0 (03/2026), vào AAIF 08/2026. `a2a-sdk` Python 1.4.0, JS 1.3.0, Go v2.9.0 | Có mTLS và agent card ký JWS, nhưng **không định nghĩa ai được ký**. Xác thực hai phía giữa các tổ chức vẫn cần PKI, liên kết OAuth hoặc gateway (agentgateway, ContextForge) |

### Ngữ cảnh và bộ nhớ (bài 16–21)

| Việc | Nên dùng | Lưu ý |
|---|---|---|
| Nén lịch sử | Nén phía nhà cung cấp (Anthropic đang beta, OpenAI có `/responses/compact`) và middleware của framework | Nén làm vỡ phần tiền tố đã cache, nên nén theo ngưỡng thay vì mỗi lượt |
| Cache | Thứ tự ổn định: công cụ → system prompt → tin nhắn chỉ thêm vào cuối | Mỗi hãng đặt tên trường cache khác nhau. Nên chuẩn hoá về `gen_ai.usage.cache_read.input_tokens` của OTel rồi tự tính tỉ lệ trúng |
| Kho phiên | Mẫu giao diện của OpenAI Agents SDK (get/add/pop/clear), cộng một lớp bọc mã hoá có hạn dùng | Khi huỷ, phải đối soát các lời gọi công cụ đang chạy dở |
| Bộ nhớ dài hạn | **Mem0** 2.2.1 (Apache-2.0: hạn dùng, xoá, chia theo user/agent). **Graphiti** 0.32.1 (nguồn gốc mạnh, theo dõi theo hai trục thời gian, có Relate nhúng được). **Cognee** 1.6.11 (ACL theo người dùng, tenant, vai trò) | Mem0 đã chuyển bộ nhớ dạng graph sang bản trả phí (04/2026). Zep Community Edition ngừng hỗ trợ. Letta giờ là server và CLI. LangMem không phát hành từ 10/2025 |
| Truy hồi theo quyền | **OpenFGA**, **SpiceDB** (có `langchain-spicedb`), **Cerbos** (lọc trước bằng query plan), Oso Cloud, Auth0 FGA | Đều cần một server quyết định quyền (PDP) riêng. Đồng bộ ACL vào chỉ mục là việc của bên tích hợp |
| Rules và skills | **Agent Skills** (spec `SKILL.md`, vào AAIF 10/2026), **AGENTS.md** (AAIF 12/2025, không có schema) | Bộ nạp tự viết được, đơn giản |

### Độ bền (bài 22–23)

| Engine | Dạng | License | Ghi chú |
|---|---|---|---|
| **DBOS** 3.7.0 | Thư viện chạy trong tiến trình, lưu vào Postgres hoặc SQLite | MIT | Engine duy nhất không cần server. Có huỷ, chạy tiếp và tách nhánh |
| **Temporal** 1.37.0 | Server và worker | MIT | Nhiều tích hợp nhất: OpenAI Agents, ADK, LangGraph, AI SDK, Pydantic AI |
| Restate | Server và SDK | Server dùng **BSL 1.1**, SDK MIT | Mỗi phiên bản chuyển sang Apache-2.0 sau 4 năm |
| Inngest | Server hoặc dịch vụ cloud | Server dùng **SSPL** | AgentKit đã đứng yên |
| Dapr Agents 1.1.1 | Sidecar | Apache-2.0 (CNCF) | GA 03/2026 |

Pydantic AI có `StepPersistence`: lưu ảnh chụp sau mỗi bước kèm sổ ghi tác dụng của công cụ. Đây là mẫu tối thiểu nên học theo.

### An toàn (bài 24–27)

| Việc | Nên dùng | Lưu ý |
|---|---|---|
| Chặn chỉ dẫn độc hại | Phần bảo vệ thật là **chính sách tất định**: đánh dấu nội dung không tin cậy, rồi xét quyền trước mỗi lời gọi công cụ, theo kiểu CaMeL, Progent hay Rule of Two. Bộ phân loại (NeMo Guardrails 0.25.0, Guardrails AI 0.11.0, Prompt Guard 2) chỉ dùng để phát hiện và đo | Tấn công thích nghi đã phá **12/12 cách phòng thủ** được thử. Spotlighting gần như không giúp. LLM Guard bị archive 07/2026, LlamaFirewall không có bản mới từ 05/2025 |
| Che đầu ra | **Presidio** 2.2.366 (MIT) cho PII. Mẫu regex (ví dụ luật của Gitleaks) cho bí mật | TruffleHog dùng AGPL, chỉ chạy ngoài tiến trình |
| Uỷ quyền | Phần auth của MCP spec 2026-07-28 (OAuth 2.1, RFC 8707, bắt buộc kiểm `iss`). Extension EMA, dựa trên ID-JAG và RFC 8693, đã Stable. Keycloak để tự host. SPIFFE/SPIRE cho danh tính workload | Auth0 Token Vault là sản phẩm độc quyền, Arcade chạy runtime trên cloud của họ. Broker cấp token thuộc **nền tảng**, AIsdk chỉ cần một giao diện lấy credential |
| Hook | Mẫu chung: before/after và wrap (lồng nhau) quanh cả model lẫn công cụ. Hook có thể sửa đầu vào, chặn, thay đầu ra, hoặc hỏi người duyệt | Tham khảo middleware của LangChain v1 và Hooks của Pydantic AI. Nên chọn rõ kiểm tra đầu vào chạy song song hay chặn trước, vì chạy song song (mặc định của OpenAI Agents SDK) có thể đã tốn token và gọi công cụ trước khi bị chặn |

### Quan sát và kiểm thử (bài 28–30)

| Việc | Nên dùng | Lưu ý |
|---|---|---|
| Vết chạy | OTel SDK phát thẳng các thuộc tính `gen_ai.*` | Quy ước GenAI đã tách sang repo riêng. Bản v0.1.0 có thay đổi phá và **vẫn ở mức "Development"**, nên gom tên thuộc tính vào một module |
| Nơi xem vết | Langfuse (lõi MIT, ClickHouse mua 01/2026), MLflow (Apache-2.0) | Phoenix dùng ELv2 (không phải mã nguồn mở). Backend của Logfire đóng. OpenLLMetry đã về ServiceNow |
| Model giả, ghi và phát lại | Model giả theo kiểu `TestModel`/`FunctionModel` của Pydantic AI. Ghi và phát lại HTTP: vcrpy, pytest-recording (Python); msw, nock (TS) | Ghi và phát lại ở mức lời gọi LLM **chưa có chuẩn** |
| Eval | Inspect AI (MIT, UK AISI), DeepEval (Apache-2.0). Gắn điểm vào vết: MLflow, Langfuse. Sự kiện `gen_ai.evaluation.result` của OTel | promptfoo đã về OpenAI (03/2026). OpenAI Evals đã cũ |

### Tích hợp (bài 31–33)

| Việc | Nên dùng | Lưu ý |
|---|---|---|
| Đẩy sự kiện lên UI | **AG-UI 1.0** (09/2026, MIT). Có sự kiện văn bản, công cụ, trạng thái, suy luận và ngắt để xin duyệt | Do CopilotKit dẫn dắt, chưa thuộc foundation nào. Luồng UI của AI SDK chỉ thông dụng trong thế giới TS và Vercel |
| Chính sách phiên bản | Tham khảo Pydantic AI (không phá trong bản minor, giữ tính năng bị ngừng tới bản major sau), LangChain (LTS), MCP (cửa sổ ngừng hỗ trợ 12 tháng) | Có một loại thay đổi phá mới: trạng thái đã lưu và việc phát lại lần chạy bền. Pydantic AI 2.60 từng làm hỏng việc chạy tiếp các lần chạy đang tạm dừng |

## 4. Khoảng trống chưa ai làm tốt

| # | Khoảng trống | Gần nhất hiện có |
|---|---|---|
| 13 | Trần đủ bước, token, thời gian **và** chi phí trong một chỗ | Mastra (`TokenCostControl`), Pydantic AI (`UsageLimits`); trần thời gian vẫn phải tự làm |
| 15 | A2A có xác thực hai phía giữa các tổ chức | Spec có mTLS và card ký, nhưng không có nơi cấp tin cậy |
| 17 | Báo tỉ lệ trúng cache đã chuẩn hoá giữa các hãng | Chỉ có số token đọc/ghi cache thô |
| 19 | Bộ nhớ có đủ nguồn gốc, hạn dùng, xem/sửa/xoá và tách người dùng | Mem0 có hạn dùng và xoá; Graphiti có nguồn gốc; Cognee có ACL. Chưa ai có đủ cả bốn |
| 20 | Truy hồi lọc theo quyền, trọn gói | Mastra Knowledge (alpha); còn lại là ghép server PDP với retriever |
| 24 | Chặn chỉ dẫn độc hại một cách bền vững | Chỉ thiết kế tất định (CaMeL, Progent) mới hiệu quả, nhưng chưa có thư viện dùng ngay |
| 26 | Uỷ quyền ngắn hạn, agent không giữ bí mật thật | Có chuẩn (RFC 8693, ID-JAG) nhưng SDK chưa tích hợp |
| 29 | Ghi lại và phát lại lần chạy agent | Mới có các dự án nhỏ, chưa có chuẩn |

## 5. Rủi ro của hệ sinh thái

- **Chuỗi cung ứng:**
  - LiteLLM bị phát hành bản độc hại hai lần: 1.82.7 và 1.82.8 (03/2026), rồi 1.107.0 (10/2026, chỉ thấy các hãng bảo mật báo).
  - Hơn 140 gói `@mastra/*` bị cài cửa sau qua script `postinstall` (06/2026).
  - Vì vậy AIsdk cần ghim phiên bản, kiểm nguồn gốc gói, giữ cây phụ thuộc nhỏ, và tự phát hành kèm provenance.
- **Mua bán và đổi hướng:**
  - Portkey về Palo Alto Networks; Langfuse về ClickHouse; promptfoo về OpenAI; Traceloop (OpenLLMetry) về ServiceNow; Protect AI về Palo Alto Networks, sau đó LLM Guard bị archive.
  - Daytona chuyển sang mã đóng.
- **License:** Restate (BSL), Inngest (SSPL), Phoenix (ELv2), thư mục `ee/` của Mastra, Claude Agent SDK (điều khoản thương mại), TruffleHog (AGPL), model Llama Guard (license cộng đồng Llama).
- **Tốc độ thay đổi:** OpenAI Agents SDK và Claude Agent SDK vẫn ở 0.x và ra bản mới hằng tuần. CrewAI từng phá giao diện ngay trong bản vá.

## 6. Khuyến nghị

### Nguyên tắc

1. **AIsdk giữ hợp đồng, framework nằm sau adapter.** Hợp đồng gồm kiểu dữ liệu, sự kiện, hook, chính sách và lỗi.
2. **Chuẩn mở là định dạng:** MCP, A2A, AG-UI, OTel GenAI, Agent Skills/AGENTS.md, OAuth 2.1/RFC 8693. Đổi chủ hay đổi license thì không ảnh hưởng tới giao diện của AIsdk.
3. **Thư viện mặc định phải chạy trong tiến trình.** Dịch vụ ngoài (Temporal, PDP, broker credential) để tuỳ chọn, hoặc giao cho nền tảng.

### Chọn nền

| Nếu chọn | Xây trên | Lý do |
|---|---|---|
| Python | **Pydantic AI 2.x** làm runtime tham chiếu | MIT; phủ rộng nhất (khoảng 25/33); chính sách phiên bản rõ; OTel chuẩn; nối được với 9 engine chạy bền; có sẵn model giả |
| TypeScript | **Vercel AI SDK 7** cho model, UI và OTel. Mượn ý tưởng của Mastra (processor, chặn theo chi phí, Knowledge scopes) và LangGraph.js (chạy bền) | AI SDK có chính sách phiên bản tốt nhất ở TS. Mastra phủ rộng nhưng vướng thư mục `ee/` và sự cố chuỗi cung ứng |
| Cả hai | Viết hợp đồng chung bằng JSON Schema (sự kiện, cấu hình, chính sách) trước, rồi hiện thực theo từng ngôn ngữ | Giữ hành vi giống nhau giữa hai ngôn ngữ |

Không nên dùng làm lõi:
- Claude Agent SDK: chỉ dùng model Claude, theo điều khoản thương mại, chạy binary con. Có thể nối vào như một "harness" tuỳ chọn.
- OpenAI Agents SDK: 0.x, thiên về OpenAI.
- CrewAI, LlamaIndex, smolagents, VoltAgent, Inngest AgentKit: kém ổn định hoặc đã chậm lại.

### Ghép (dùng lại, đặt sau interface của AIsdk)

| Interface của AIsdk | Hiện thực mặc định | Thay thế |
|---|---|---|
| ModelProvider | Lớp provider của framework nền, hoặc any-llm | LiteLLM (ghim phiên bản kèm hash) |
| StructuredOutput | Schema chặt của nhà cung cấp, cộng kiểm tra và hỏi lại | Instructor |
| ToolSource | SDK MCP v2 tier 1 | — |
| RemoteAgent | `a2a-sdk` | — |
| UiEventStream | AG-UI 1.0 | Luồng UI của AI SDK (TS) |
| Sandbox | microsandbox (nhúng được) | E2B infra, OpenSandbox, k8s agent-sandbox |
| Durability | DBOS | Temporal |
| SessionStore | SQLite, Postgres | Redis |
| Memory | Mem0 OSS | Graphiti, Cognee |
| Retriever có quyền | Interface lọc trước / lọc sau | OpenFGA, SpiceDB, Cerbos |
| Redactor | Presidio, cộng regex cho bí mật | — |
| Tracer | OTel SDK + `gen_ai.*` | Xuất sang Langfuse, MLflow |
| Eval | Inspect AI hoặc DeepEval, ghi điểm bằng `gen_ai.evaluation.result` | — |

### Tự làm (phần khác biệt của AIsdk)

1. **Lớp chính sách công cụ tất định** (#10, #24). Đánh dấu nguồn và mức tin cậy của từng nội dung, quyết định duyệt/chặn/hỏi trước mỗi lời gọi công cụ, và mặc định chặn khi không chắc.
2. **Ngân sách cho mỗi lần chạy** (#13): bước, token, thời gian, chi phí, kèm cách dừng gọn.
3. **Chuẩn hoá token, chi phí và cache** (#6, #17) về thuộc tính OTel, rồi tự tính tỉ lệ trúng cache.
4. **Ghi lại và phát lại** ở mức lời gọi model và công cụ (#29). Khi chạy CI chỉ phát lại, gặp lời gọi chưa ghi thì báo lỗi.
5. **Giao diện lấy credential** (#26). Chỉ nhận token ngắn hạn, có giới hạn đối tượng dùng (audience), lấy qua RFC 8693. Broker thuộc nền tảng.
6. **Retriever theo quyền** (#20). Có hai chế độ lọc trước và lọc sau, lấy người dùng từ ngữ cảnh lần chạy, mặc định chặn khi không chắc.
7. **Lớp bọc bộ nhớ** (#19), bổ sung nguồn gốc, hạn dùng, tách người dùng và API xem/sửa/xoá trên kho bên dưới.
8. **Hồ sơ A2A có xác thực hai phía** (#15): mTLS, card ký, và nơi cấp tin cậy lấy từ nền tảng.
9. **Chính sách phiên bản** (#33), gồm cả độ tương thích của trạng thái đã lưu và của việc phát lại lần chạy bền.

### Bước tiếp theo đề xuất

1. Chốt ngôn ngữ đầu tiên: Python, TypeScript hay cả hai.
2. Viết ADR cho hợp đồng lõi: kiểu tin nhắn, sự kiện, hook, lỗi.
3. Thêm CI chạy test cho repo.
4. Làm lát đầu tiên: nhóm Kết nối model (#1–6), Vòng lặp (#12–13), Hook (#27) và vết chạy OTel (#28).

## Giới hạn của báo cáo

- Phiên bản và ngày lấy từ PyPI và npm ngày 02/12/2026.
- Nhiều trang tài liệu bị chặn mạng (ví dụ docs.langchain.com, vercel.com, docs.temporal.io, docs.mem0.ai, learn.microsoft.com). Thay vào đó, đã đọc tài liệu nguồn trên GitHub và đọc thẳng gói npm/PyPI.
- GitHub API bị chặn nên không có số sao chính xác. Vài mốc thời gian chỉ lấy được từ kết quả tìm kiếm hoặc nguồn thứ cấp.
- Ma trận là đánh giá từ tài liệu, chưa chạy thử. Các ô "?" và vài ô ◐ cần kiểm lại trước khi ra quyết định.

## Nguồn chính

- Phiên bản: [PyPI](https://pypi.org), [npm](https://www.npmjs.com), như trong bảng.
- MCP spec 2026-07-28: [changelog](https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/changelog.mdx).
- A2A: [specification](https://github.com/a2aproject/A2A/blob/main/docs/specification.md), [CHANGELOG](https://github.com/a2aproject/A2A/blob/main/CHANGELOG.md).
- AG-UI: [README](https://github.com/ag-ui-protocol/ag-ui/blob/main/README.md).
- OTel GenAI: [semantic-conventions-genai](https://github.com/open-telemetry/semantic-conventions-genai).
- Agent Skills: [specification](https://github.com/agentskills/agentskills/blob/main/docs/specification.mdx). AGENTS.md: [agentsmd/agents.md](https://github.com/agentsmd/agents.md).
- AAIF thêm 4 dự án (22/10/2026): [Linux Foundation](https://www.linuxfoundation.org/press/agentic-ai-foundation-announces-four-new-projects-agent-skills-open-responses-openenv-and-opensandbox).
- Pydantic AI: [version policy](https://github.com/pydantic/pydantic-ai/blob/main/docs/version-policy.md), [Harness](https://github.com/pydantic/pydantic-ai/blob/main/docs/harness/index.md).
- AI SDK 7: [versioning](https://unpkg.com/ai@7.0.187/docs/08-migration-guides/00-versioning.mdx).
- Mastra: [LICENSE](https://unpkg.com/@mastra/core@1.86.0/LICENSE.md), [sự cố 06/2026](https://www.microsoft.com/en-us/security/blog/2026/06/17/postinstall-payload-inside-mastra-npm-supply-chain-compromise/).
- LiteLLM: [sự cố 03/2026](https://docs.litellm.ai/blog/security-update-march-2026).
- Tấn công thích nghi phá 12 cách phòng thủ: [arXiv 2510.09023](https://arxiv.org/abs/2510.09023v1). Progent và phòng thủ ngoài băng: [arXiv 2606.26479](https://arxiv.org/html/2606.26479v1).
- DBOS: [README](https://github.com/dbos-inc/dbos-transact-py). Restate: [LICENSE](https://github.com/restatedev/restate/blob/main/LICENSE). Inngest: [LICENSE](https://github.com/inngest/inngest/blob/main/LICENSE.md).
- Daytona đóng mã: [README](https://github.com/daytonaio/daytona/blob/main/README.md).

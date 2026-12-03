# Thí nghiệm proxy: ghim host và khoá cache cho Claude Code với DeepSeek

Ngày: 03/12/2026. Model: `deepseek/deepseek-v4.1-flash-1017` qua OpenRouter. Harness: Claude Code thật (`claude -p`).
Proxy: [`tests/experiments/cache_proxy.py`](../../tests/experiments/cache_proxy.py). Khung chạy:
[`tests/experiments/cc_replay.py`](../../tests/experiments/cc_replay.py). Số liệu thô: [`cc-proxy/results.json`](cc-proxy/results.json).
Thí nghiệm trước: [DeepSeek trong Claude Code làm lại 8 commit](deepseek-claude-code.md).

## Vì sao làm

Thí nghiệm trước thấy 3 lượt mất cache giữa chừng và lượt đầu của mỗi lần chạy luôn lạnh. Giả thuyết là OpenRouter đổi host, vì Claude Code không ghim
host và không gửi khoá cache. Claude Code không cho biết host nào trả lời, nên giả thuyết đó chưa được chứng minh. Ngoài ra, model này có 54 host
trên OpenRouter, giá chênh nhau tới 15 lần.

## Cách làm

Một proxy nhỏ đứng giữa Claude Code và OpenRouter, chuyển tiếp nguyên request và stream. Mỗi commit chạy ba nhóm, xen kẽ nhau:

- **none:** gọi thẳng OpenRouter như lần trước.
- **key:** qua proxy, thêm `prompt_cache_key` riêng cho từng lần chạy (OpenRouter gọi đây là sticky routing).
- **pin:** qua proxy, thêm khoá và ghim một host: `provider.only = ["deepinfra/fp8"]`, `allow_fallbacks = false`.

Host trả lời mỗi lượt được đọc từ `provider` trong `message_start`, ở cả ba nhóm. Đề bài, quyền hạn và cách chấm giống thí nghiệm trước. Có 8 commit,
cộng một lần chạy lại `5a72aeb`, tức 27 lần chạy. Hiệu số `usage` của khoá cả buổi bằng đúng tổng giá các lời gọi ($0,38851), nên giá từng lời gọi
là số chính xác. Chỗ lệch 17% ở thí nghiệm trước là do khoá cập nhật trễ.

## Kết quả theo nhóm

| Nhóm | Đạt | Chi phí thật | Trung vị một lần | Thời gian | Lượt | Cache trúng | Lượt mất cache | Đổi host giữa chừng | Số host đã gặp | Nếu tính theo giá DeepInfra | Nếu tính theo giá Sail |
|---|---|---|---|---|---|---|---|---|---|---|---|
| none | 9/9 | $0,1608 | $0,0144 | 957,8 s | 160 | 91,5% | 2 | 0 | 9 | $0,1015 | $0,0381 |
| key | 9/9 | $0,1391 | $0,0096 | 890,1 s | 162 | 91,4% | 5 | 3 | 8 | $0,0981 | $0,0367 |
| pin | 9/9 | $0,0886 | $0,0105 | 1147,8 s | 176 | 95,0% | 0 | 0 | 1 | $0,0895 | $0,0375 |

Hai cột cuối tính lại chi phí của cùng các token theo đúng một bảng giá (DeepInfra fp8, hoặc Sail Research fp4, host rẻ nhất). Nhờ vậy tách được phần
nhờ cache ra khỏi phần do đơn giá của host. Cách tính lại khớp với số thật: các lần chạy ghim DeepInfra lệch không quá 1,1%.

## Từng commit

Mỗi ô ghi: chi phí thật · cache trúng · số lượt · host · lượt mất cache.

| Commit | none | key | pin |
|---|---|---|---|
| `e9c3961` | $0,002578 · 86% · 9 lượt · Cloudflare | $0,001693 · 85% · 8 lượt · Pearl Research | $0,002145 · 84% · 7 lượt · DeepInfra |
| `5a72aeb` | $0,014704 · 95% · 29 lượt · Relace | $0,006493 · 94% · 21 lượt · Pearl Research | $0,010510 · 96% · 30 lượt · DeepInfra |
| `5871a97` | $0,014390 · 93% · 20 lượt · Pareto Inference | $0,010078 · 92% · 26 lượt · Pearl Research · mất cache 6 | $0,011673 · 97% · 33 lượt · DeepInfra |
| `8ef5a5c` | $0,014388 · 92% · 14 lượt · DigitalOcean | $0,008384 · 95% · 21 lượt · DeepInfra | $0,010954 · 95% · 22 lượt · DeepInfra |
| `5d172f8` | $0,008156 · 68% · 9 lượt · Morph · mất cache 2 | $0,007809 · 91% · 14 lượt · DeepInfra | $0,007022 · 91% · 14 lượt · DeepInfra |
| `7517b0d` | $0,015808 · 93% · 18 lượt · Particle AI | $0,011966 · 59% · 8 lượt · Fireworks/Morph · mất cache 3, 4 | $0,007097 · 88% · 10 lượt · DeepInfra |
| `45424ec` | $0,044241 · 83% · 16 lượt · Crusoe · mất cache 6 | $0,025797 · 94% · 16 lượt · DigitalOcean | $0,013337 · 93% · 13 lượt · DeepInfra |
| `9ecc934` | $0,036011 · 93% · 24 lượt · Fireworks | $0,057249 · 90% · 24 lượt · Tenstorrent/PrimeIntellect/InferenceNet · mất cache 2, 12 | $0,017652 · 96% · 23 lượt · DeepInfra |
| `5a72aeb-run2` | $0,010508 · 94% · 21 lượt · Cohere | $0,009620 · 95% · 24 lượt · DeepInfra | $0,008250 · 96% · 24 lượt · DeepInfra |

## Trả lời bốn câu hỏi

**1. Mất cache có phải do đổi host không? Chỉ một phần, nên giả thuyết của thí nghiệm trước đúng một nửa.**
- Có 7 lượt mất cache. 3 lượt trùng lúc đổi host, và cả 3 đều ở nhóm key. 4 lượt còn lại mất cache **ngay trên cùng một host** (Pearl Research, Morph
  hai lần, Crusoe): có thể host đó chạy nhiều máy bên trong, hoặc đã xoá cache sớm.
- Không ghim gì thì 9/9 lần chạy đều ở yên một host từ đầu tới cuối, nhưng mỗi lần chạy rơi vào một host khác nhau (9 host cho 9 lần).
- Ghim DeepInfra: **0 lượt mất cache, 0 lần đổi host** trong 176 lượt.

**2. Ghim host có bịt được không, và tiết kiệm bao nhiêu? Bịt được. Nhưng tiền tiết kiệm chủ yếu đến từ đơn giá của host, không phải từ cache.**
- Tiền thật: pin rẻ hơn none **44,9%** ($0,0886 so với $0,1608).
- Tính cùng giá DeepInfra: pin chỉ rẻ hơn none **11,8%** và rẻ hơn key 8,7%. Đó là phần nhờ cache ổn định (trúng 95,0% so với 91,5%).
- Phần còn lại là do khi không ghim, các lần chạy rơi vào những host đắt hơn: Crusoe, DigitalOcean, Fireworks, Particle AI…
- Chỉ thêm khoá (key) thì gần như không giúp gì: tính cùng giá chỉ rẻ hơn none 3,4%, mà còn đổi host 3 lần. Ở mẫu này, sticky routing không giữ được
  host.
- Nếu ghim vào host rẻ nhất (Sail Research fp4), cùng các token đó chỉ tốn khoảng $0,038, tức **rẻ hơn khoảng 77%** so với không ghim. Nhưng chất lượng của
  bản fp4 chưa được kiểm ở đây.

**3. Vì sao lượt đầu luôn lạnh? Do system prompt của Claude Code đổi giữa các lần chạy, không phải do host.**
- Cả khi ghim cùng một host, lượt đầu của mỗi lần chạy vẫn chỉ đọc 384 tới 512 token từ cache.
- Proxy thấy phần định nghĩa công cụ giống hệt nhau ở mọi lần chạy, nhưng system prompt (5.682 ký tự) khác nhau từ ký tự 2.485 trở đi, tức chỉ 43,7% đầu
  là giống.
- Chỗ khác là đường dẫn thư mục bộ nhớ của Claude Code (`You have a persistent file-based memory at /tmp/ccr-config-…/projects/-tmp-ccr-…/memory/`),
  được ghép từ thư mục cấu hình và thư mục làm việc. Thí nghiệm dùng thư mục tạm mới cho mỗi lần chạy, nên chỗ này luôn khác.
- Khi dùng thật (cùng thư mục dự án, cùng cấu hình), đoạn này sẽ giống nhau. Phần sau đó có còn chỗ nào đổi không thì thí nghiệm này chưa đo.
- Dù sao lượt đầu cũng rẻ: khoảng 11.200 token, chừng $0,0011 mỗi lần chạy theo giá DeepInfra.

**4. Ghim host phải trả giá gì?**
- **Chậm hơn một chút mỗi lượt:** 6,52 giây so với 5,99 (none) và 5,49 (key).
- Tổng thời gian dài hơn 20% (1147,8 s so với 957,8 s), một phần do số lượt nhiều hơn (176 so với 160). Đây là dao động của model, không do ghim.
- Thời gian chờ byte đầu tiên qua proxy lại nhanh hơn: trung vị 0,61 s (pin) so với 0,875 s (key).
- **Không có dự phòng:** có 1 lời gọi bị host ghim trả lỗi 400 (`5a72aeb`, lượt có 46 tin nhắn). Claude Code tự gọi lại, lần chạy vẫn đạt. Nếu host
  sập hẳn thì cả lần chạy sẽ hỏng. Mẫu này chưa gặp trường hợp đó.

## Kết luận: có nên làm gateway không?

**Có, nhưng vì một lý do khác với lý do ban đầu.** Cache trong một lần chạy vốn đã tốt (91% khi không làm gì). Ghim host chỉ thêm khoảng 12% nhờ cache.
Cái lợi lớn là **chọn được host và biết trước giá**: không ghim thì mỗi lần chạy rơi vào một host ngẫu nhiên trong 54 host, giá chênh tới 15 lần. Một
gateway gọn nên làm bốn việc:

1. Ghim theo một **danh sách host có thứ tự** (`only` vài host và `allow_fallbacks = true` trong danh sách đó). Như vậy vừa có giá và cache ổn định, vừa
   còn dự phòng.
2. Chọn host theo giá **và** chất lượng: cần một thí nghiệm riêng cho fp4 so với fp8 trước khi chọn host rẻ nhất.
3. Ghi chi phí thật của từng lời gọi, vì Claude Code tự báo sai khoảng 40 lần, và đặt trần ngân sách.
4. Khoá cache là tuỳ chọn: một mình nó không giữ được host.

Proxy của thí nghiệm (khoảng 250 dòng, chỉ dùng thư viện chuẩn) đã chứng minh cách này chạy được với Claude Code mà không phải sửa gì ở Claude Code.

## Giới hạn

- Mỗi commit chạy một lần cho mỗi nhóm; số lượt dao động lớn giữa các lần chạy (cùng commit `7517b0d` mất từ 8 tới 18 lượt tuỳ lần). Đây là chiều hướng, không phải
  thống kê.
- Chỉ ghim một host (DeepInfra fp8). Chi phí trên các host khác là tính lại từ token, không phải chạy thật.
- Thư mục tạm mới cho mỗi lần chạy làm lượt đầu lạnh. Cache giữa các lần chạy trong một dự án thật chưa được đo.

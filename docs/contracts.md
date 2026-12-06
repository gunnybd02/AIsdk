# Hợp đồng dữ liệu cho bên tích hợp

Một công cụ khác (ví dụ AISDLC, vốn chỉ dùng thư viện chuẩn của Python) dùng AIsdk mà không cần `import aisdk`: nó gọi lệnh
`aisdk`, rồi đọc JSON lệnh in ra và tệp ghi chép của gateway. Trang này nêu những đầu ra mà bên ngoài được phép dựa vào. Mỗi đầu ra
có một tệp JSON Schema trong [`schemas/`](schemas/) và một số phiên bản. Test của AIsdk kiểm đầu ra thật theo đúng các tệp đó, nên
dạng dữ liệu không thể đổi ngầm.

| Đầu ra | Lệnh hoặc nguồn | Schema | Phiên bản nằm ở |
|---|---|---|---|
| Kết quả chuyển đồ nghề | `aisdk transfer --json` | [`transfer-result.v1.json`](schemas/transfer-result.v1.json) | trường `"schema": 1` |
| Một dòng báo cáo | `aisdk gateway report --json` (theo host, `--by agent`, `--by session`) | [`report-row.v1.json`](schemas/report-row.v1.json) | trường `"schema": 1` của mỗi dòng |
| Bản ghi quan sát, preset `aisdk` | tệp `sink` khi `observe = 1` | [`observe-aisdk.v1.json`](schemas/observe-aisdk.v1.json) | tên preset |
| Bản ghi quan sát, preset `aisdlc` | tệp `sink` khi `observe = 1` | [`observe-aisdlc.v1.json`](schemas/observe-aisdlc.v1.json) | tên preset |

Bản ghi quan sát không có trường `schema`: trường `table` của preset `aisdlc` chỉ đích danh bảng đích, nên mỗi hàng chỉ mang đúng
các cột của bảng đó. Phiên bản của chúng là tên preset. Một thay đổi phá vỡ sẽ là preset mới (`aisdlc-v2`), còn preset cũ giữ
nguyên.

## Khi nào lên phiên bản

- **Thêm một trường:** vẫn là phiên bản 1. Tệp schema được cập nhật trong cùng thay đổi, và CHANGELOG ghi lại. Bên đọc nên bỏ
  qua trường lạ.
- **Đổi tên, đổi kiểu, bỏ một trường, hay đổi nghĩa:** lên phiên bản 2, với tệp `*.v2.json` mới. Bản 1 được giữ trong ít nhất
  một bản phát hành, kèm ghi chú trong CHANGELOG.

## Dùng một bản cố định

Bên tích hợp nên cài theo tag, để một thay đổi trên `main` không tới tay họ trước khi họ chọn:

```bash
pip install "git+https://github.com/gunnybd02/AIsdk@v0.1.0"
```

## Đọc từ ngoài, ví dụ

```python
import json, subprocess

done = subprocess.run(["aisdk", "transfer", "--config", "transfer.toml", "--json"], capture_output=True, text=True, check=True)
result = json.loads(done.stdout)
assert result["schema"] == 1
env = result["env"]          # ví dụ {"CODEX_HOME": "..."}: các biến để chạy harness
```

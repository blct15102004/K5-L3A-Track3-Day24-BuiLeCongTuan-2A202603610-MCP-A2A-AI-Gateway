# Báo cáo Day 24 · Track 3 · Bùi Lê Công Tuấn · 2A202603610

Fork: https://github.com/blct15102004/K5-L3A-Track3-Day24-BuiLeCongTuan-2A202603610-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: *(sẽ cập nhật mã commit sau khi commit trước thí nghiệm)*

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Không có lỗi 503 tiêm vào nên toàn bộ 561 request (trên 100 case) thành công ngay ở lần thử đầu tiên, không cần retry và không có case nào rơi vào fallback. |
| `fault=0.05` | `~30` | `0` | Với xác suất lỗi p = 0,05 trên ~561 request, số lần thử lại kỳ vọng khoảng 561 × (0,05 + 0,05^2) ≈ 29–30. Xác suất một request trượt cả 3 lần thử (`max_attempts=3`) là 0,05^3 = 0,000125 (kỳ vọng ~0,07 request trên toàn bộ 100 case), nên retry che được hầu hết lỗi và `fallback_cases` dự kiến bằng 0. |
| `fault=0.2` | `~135` | `4–5` | Với p = 0,2 trên ~561 request, số retry kỳ vọng khoảng 561 × (0,2 + 0,2^2) ≈ 134–135. Xác suất một request trượt cả 3 lần thử là 0,2^3 = 0,008, tương ứng kỳ vọng 561 × 0,008 ≈ 4,5 request vượt quá ngưỡng retry và làm 4–5 case rơi vào `insufficient_evidence` fallback. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

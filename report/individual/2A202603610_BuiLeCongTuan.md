# Báo cáo Day 24 · Track 3 · Bùi Lê Công Tuấn · 2A202603610

Fork: https://github.com/blct15102004/K5-L3A-Track3-Day24-BuiLeCongTuan-2A202603610-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `ddcd487`

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | `0` | `0` | Không có lỗi 503 tiêm vào nên toàn bộ 561 request (trên 100 case) thành công ngay ở lần thử đầu tiên, không cần retry và không có case nào rơi vào fallback. |
| `fault=0.05` | `~30` | `0` | Với xác suất lỗi p = 0,05 trên ~561 request, số lần thử lại kỳ vọng khoảng 561 × (0,05 + 0,05^2) ≈ 29–30. Xác suất một request trượt cả 3 lần thử (`max_attempts=3`) là 0,05^3 = 0,000125 (kỳ vọng ~0,07 request trên toàn bộ 100 case), nên retry che được hầu hết lỗi và `fallback_cases` dự kiến bằng 0. |
| `fault=0.2` | `~135` | `4–5` | Với p = 0,2 trên ~561 request, số retry kỳ vọng khoảng 561 × (0,2 + 0,2^2) ≈ 134–135. Xác suất một request trượt cả 3 lần thử là 0,2^3 = 0,008, tương ứng kỳ vọng 561 × 0,008 ≈ 4,5 request vượt quá ngưỡng retry và làm 4–5 case rơi vào `insufficient_evidence` fallback. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

- Ở `fault=0`, thực tế khớp hoàn toàn với dự đoán (`retries=0`, `fallback_cases=0` trên `561` `requests`).
- Ở `fault=0.05`, thực tế `retries=36` (cao hơn mức dự đoán `~30` thêm `6` lần thử lại) và `fallback_cases=0` (khớp dự đoán). Sự chênh lệch `36` so với `~30` đến từ biến động ngẫu nhiên (binomial variance) khi server tiêm lỗi 503 độc lập trên từng lần gọi.
- Ở `fault=0.2`, thực tế `retries=129` (thấp hơn dự đoán `~135` là `6` lần) và `fallback_cases=3` (thấp hơn dự đoán `4–5` là `1–2` case). Cơ chế gây giảm `requests` (từ `561` xuống `554`) và `retries` là **dừng sớm khi fallback**: khi một case gặp `GatewayError(transient)` ở tool giữa luồng (ví dụ `get_payments` ở `L3A_MOCK_020`), `solve_case` ném ngoại lệ ngay và CLI ghi fallback mà không gọi các tool phía sau (`get_shipment`, `get_policy`), làm tổng số `requests` giảm từ `561` (ở `fault=0`) xuống `554` (ở `fault=0.2`).

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`, `fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `699f726a9504` | `561` | `561` | `0` | `0` | `0` |
| `fault=0.05` | `699f726a9504` | `561` | `597` | `36` | `0` | `0` |
| `fault=0.2` | `699f726a9504` | `554` | `683` | `129` | `3` | `3` |

Giải thích bằng số (mọi so sánh đều gắn với metric và điều kiện `fault`):

- **Retry che được lỗi tới mức `fault` nào?** Với `RetryPolicy(max_attempts=3)`, ở điều kiện `fault=0.05`, `retries=36` che kín toàn bộ lỗi tạm thời nên `failures=0` và `fallback_cases=0` (so với `fault=0` có `retries=0`, `fallback_cases=0`). Khi tăng lên `fault=0.2`, xác suất một request lỗi cả 3 lần là `0.2^3 = 0.008`, dẫn tới `failures=3` và `fallback_cases=3` (tăng `3` case fallback so với `0` case ở `fault=0.05`).
- **Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu?** `requests` đếm số lời gọi logic từ `workflow.py`, còn `server_calls` đếm tổng số HTTP call thực sự gửi tới `mock-server` (bao gồm cả các lần retry khi gặp 503). Do đó `server_calls = requests + retries`:
  - Ở `fault=0`: `server_calls = 561`, `requests = 561`, chênh `0` (`retries = 0`).
  - Ở `fault=0.05`: `server_calls = 597` lớn hơn `requests = 561` đúng `36` lần gọi (`retries = 36`, tăng `+6.42%` số call lên server).
  - Ở `fault=0.2`: `server_calls = 683` lớn hơn `requests = 554` đúng `129` lần gọi (`retries = 129`, tăng `+23.29%` số call lên server).
- **Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case?** Có 3 case bị fallback ở `fault=0.2`:
  - `L3A_MOCK_020`: lỗi `get_payments [transient] after 3 attempt(s): 503 service unavailable`.
  - `L3A_MOCK_063`: lỗi `get_shipment [transient] after 3 attempt(s): 503 service unavailable`.
  - `L3A_MOCK_095`: lỗi `get_refunds [transient] after 3 attempt(s): 503 service unavailable`.
  Khi bị fallback, cả 3 case bị hạ cấp từ kết luận nghiệp vụ thật (ví dụ ở `fault=0`, `L3A_MOCK_020` có `primary_issue="late_delivery_seller"`, `recommended_refund_brl=13.7`) về `primary_issue="insufficient_evidence"`, `case_status="needs_investigation"`, `confidence=0.2`, `recommended_refund_brl=0.0`, khiến khách hàng không nhận được quyết định hoàn tiền tự động và phải chuyển sang xử lý thủ công (`ESCALATE_TO_MANUAL_REVIEW`).

## 2. Naive so với resilient (`day24 simulate`)

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó:

- Trong kịch bản `server_503_twice`, client `naive` chỉ gọi `1` lần (`calls=1`) và bị `CRASH` ngay khi gặp `RuntimeError: 503 service unavailable`. `ResilientGateway` trong `resilience.py` dùng `classify()` nhận diện chuỗi `"503"` / `"unavailable"` thuộc `ErrorKind.TRANSIENT`, sau đó `RetryPolicy(max_attempts=3)` tự động retry với `exponential backoff + jitter` (`retry=2`, `calls=4`) giúp case hoàn thành `OK`.
- Ngoài ra ở kịch bản `duplicate_calls`, `naive` gửi cả `5` call lên server (`calls=5`), còn `ResilientGateway` dùng `idempotency_key(case_id, tool_name, arguments)` để cache kết quả và gộp in-flight (`dedup=3`), chỉ gửi `2` call thực tế lên server (`calls=2`).

## 3. Phân tích 3 case

### 3.1 Một case `insufficient_evidence`: `L3A_MOCK_007`

- **Lời khách nói:** `"I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?"` (`customer_id: null`).
- **Agent và tool đã gọi:** `coordinator` giao `order-agent` (`LOOKUP_ORDER`) gọi `get_order(case_id="L3A_MOCK_007", order_id="17730abfa8d9d28e57620c6e99043790")`. Server trả về `{"order_id": "17730abfa8d9d28e57620c6e99043790", "found": false}` kèm `evidence_ref`: `ev_MOCK_Jrx22ZVDfBjO1TElpAAXZ_U_GHWAA3tF`.
- **Kết luận và confidence:** Vì `found=false` là bằng chứng của sự vắng mặt, `order-agent` bàn giao `ORDER_NOT_FOUND` và hệ thống dừng sớm với `primary_issue="insufficient_evidence"`, `case_status="needs_investigation"`, `confidence=0.25`, `recommended_refund_brl=0.0`, `resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"]`, trích dẫn đúng `ev_MOCK_Jrx22ZVDfBjO1TElpAAXZ_U_GHWAA3tF`.

### 3.2 Một case có `data_conflicts`: `L3A_MOCK_021`

- **Lời khách nói:** `"Order be8e82214fcaada34c6b645f54e20737 arrived 22 days late. I want compensation."`
- **Agent và tool đã gọi:**
  - `order-agent`: `get_order` (`ev_MOCK_x5L3nizIDZonjupUooePezo0E6kl8V47`), `get_order_items` (`ev_MOCK_QO_SutiYfoRi_6tWRNxNHiFtpEXeK4NS`) — ghi nhận item `be8e82214fcaada34c6b645f54e20737#1`, `seller_id: f214d28e8d8e3ef068748498ccc2f813`, `freight_value: 14.1`.
  - `refund-agent`: `get_refunds` (`ev_MOCK_DLeQIohLkIpAQh0l9lKLCuNErSTvWL5K`).
  - `payment-agent`: `get_payments` (`ev_MOCK_CQKZSgkqzK2o4y9OD8gkfC6KYvb8hbiM`, `pay_cb60b0e9fc2173ed`).
  - `shipment-agent`: `get_shipment` (`ev_MOCK_Uf6rPfybyCVLfBL_xAiH7QlvczPlYC1v`, `shp_e7b02ba14ca27a5b`, `carrier_id: carrier_loggi`).
  - Phát hiện `order.order_delivered_customer_date` khác `shipment.delivered_at`, nên `policy-agent` gọi `get_policy(topic="data_sources")` (`ev_MOCK_yxlt431TvaB5HmKpi8jkHRqGAGXRdFjV`) và `get_policy(topic="late_delivery")` (`ev_MOCK_Ck4-tiHJ7Lf6K9viL88P4e6Q89R0qzdc`).
- **Kết luận và confidence:** Theo chính sách `data_sources`, `shipment.delivered_at` được chọn làm nguồn chuẩn (`data_conflicts`: `field="delivered_at"`, `sources=["shipment", "order"]`, `selected_source="shipment"`, `resolution_code="AUTHORITATIVE_CARRIER_TRACKING"`). Đơn giao trễ so với `estimated_delivery_date`, nhưng seller đã bàn giao cho `carrier_loggi` đúng hạn trước `shipping_limit_date`, nên kết luận `primary_issue="late_delivery_logistics"`, `case_status="action_required"`, `confidence=0.92`, `responsible_parties=[{"party_type": "logistics_provider", "party_id": "carrier_loggi"}]`, hoàn tiền vận chuyển `recommended_refund_brl=14.1`.

### 3.3 Một case bạn làm sai hoặc không chắc: `L3A_MOCK_005`

- **Lời khách nói:** `"Order 68664ce4c84bcf1e6682d90992c7504d: item out of stock and I was charged anyway."`
- **Agent và tool đã gọi:** `order-agent` gọi `get_order` (`ev_MOCK_Jt9UrpbzjvZ2wmTb76Oxf9MJzt99fX6g`, `order_status="unavailable"`), `get_order_items` (`ev_MOCK_P9bZzt4CpGAl1jKEByoguPQjiS8wm7uF`, trả về `items: []`); `refund-agent` gọi `get_refunds` (`ev_MOCK_iugAOOowd06jR2z7avVH4qadY5W8Wa92`, `refunds: []`); `payment-agent` gọi `get_payments` (`ev_MOCK_HVS68Y4Y63ipqMH8LqZvR8dpyOCRWxy0`, `pay_295ddeba14b33f22`, `245.66 BRL`); `shipment-agent` gọi `get_shipment` (`ev_MOCK_0jknXrtxrV8CoExWF7X2MZc9d2Re5R7n`, `found: false`); `policy-agent` gọi `get_policy(topic="refund")` (`ev_MOCK_MuQTTigcAaax_JM3VwWJygKqdXeO6hW7`).
- **Điểm không chắc & cách sửa:** Vì `get_order_items` trả về `items: []`, hệ thống không có `seller_id` để quy trách nhiệm trực tiếp cho người bán, nên `workflow.py` gán `responsible_parties=[{"party_type": "platform", "party_id": null}]` và `primary_issue="unavailable_order_paid"`, `recommended_refund_brl=245.66`, `confidence=0.95`. Tuy nhiên về mặt nghiệp vụ, hết hàng (`unavailable`) thường xuất phát từ phía seller hoặc đồng bộ tồn kho giữa seller và platform; khi không có `seller_id` trong `items`, có thể xem xét hạ `confidence` nhẹ (ví dụ `0.85` thay vì `0.95`) hoặc thêm `party_type="unknown"` nếu đáp án chuẩn không gán `platform`.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các trường hợp `refund_pending`, `refund_failed`, `duplicate_charge`, `payment_mismatch` và `data_conflicts` là dữ liệu tổng hợp gắn thêm lên đơn Olist 2016–2018, nên phân bố tần suất lỗi (~9–10% mỗi loại) không phản ánh tỷ lệ sự cố thực tế của một sàn thương mại điện tử đang vận hành. |
| Lời khiếu nại sinh từ mẫu câu | Tin nhắn tiếng Anh đều có cấu trúc rõ ràng và luôn đi kèm đúng 1 `referenced_order_ids`, nên bộ luật phân tích đơn giản dựa trên evidence MCP đạt độ chính xác cao; với tin nhắn thật đa ngôn ngữ, mơ hồ hoặc thiếu mã đơn, hệ thống sẽ cần bước trích xuất thực thể / NLU phức tạp hơn. |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi 503 phân bố đều và độc lập (i.i.d.) trên mỗi HTTP call ở localhost không mô phỏng được lỗi dây chuyền (cascading failure), nghẽn mạng kéo dài hoặc lỗi 1 dịch vụ cụ thể (ví dụ chỉ Payment Gateway sập liên tục), nên hiệu quả che lỗi của `RetryPolicy` trong môi trường thật có thể thấp hơn số đo tại `fault=0.05`. |
| Chấm bằng scorer so với đáp án có sẵn | Scorer đánh giá theo tập quy tắc và nhãn cố định của bộ 100 case, không đo lường được mức độ hài lòng của khách hàng thật hay chi phí vận hành khi chuyển các case `insufficient_evidence` sang nhân viên CSKH xử lý thủ công. |

## 5. Ghi nhận hỗ trợ

- **AI đã dùng:** Sử dụng trợ lý AI (Antigravity) hỗ trợ thiết kế cấu trúc multi-agent trong `src/student_agent/workflow.py`, soạn tài liệu `ARCHITECTURE.md`, kiểm tra lint/test và tổng hợp số liệu báo cáo từ `results/runs.csv` và `outputs/`.
- **Tài liệu đã đọc:** `README.md`, `RULES.md`, `RUBRIC.md`, `CHECKPOINTS.md`, `SUBMISSION.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `contracts/schemas/l3a-output-v2.schema.json`.
- **Trao đổi:** Làm việc cá nhân theo đúng quy định của bài lab.

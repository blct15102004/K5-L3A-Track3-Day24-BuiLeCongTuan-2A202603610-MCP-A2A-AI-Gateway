# Architecture Record · Day 24 · Track 3

Tài liệu mô tả kiến trúc hệ thống multi-agent điều tra khiếu nại thương mại điện tử qua MCP Evidence Gateway trong `src/student_agent/workflow.py`.

## 1. System overview

```text
inputs/<case_id>.json
   │
   ▼
Coordinator (solve_case)
   ├── task_assigned ──▶ Order/Item Agent ──(get_order, get_order_items)──▶ ResilientGateway
   │                         └── handoff (ORDER_NOT_FOUND / ORDER_FOUND)
   ├── task_assigned ──▶ Refund Agent ──────(get_refunds)─────────────────▶ ResilientGateway
   │                         └── handoff (REFUNDS_FOUND / NO_REFUNDS)
   ├── task_assigned ──▶ Payment Agent ─────(get_payments)────────────────▶ ResilientGateway
   │                         └── handoff (PAYMENTS_CHECKED)
   ├── task_assigned ──▶ Shipment Agent ────(get_shipment)────────────────▶ ResilientGateway
   │                         └── handoff (SHIPMENT_FOUND / NO_SHIPMENT)
   ├── task_assigned ──▶ Policy Agent ──────(get_policy)──────────────────▶ ResilientGateway
   │                         └── policy_decided + handoff
   │
   ▼
Verifier (_verify_output)
   ├── Kiểm tra invariant (không gọi MCP tool)
   └── verification_completed (PASS / DOWNGRADED_*) ──▶ outputs/<case_id>.json + traces/
```

Toàn bộ dữ liệu nghiệp vụ đi qua `ResilientGateway` (idempotency theo `(case_id, tool, args)`, retry tối đa 3 lần với exponential backoff + jitter). Code sinh viên không đọc trực tiếp `mock-data/world.json` hay `mock-data/audit.jsonl`.

## 2. Agent ownership

| Actor | Input | Trách nhiệm & Quyền gọi tool | Output / Handoff |
| --- | --- | --- | --- |
| Coordinator | `case` JSON (`case_id`, `referenced_order_ids`, `customer_message`) | Điều phối thứ tự agent, phát hiện xung đột nguồn dữ liệu, tổng hợp kết luận nháp. **Không gọi MCP tool**. | `task_assigned` tới từng specialist; chuyển bản nháp cho Verifier. |
| Order/Item (`order-agent`) | `case_id`, `order_id` | Chỉ gọi `get_order` và `get_order_items` để xác nhận đơn tồn tại, trạng thái đơn, danh sách item, `seller_id`, `price`, `freight_value`, `shipping_limit_date`. | `tool_result_consumed`; `handoff` với `ORDER_NOT_FOUND` hoặc `ORDER_FOUND`. |
| Refund (`refund-agent`) | `case_id`, `order_id` | Chỉ gọi `get_refunds` để kiểm tra trạng thái hoàn tiền (`pending`, `failed`). | `tool_result_consumed`; `handoff` với `REFUNDS_FOUND` hoặc `NO_REFUNDS`. |
| Payment (`payment-agent`) | `case_id`, `order_id` | Chỉ gọi `get_payments` để kiểm tra các lần `capture`, `authorization_id`, tổng tiền đã thu. | `tool_result_consumed`; `handoff` với `PAYMENTS_CHECKED`. |
| Shipment (`shipment-agent`) | `case_id`, `order_id` | Chỉ gọi `get_shipment` để lấy `shipment_id`, `carrier_id`, `handed_to_carrier_at`, `delivered_at`, `estimated_delivery_date`. | `tool_result_consumed`; `handoff` với `SHIPMENT_FOUND` hoặc `NO_SHIPMENT`. |
| Policy (`policy-agent`) | `case_id`, `topic` | Chỉ gọi `get_policy(topic)` (`refund`, `refund_sla`, `payments`, `late_delivery`, `data_sources`) để lấy luật áp dụng. | `tool_result_consumed`, `policy_decided`, `handoff` (`POLICY_<TOPIC>_APPLIED`). |
| Verifier (`verifier`) | Output nháp, tập `consumed_refs`, tập entity hợp lệ của case | Kiểm tra chéo tính nhất quán và provenance trước khi chốt. **Không gọi MCP tool**. | `verification_completed` (`PASS` hoặc `DOWNGRADED_*`), hạ cấp nếu vi phạm invariant. |

## 3. Giao tiếp giữa các agent

- **Message envelope & correlation:** Mọi lời gọi đều gắn chặt `case_id` từ `case["case_id"]`. Coordinator sử dụng `_TraceHelper` để ghi nhận các sự kiện quan sát được (`task_assigned`, `tool_result_consumed`, `handoff`, `policy_decided`, `verification_completed`) mà không ghi prompt hay suy luận nội bộ.
- **Điều kiện handoff:**
  - Nếu `order-agent` nhận `found=false` từ `get_order`, agent bàn giao `ORDER_NOT_FOUND` và Coordinator kết thúc sớm theo nhánh `insufficient_evidence` (trích dẫn chính `evidence_ref` của `get_order`).
  - Nếu `ORDER_FOUND`, Coordinator lần lượt giao việc cho `refund-agent`, `payment-agent`, `shipment-agent`, rồi gọi `policy-agent` theo tình huống phát hiện được (hoặc `data_sources` nếu có xung đột).
- **Timeout và tránh vòng lặp:** Luồng điều phối là đồ thị có hướng không chu trình (DAG), mỗi specialist chạy đúng 1 lượt theo thứ tự xác định nên không thể lặp vô hạn. Mỗi lời gọi MCP chịu `call_timeout=60.0s` và tối đa `max_attempts=3` từ `RetryPolicy`.

## 4. Evidence lifecycle

1. **Xác thực MCP response:** `EvidenceGateway.call` kiểm tra mọi phản hồi theo `day24-mcp-evidence-v1` thông qua `Contracts.validate_evidence` trước khi trả về cho agent.
2. **Lưu & cô lập `evidence_ref`:** Mỗi `evidence_ref` trả về được ghi nhận ngay vào `th.consumed_refs` (tạo mới cho từng `solve_case`, gắn với `case_id` hiện tại; `idempotency_key` băm cả `case_id`, nên evidence không bao giờ bị dùng chéo giữa các case).
3. **Emit `tool_result_consumed`:** Ngay khi specialist nhận kết quả từ `gateway.call`, `_TraceHelper.consumed()` ghi sự kiện `tool_result_consumed` kèm `tool_name` và `[evidence_ref]`.
4. **Map vào output:** Mọi `evidence_ref` trong `output["evidence_refs"]` đều được khử trùng lặp và đối chiếu lại bởi Verifier để bảo đảm 100% ref trích dẫn đều đã xuất hiện trong `tool_result_consumed` của chính case đó.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event/code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 | Có: tối đa 3 lần, exponential backoff + jitter, `call_timeout` 60s (`resilience.py`) | Hết lần retry thì `GatewayError(transient)`, CLI ghi case ra `insufficient_evidence` (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Not found | Không: cache âm theo idempotency key; riêng `found=false` trong payload là evidence hợp lệ | Nhánh `ORDER_NOT_FOUND` trả `insufficient_evidence` với `confidence=0.25`, giữ `evidence_ref` | `handoff` (`ORDER_NOT_FOUND`), `verification_completed` (`PASS`) |
| Response sai evidence contract | Không | Raise `GatewayError(invalid_response)`, fallback không dùng dữ liệu hỏng | `verification_completed`, `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Hệ thống dùng rule-based classification thuần túy nên không phụ thuộc LLM | Không dùng LLM; quyết định hoàn toàn từ MCP evidence |
| Source conflict | Không | Khi `order.order_delivered_customer_date` khác `shipment.delivered_at`, gọi `get_policy(topic="data_sources")`, chọn `shipment` làm nguồn chuẩn và ghi vào `data_conflicts` | `policy_decided` (`DATA_SOURCE_CARRIER_AUTHORITATIVE`) |
| Invalid specialist result | Không | Verifier phát hiện sai invariant, hạ cấp về `insufficient_evidence` / `needs_investigation`, `confidence=0.2`, `recommended_refund_brl=0.0` | `verification_completed` (`DOWNGRADED_<REASON>`) |

## 6. Verification invariants

Trước khi trả kết quả cuối, `_verify_output` kiểm tra 6 bất biến bắt buộc:

1. **Money totals:** Tổng `amount_brl` trong `refund_lines` (làm tròn 2 chữ số thập phân) phải bằng `recommended_refund_brl`.
2. **Status / action consistency:** `case_status == "no_action"` thì `recommended_refund_brl == 0.0`; `case_status == "action_required"` thì `resolution_actions` không được rỗng.
3. **Insufficient evidence consistency:** Nếu `primary_issue == "insufficient_evidence"` thì `confidence <= 0.4` và `recommended_refund_brl == 0.0`.
4. **Evidence ownership & provenance:** `evidence_refs` không rỗng và mọi `evidence_ref` phải nằm trong `th.consumed_refs` (đã nhận từ gateway và emit `tool_result_consumed` trong chính case hiện tại).
5. **Entity scope:** Mọi ID trong `affected_entities.order_ids` và `affected_entities.payment_references` phải khớp với các entity quan sát được từ evidence của case.
6. **Confidence bounds:** `0.0 <= confidence <= 1.0`.

Nếu bất kỳ invariant nào không đạt, Verifier hạ cấp output về `insufficient_evidence` / `needs_investigation` với `confidence = 0.2`, `recommended_refund_brl = 0.0`, `refund_lines = []`, và `resolution_actions = ["ESCALATE_TO_MANUAL_REVIEW"]`.

## 7. Reproducibility

- **Chế độ suy luận:** Rule-based deterministic hoàn toàn (`LLM_PROVIDER=` rỗng trong `.env`), không dùng LLM nên không phụ thuộc seed ngẫu nhiên hay biến động model bên ngoài.
- **Phiên bản & môi trường:** Python `3.11.6`, gói cài đặt từ `pyproject.toml` (`httpx2>=2,<3`, `jsonschema[format]>=4.25,<5`, `mcp>=2,<3`, `python-dotenv>=1.1,<2`), `RetryPolicy(max_attempts=3, base_delay=0.5, max_delay=8.0, jitter=0.25, call_timeout=60.0)`.
- **Lệnh tái lập kết quả:**
  1. Terminal 1: `day24 mock-server` (hoặc thêm `--fault-rate 0.05` / `--fault-rate 0.2` cho thí nghiệm độ bền).
  2. Terminal 2: `day24 run --note "<nhãn>"` -> `day24 validate` -> `day24 simulate` -> `day24 package` -> `day24 verify --mssv 2A202603610`.
- **Giới hạn tài nguyên & bảo mật:** Chạy trên CPU local, bộ dữ liệu 100 case (`l3a / olist-v2`), concurrency mặc định của `day24 run`. Không lưu `.env`, `MCP_API_KEY` hay API key vào repo.

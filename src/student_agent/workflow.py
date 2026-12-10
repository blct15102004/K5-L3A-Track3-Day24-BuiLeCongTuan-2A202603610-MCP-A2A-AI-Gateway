from __future__ import annotations

from datetime import datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .trace import TraceWriter


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00").replace(" ", "T")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _calendar_day(value: str | None) -> str | None:
    if not value or len(value) < 10:
        return None
    return value[:10]


def _dedup(items: list[str]) -> list[str]:
    return list(dict.fromkeys(x for x in items if x))


class _TraceHelper:
    """Emit observable multi-agent trace events and track consumed evidence refs."""

    def __init__(self, case_id: str, trace: TraceWriter) -> None:
        self.case_id = case_id
        self.trace = trace
        self.consumed_refs: set[str] = set()

    def assign(self, target: str, decision_code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="task_assigned",
            actor="coordinator",
            target=target,
            decision_code=decision_code,
        )

    def consumed(self, actor: str, tool_name: str, evidence: dict[str, Any]) -> str:
        ref = evidence["evidence_ref"]
        self.consumed_refs.add(ref)
        self.trace.emit(
            case_id=self.case_id,
            event_type="tool_result_consumed",
            actor=actor,
            tool_name=tool_name,
            evidence_refs=[ref],
        )
        return ref

    def handoff(self, actor: str, decision_code: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="handoff",
            actor=actor,
            target="coordinator",
            decision_code=decision_code,
        )

    def policy_decided(self, decision_code: str, ref: str) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="policy_decided",
            actor="policy-agent",
            decision_code=decision_code,
            evidence_refs=[ref],
        )

    def verified(self, decision_code: str, refs: list[str]) -> None:
        self.trace.emit(
            case_id=self.case_id,
            event_type="verification_completed",
            actor="verifier",
            decision_code=decision_code,
            evidence_refs=refs[:30] if refs else None,
        )


async def _run_order_agent(
    case_id: str, order_id: str, gateway: ResilientGateway, th: _TraceHelper
) -> tuple[dict[str, Any], dict[str, Any] | None, list[str]]:
    th.assign("order-agent", "LOOKUP_ORDER")
    order_ev = await gateway.call("get_order", case_id=case_id, order_id=order_id)
    order_ref = th.consumed("order-agent", "get_order", order_ev)
    order_data = order_ev["data"]
    if not order_data.get("found", True):
        th.handoff("order-agent", "ORDER_NOT_FOUND")
        return order_data, None, [order_ref]

    items_ev = await gateway.call("get_order_items", case_id=case_id, order_id=order_id)
    items_ref = th.consumed("order-agent", "get_order_items", items_ev)
    th.handoff("order-agent", "ORDER_FOUND")
    return order_data, items_ev["data"], [order_ref, items_ref]


async def _run_refund_agent(
    case_id: str, order_id: str, gateway: ResilientGateway, th: _TraceHelper
) -> tuple[list[dict[str, Any]], str]:
    th.assign("refund-agent", "CHECK_REFUNDS")
    ev = await gateway.call("get_refunds", case_id=case_id, order_id=order_id)
    ref = th.consumed("refund-agent", "get_refunds", ev)
    refunds = ev["data"].get("refunds", []) if ev["data"].get("found", True) else []
    code = "REFUNDS_FOUND" if refunds else "NO_REFUNDS"
    th.handoff("refund-agent", code)
    return refunds, ref


async def _run_payment_agent(
    case_id: str, order_id: str, gateway: ResilientGateway, th: _TraceHelper
) -> tuple[list[dict[str, Any]], str]:
    th.assign("payment-agent", "CHECK_PAYMENTS")
    ev = await gateway.call("get_payments", case_id=case_id, order_id=order_id)
    ref = th.consumed("payment-agent", "get_payments", ev)
    payments = ev["data"].get("payments", []) if ev["data"].get("found", True) else []
    th.handoff("payment-agent", "PAYMENTS_CHECKED")
    return payments, ref


async def _run_shipment_agent(
    case_id: str, order_id: str, gateway: ResilientGateway, th: _TraceHelper
) -> tuple[dict[str, Any], str]:
    th.assign("shipment-agent", "CHECK_SHIPMENT")
    ev = await gateway.call("get_shipment", case_id=case_id, order_id=order_id)
    ref = th.consumed("shipment-agent", "get_shipment", ev)
    data = ev["data"]
    has_ship = data.get("found", True) and data.get("shipment_id")
    code = "SHIPMENT_FOUND" if has_ship else "NO_SHIPMENT"
    th.handoff("shipment-agent", code)
    return data, ref


async def _run_policy_agent(
    case_id: str, topic: str, decision_code: str, gateway: ResilientGateway, th: _TraceHelper
) -> tuple[dict[str, Any], str]:
    th.assign("policy-agent", f"POLICY_{topic.upper()}")
    ev = await gateway.call("get_policy", case_id=case_id, topic=topic)
    ref = th.consumed("policy-agent", "get_policy", ev)
    th.policy_decided(decision_code, ref)
    th.handoff("policy-agent", f"POLICY_{topic.upper()}_APPLIED")
    return ev["data"], ref


def _find_duplicate_captures(captured: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, float]] = set()
    duplicates: list[dict[str, Any]] = []
    for p in captured:
        auth = p.get("authorization_id")
        val = round(float(p.get("payment_value", 0.0)), 2)
        if not auth:
            continue
        key = (str(auth), val)
        if key in seen:
            duplicates.append(p)
        else:
            seen.add(key)
    return duplicates


def _verify_output(
    output: dict[str, Any],
    *,
    consumed_refs: set[str],
    valid_order_ids: set[str],
    valid_payment_refs: set[str],
) -> tuple[bool, str]:
    assessment = output["assessment"]
    confidence = assessment["confidence"]
    if not (0.0 <= confidence <= 1.0):
        return False, "INVALID_CONFIDENCE_BOUNDS"

    fin = output["financial_resolution"]
    lines_sum = round(sum(float(line["amount_brl"]) for line in fin["refund_lines"]), 2)
    rec_refund = round(float(fin["recommended_refund_brl"]), 2)
    if lines_sum != rec_refund:
        return False, "REFUND_TOTAL_MISMATCH"

    status = assessment["case_status"]
    if status == "no_action" and rec_refund != 0.0:
        return False, "NO_ACTION_WITH_REFUND"
    if status == "action_required" and not output["resolution_actions"]:
        return False, "ACTION_REQUIRED_WITHOUT_ACTIONS"

    if assessment["primary_issue"] == "insufficient_evidence" and (
        confidence > 0.4 or rec_refund != 0.0
    ):
        return False, "INSUFFICIENT_EVIDENCE_INCONSISTENT"

    cited_refs = output["evidence_refs"]
    if not cited_refs or any(ref not in consumed_refs for ref in cited_refs):
        return False, "UNCONSUMED_EVIDENCE_REF"

    entities = output["affected_entities"]
    if any(oid not in valid_order_ids for oid in entities["order_ids"]):
        return False, "UNKNOWN_ORDER_ENTITY"
    if any(pref not in valid_payment_refs for pref in entities["payment_references"]):
        return False, "UNKNOWN_PAYMENT_ENTITY"

    return True, "PASS"


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Multi-agent coordinator + specialist workflow for Day 24 L3A."""
    cid = case["case_id"]
    th = _TraceHelper(cid, trace)
    order_id = case["referenced_order_ids"][0] if case.get("referenced_order_ids") else None

    if not order_id:
        out = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "case_id": cid,
            "assessment": {
                "primary_issue": "insufficient_evidence",
                "case_status": "needs_investigation",
                "confidence": 0.2,
            },
            "affected_entities": {
                "order_ids": [], "item_ids": [], "seller_ids": [],
                "payment_references": [], "shipment_ids": [],
            },
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": "MISSING_ORDER_ID", "rank": 1}],
                "responsible_parties": [{"party_type": "unknown", "party_id": None}],
            },
            "evidence_refs": [],
            "data_conflicts": [],
            "financial_resolution": {
                "currency": "BRL", "recommended_refund_brl": 0.0, "refund_lines": [],
            },
            "resolution_actions": ["ESCALATE_TO_MANUAL_REVIEW"],
        }
        th.verified("DOWNGRADED_MISSING_ORDER_ID", [])
        return out

    # 1. Order/Item agent
    order_data, items_data, order_refs = await _run_order_agent(cid, order_id, gateway, th)
    if not order_data.get("found", True) or items_data is None:
        out = {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "case_id": cid,
            "assessment": {
                "primary_issue": "insufficient_evidence",
                "case_status": "needs_investigation",
                "confidence": 0.25,
            },
            "affected_entities": {
                "order_ids": [], "item_ids": [], "seller_ids": [],
                "payment_references": [], "shipment_ids": [],
            },
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": "ORDER_NOT_FOUND", "rank": 1}],
                "responsible_parties": [{"party_type": "unknown", "party_id": None}],
            },
            "evidence_refs": _dedup(order_refs),
            "data_conflicts": [],
            "financial_resolution": {
                "currency": "BRL", "recommended_refund_brl": 0.0, "refund_lines": [],
            },
            "resolution_actions": ["ESCALATE_TO_MANUAL_REVIEW"],
        }
        th.verified("PASS", out["evidence_refs"])
        return out

    items = items_data.get("items", []) if items_data.get("found", True) else []
    item_ids = _dedup([str(it["item_id"]) for it in items if it.get("item_id")])
    seller_ids = _dedup([str(it["seller_id"]) for it in items if it.get("seller_id")])
    customer_id = order_data.get("customer_id")
    order_status = str(order_data.get("order_status", "")).lower()

    # 2. Refund, Payment, and Shipment specialist agents
    refunds, refund_ref = await _run_refund_agent(cid, order_id, gateway, th)
    payments, payment_ref = await _run_payment_agent(cid, order_id, gateway, th)
    shipment_data, shipment_ref = await _run_shipment_agent(cid, order_id, gateway, th)

    captured = [p for p in payments if p.get("status", "captured") == "captured"]
    total_captured = round(sum(float(p.get("payment_value", 0.0)) for p in captured), 2)
    payment_refs_ids = _dedup(
        [str(p["payment_reference"]) for p in payments if p.get("payment_reference")]
    )
    shipment_id = shipment_data.get("shipment_id") if shipment_data.get("found", True) else None
    shipment_ids = [str(shipment_id)] if shipment_id else []

    cited_refs = list(order_refs) + [refund_ref, payment_ref, shipment_ref]
    data_conflicts: list[dict[str, Any]] = []

    # Check data conflict on delivery date between order and shipment
    order_deliv = order_data.get("order_delivered_customer_date")
    ship_deliv = shipment_data.get("delivered_at") if shipment_id else None
    if order_deliv and ship_deliv and order_deliv != ship_deliv:
        _, ds_ref = await _run_policy_agent(
            cid, "data_sources", "DATA_SOURCE_CARRIER_AUTHORITATIVE", gateway, th
        )
        cited_refs.append(ds_ref)
        data_conflicts.append({
            "field": "delivered_at",
            "sources": ["shipment", "order"],
            "selected_source": "shipment",
            "resolution_code": "AUTHORITATIVE_CARRIER_TRACKING",
        })

    # 3. Coordinator + Policy agent decision
    failed_refunds = [r for r in refunds if r.get("status") == "failed"]
    pending_refunds = [r for r in refunds if r.get("status") == "pending"]
    dup_captures = _find_duplicate_captures(captured)
    total_items = round(
        sum(float(it.get("price", 0.0)) + float(it.get("freight_value", 0.0)) for it in items), 2
    )

    primary_issue: str
    case_status: str
    confidence: float
    cause_code: str
    responsible_parties: list[dict[str, Any]]
    refund_lines: list[dict[str, Any]] = []
    resolution_actions: list[str]

    if failed_refunds:
        _, pol_ref = await _run_policy_agent(
            cid, "refund_sla", "APPLY_REFUND_SLA_FAILED", gateway, th
        )
        cited_refs.append(pol_ref)
        primary_issue = "refund_failed"
        case_status = "action_required"
        confidence = 0.95
        cause_code = "PAYMENT_PROVIDER_REFUND_FAILED"
        responsible_parties = [{"party_type": "payment_provider", "party_id": None}]
        refund_lines = [
            {
                "reason_code": "REFUND_FAILED_REISSUE",
                "amount_brl": round(float(r.get("amount", 0.0)), 2),
                "entity_id": str(r.get("refund_id") or order_id),
            }
            for r in failed_refunds
        ]
        resolution_actions = ["REISSUE_REFUND", "NOTIFY_CUSTOMER"]

    elif pending_refunds:
        _, pol_ref = await _run_policy_agent(
            cid, "refund_sla", "APPLY_REFUND_SLA_PENDING", gateway, th
        )
        cited_refs.append(pol_ref)
        primary_issue = "refund_pending"
        case_status = "no_action"
        confidence = 0.95
        cause_code = "REFUND_PROCESSING_WITHIN_SLA"
        responsible_parties = [{"party_type": "platform", "party_id": None}]
        resolution_actions = ["INFORM_CUSTOMER_REFUND_PENDING"]

    elif order_status == "canceled" and total_captured > 0:
        _, pol_ref = await _run_policy_agent(
            cid, "refund", "APPLY_CANCELED_ORDER_REFUND", gateway, th
        )
        cited_refs.append(pol_ref)
        primary_issue = "canceled_order_paid"
        case_status = "action_required"
        confidence = 0.95
        cause_code = "CANCELED_ORDER_CAPTURED"
        responsible_parties = [{"party_type": "platform", "party_id": None}]
        refund_lines = [
            {
                "reason_code": "CANCELED_ORDER_PAID",
                "amount_brl": total_captured,
                "entity_id": order_id,
            }
        ]
        resolution_actions = ["ISSUE_FULL_REFUND"]

    elif order_status == "unavailable" and total_captured > 0:
        _, pol_ref = await _run_policy_agent(
            cid, "refund", "APPLY_UNAVAILABLE_ORDER_REFUND", gateway, th
        )
        cited_refs.append(pol_ref)
        primary_issue = "unavailable_order_paid"
        case_status = "action_required"
        confidence = 0.95
        cause_code = "UNAVAILABLE_ORDER_CAPTURED"
        responsible_parties = [
            {
                "party_type": "seller" if seller_ids else "platform",
                "party_id": seller_ids[0] if seller_ids else None,
            }
        ]
        refund_lines = [
            {
                "reason_code": "UNAVAILABLE_ORDER_PAID",
                "amount_brl": total_captured,
                "entity_id": order_id,
            }
        ]
        resolution_actions = ["ISSUE_FULL_REFUND"]

    elif dup_captures:
        _, pol_ref = await _run_policy_agent(
            cid, "payments", "APPLY_DUPLICATE_CAPTURE_POLICY", gateway, th
        )
        cited_refs.append(pol_ref)
        primary_issue = "duplicate_charge"
        case_status = "action_required"
        confidence = 0.95
        cause_code = "DUPLICATE_PAYMENT_CAPTURE"
        responsible_parties = [{"party_type": "payment_provider", "party_id": None}]
        refund_lines = [
            {
                "reason_code": "DUPLICATE_CAPTURE",
                "amount_brl": round(float(p.get("payment_value", 0.0)), 2),
                "entity_id": str(p.get("payment_reference") or order_id),
            }
            for p in dup_captures
        ]
        resolution_actions = ["REFUND_DUPLICATE_CAPTURE"]

    elif items and total_captured > round(total_items + 0.01, 2):
        _, pol_ref = await _run_policy_agent(
            cid, "payments", "APPLY_OVERCHARGE_POLICY", gateway, th
        )
        cited_refs.append(pol_ref)
        overcharge = round(total_captured - total_items, 2)
        primary_issue = "payment_mismatch"
        case_status = "action_required"
        confidence = 0.95
        cause_code = "PAYMENT_EXCEEDS_ORDER_TOTAL"
        responsible_parties = [{"party_type": "payment_provider", "party_id": None}]
        refund_lines = [
            {"reason_code": "PAYMENT_OVERCHARGE", "amount_brl": overcharge, "entity_id": order_id}
        ]
        resolution_actions = ["REFUND_OVERCHARGE"]

    elif len(captured) > 1 and items and abs(total_captured - total_items) <= 0.02:
        _, pol_ref = await _run_policy_agent(
            cid, "payments", "APPLY_SPLIT_PAYMENT_POLICY", gateway, th
        )
        cited_refs.append(pol_ref)
        primary_issue = "valid_split_payment"
        case_status = "no_action"
        confidence = 0.95
        cause_code = "VALID_SPLIT_PAYMENT"
        responsible_parties = [{"party_type": "customer", "party_id": customer_id}]
        resolution_actions = ["EXPLAIN_SPLIT_PAYMENT"]

    else:
        # Check delivery status (shipment is authoritative over order record)
        auth_deliv_str = ship_deliv or order_deliv
        est_str = (
            shipment_data.get("estimated_delivery_date") if shipment_id else None
        ) or order_data.get("order_estimated_delivery_date")
        deliv_day = _calendar_day(auth_deliv_str)
        est_day = _calendar_day(est_str)

        _, pol_ref = await _run_policy_agent(
            cid, "late_delivery", "APPLY_LATE_DELIVERY_POLICY", gateway, th
        )
        cited_refs.append(pol_ref)

        if deliv_day and est_day and deliv_day > est_day:
            handed_dt = _parse_dt(
                (shipment_data.get("handed_to_carrier_at") if shipment_id else None)
                or order_data.get("order_delivered_carrier_date")
            )
            limit_dts = [_parse_dt(it.get("shipping_limit_date")) for it in items]
            limit_dts = [dt for dt in limit_dts if dt is not None]
            if not limit_dts and shipment_id:
                ship_limit = _parse_dt(shipment_data.get("shipping_limit_date"))
                if ship_limit is not None:
                    limit_dts = [ship_limit]
            max_limit_dt = max(limit_dts) if limit_dts else None

            if handed_dt and max_limit_dt and handed_dt > max_limit_dt:
                primary_issue = "late_delivery_seller"
                cause_code = "SELLER_LATE_HANDOFF"
                responsible_parties = [
                    {"party_type": "seller", "party_id": seller_ids[0] if seller_ids else None}
                ]
            else:
                primary_issue = "late_delivery_logistics"
                cause_code = "CARRIER_DELAY"
                carrier_id = shipment_data.get("carrier_id") if shipment_id else None
                responsible_parties = [{"party_type": "logistics_provider", "party_id": carrier_id}]

            total_freight = round(sum(float(it.get("freight_value", 0.0)) for it in items), 2)
            case_status = "action_required" if total_freight > 0 else "no_action"
            confidence = 0.92
            if total_freight > 0:
                refund_lines = [
                    {
                        "reason_code": "LATE_DELIVERY_FREIGHT_REFUND",
                        "amount_brl": total_freight,
                        "entity_id": order_id,
                    }
                ]
                resolution_actions = ["REFUND_FREIGHT"]
            else:
                resolution_actions = ["APOLOGIZE_LATE_DELIVERY"]
        else:
            primary_issue = "unsupported_claim"
            case_status = "no_action"
            confidence = 0.9
            cause_code = "CLAIM_CONTRADICTS_EVIDENCE"
            responsible_parties = [{"party_type": "customer", "party_id": customer_id}]
            resolution_actions = ["REJECT_CLAIM_WITH_EVIDENCE"]

    recommended_refund = round(sum(float(line["amount_brl"]) for line in refund_lines), 2)
    output: dict[str, Any] = {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": cid,
        "assessment": {
            "primary_issue": primary_issue,
            "case_status": case_status,
            "confidence": confidence,
        },
        "affected_entities": {
            "order_ids": [order_id],
            "item_ids": item_ids[:20],
            "seller_ids": seller_ids[:20],
            "payment_references": payment_refs_ids[:20],
            "shipment_ids": shipment_ids[:20],
        },
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": cause_code, "rank": 1}],
            "responsible_parties": responsible_parties,
        },
        "evidence_refs": _dedup(cited_refs)[:30],
        "data_conflicts": data_conflicts[:5],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": recommended_refund,
            "refund_lines": refund_lines[:10],
        },
        "resolution_actions": resolution_actions[:8],
    }

    # 4. Verifier
    ok, reason = _verify_output(
        output,
        consumed_refs=th.consumed_refs,
        valid_order_ids={order_id},
        valid_payment_refs=set(payment_refs_ids),
    )
    if not ok:
        output["assessment"] = {
            "primary_issue": "insufficient_evidence",
            "case_status": "needs_investigation",
            "confidence": 0.2,
        }
        output["financial_resolution"] = {
            "currency": "BRL", "recommended_refund_brl": 0.0, "refund_lines": [],
        }
        output["resolution_actions"] = ["ESCALATE_TO_MANUAL_REVIEW"]
        th.verified(f"DOWNGRADED_{reason}", output["evidence_refs"])
    else:
        th.verified("PASS", output["evidence_refs"])

    return output

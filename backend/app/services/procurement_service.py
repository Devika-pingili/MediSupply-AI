from datetime import date, timedelta
from typing import List, Optional
from sqlalchemy.orm import Session, joinedload

from app.models.medicine import FacilityInventoryConfig, Medicine, Supplier
from app.models.procurement import ProcurementOrder, ProcurementStatus
from app.services.audit_service import record_audit_log
from app.services.inventory_service import create_batch
from app.services.prediction_service import compute_stockout_predictions
from app.schemas.inventory import BatchCreate


def generate_procurement_plan(
    db: Session,
    facility_id: Optional[int] = None,
) -> List[dict]:
    predictions = compute_stockout_predictions(db, facility_id=facility_id)
    configs = {
        (c.facility_id, c.medicine_id): c
        for c in db.query(FacilityInventoryConfig).all()
    }
    suppliers = {s.id: s for s in db.query(Supplier).all()}
    medicines = {m.id: m for m in db.query(Medicine).all()}

    pending_orders = (
        db.query(ProcurementOrder)
        .filter(
            ProcurementOrder.status.in_(
                [
                    ProcurementStatus.PENDING.value,
                    ProcurementStatus.ORDERED.value,
                    ProcurementStatus.IN_TRANSIT.value,
                ]
            )
        )
        .all()
    )
    pending_qty_map: dict[tuple[int, int], int] = {}
    for po in pending_orders:
        key = (po.facility_id, po.medicine_id)
        pending_qty_map[key] = pending_qty_map.get(key, 0) + po.quantity_ordered

    recommendations = []
    for p in predictions:
        key = (p["facility_id"], p["medicine_id"])
        cfg = configs.get(key)
        med = medicines.get(p["medicine_id"])
        sup = suppliers.get(cfg.supplier_id) if cfg and cfg.supplier_id else None

        rate = p["daily_consumption_rate"]
        lead_days = p["lead_time_days"]
        safety = p["safety_stock"]
        usable = p["usable_stock"]
        inbound_transfers = p["inbound_transfer_qty"]
        pending_po_qty = pending_qty_map.get(key, 0)

        reorder_point = int(round((rate * lead_days) + safety))
        target_coverage_days = lead_days + 21
        target_stock = int(round((rate * target_coverage_days) + safety))

        effective_pipeline_stock = usable + inbound_transfers + pending_po_qty
        shortage_before_replenishment = max(0, int(round((rate * lead_days) - (usable + inbound_transfers))))
        suggested_qty = max(0, target_stock - effective_pipeline_stock)

        needs_order = effective_pipeline_stock <= reorder_point or p["risk_level"] in ("Critical", "High")
        if not needs_order and suggested_qty == 0:
            continue

        if p["risk_level"] == "Critical" and pending_po_qty == 0:
            urgency = "Critical"
        elif p["risk_level"] in ("Critical", "High"):
            urgency = "High"
        else:
            urgency = "Medium"

        unit_cost = med.unit_cost if med else 1.0
        explanation = (
            f"Reorder point is {reorder_point} {p['unit']} (lead time {lead_days}d × {rate}/day + {safety} safety stock). "
            f"Effective pipeline stock is {effective_pipeline_stock} ({usable} on-hand + {inbound_transfers} inbound transfers + {pending_po_qty} pending POs). "
        )
        if shortage_before_replenishment > 0:
            explanation += f"Projected shortage of {shortage_before_replenishment} {p['unit']} during supplier lead time unless expedited via redistribution."

        recommendations.append(
            {
                "facility_id": p["facility_id"],
                "facility_name": p["facility_name"],
                "medicine_id": p["medicine_id"],
                "medicine_name": p["medicine_name"],
                "medicine_sku": p["medicine_sku"],
                "unit": p["unit"],
                "supplier_id": sup.id if sup else None,
                "supplier_name": sup.name if sup else "Default Supplier",
                "lead_time_days": lead_days,
                "usable_stock": usable,
                "safety_stock": safety,
                "reorder_point": reorder_point,
                "pending_order_qty": pending_po_qty,
                "inbound_transfer_qty": inbound_transfers,
                "estimated_shortage_before_replenishment": shortage_before_replenishment,
                "suggested_order_quantity": suggested_qty,
                "estimated_cost": round(suggested_qty * unit_cost, 2),
                "urgency": urgency,
                "explanation": explanation,
            }
        )

    urg_order = {"Critical": 0, "High": 1, "Medium": 2}
    recommendations.sort(key=lambda x: (urg_order.get(x["urgency"], 9), -x["estimated_shortage_before_replenishment"]))
    return recommendations


def list_procurement_orders(db: Session, facility_id: Optional[int] = None) -> List[dict]:
    query = db.query(ProcurementOrder).options(
        joinedload(ProcurementOrder.facility),
        joinedload(ProcurementOrder.medicine),
        joinedload(ProcurementOrder.supplier),
    )
    if facility_id:
        query = query.filter(ProcurementOrder.facility_id == facility_id)
    orders = query.order_by(ProcurementOrder.created_at.desc()).all()
    return [
        {
            "id": o.id,
            "order_code": o.order_code,
            "facility_id": o.facility_id,
            "facility_name": o.facility.name if o.facility else "",
            "medicine_id": o.medicine_id,
            "medicine_name": o.medicine.name if o.medicine else "",
            "supplier_id": o.supplier_id,
            "supplier_name": o.supplier.name if o.supplier else "Unassigned",
            "quantity_ordered": o.quantity_ordered,
            "unit_cost": o.unit_cost,
            "total_cost": round(o.quantity_ordered * o.unit_cost, 2),
            "status": o.status,
            "urgency": o.urgency,
            "expected_delivery_date": o.expected_delivery_date.isoformat() if o.expected_delivery_date else None,
            "notes": o.notes,
            "received_batch_id": o.received_batch_id,
            "created_at": o.created_at,
        }
        for o in orders
    ]


def create_procurement_order(db: Session, payload, user) -> ProcurementOrder:
    med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
    if not med:
        raise ValueError("Medicine not found.")
    cfg = (
        db.query(FacilityInventoryConfig)
        .filter(
            FacilityInventoryConfig.facility_id == payload.facility_id,
            FacilityInventoryConfig.medicine_id == payload.medicine_id,
        )
        .first()
    )
    sup_id = payload.supplier_id or (cfg.supplier_id if cfg else None)
    sup = db.query(Supplier).filter(Supplier.id == sup_id).first() if sup_id else None
    lead_days = sup.default_lead_time_days if sup else (cfg.reorder_lead_time_days if cfg else 5)

    seq = (db.query(ProcurementOrder).count() or 0) + 1
    code = f"PO-{date.today().year}-{seq:04d}"
    while db.query(ProcurementOrder).filter(ProcurementOrder.order_code == code).first():
        seq += 1
        code = f"PO-{date.today().year}-{seq:04d}"

    po = ProcurementOrder(
        order_code=code,
        facility_id=payload.facility_id,
        medicine_id=payload.medicine_id,
        supplier_id=sup.id if sup else None,
        quantity_ordered=payload.quantity_ordered,
        unit_cost=med.unit_cost,
        status=ProcurementStatus.ORDERED.value,
        urgency=payload.urgency,
        expected_delivery_date=date.today() + timedelta(days=lead_days),
        notes=payload.notes,
        created_by_user_id=user.id if user else None,
    )
    db.add(po)
    db.flush()
    record_audit_log(
        db,
        action="PROCUREMENT_ORDER_CREATED",
        entity_type="ProcurementOrder",
        entity_id=po.id,
        facility_id=po.facility_id,
        user=user,
        description=f"Created procurement order {po.order_code} for {po.quantity_ordered} units of {med.name}.",
    )
    db.commit()
    db.refresh(po)
    return po


def update_procurement_order_status(db: Session, order_id: int, payload, user) -> ProcurementOrder:
    po = db.query(ProcurementOrder).filter(ProcurementOrder.id == order_id).first()
    if not po:
        raise ValueError("Procurement order not found.")
    if po.status in (ProcurementStatus.RECEIVED.value, ProcurementStatus.CANCELLED.value):
        raise ValueError(f"Order {po.order_code} is already {po.status} and cannot be modified.")

    valid_statuses = [s.value for s in ProcurementStatus]
    if payload.status not in valid_statuses:
        raise ValueError(f"Invalid status '{payload.status}'.")

    if payload.status == ProcurementStatus.RECEIVED.value:
        bnum = payload.batch_number or f"BTH-PO-{po.id}-{date.today().strftime('%m%d')}"
        exp = payload.expiry_date or (date.today() + timedelta(days=365))
        batch_payload = BatchCreate(
            batch_number=bnum,
            medicine_id=po.medicine_id,
            facility_id=po.facility_id,
            supplier_id=po.supplier_id,
            quantity=po.quantity_ordered,
            manufacture_date=date.today() - timedelta(days=30),
            expiry_date=exp,
            received_date=date.today(),
            unit_cost=po.unit_cost,
        )
        batch = create_batch(db, batch_payload, user)
        po.received_batch_id = batch.id

    po.status = payload.status
    if payload.notes:
        po.notes = payload.notes

    record_audit_log(
        db,
        action="PROCUREMENT_STATUS_UPDATED",
        entity_type="ProcurementOrder",
        entity_id=po.id,
        facility_id=po.facility_id,
        user=user,
        description=f"Updated procurement order {po.order_code} status to {po.status}.",
    )
    db.commit()
    db.refresh(po)
    return po

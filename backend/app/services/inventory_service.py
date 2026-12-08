from datetime import date, datetime, timezone
from typing import List, Optional
from sqlalchemy.orm import Session, joinedload

from app.models.batch import BatchStatus, MedicineBatch
from app.models.consumption import InventoryTransaction
from app.models.facility import Facility
from app.models.medicine import FacilityInventoryConfig, Medicine, Supplier
from app.services.audit_service import record_audit_log
from app.services.notification_service import create_notification


def sync_expired_batches(db: Session) -> int:
    """Automatically mark active batches past expiry date as EXPIRED."""
    today = date.today()
    expired = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.status == BatchStatus.ACTIVE.value,
            MedicineBatch.expiry_date < today,
            MedicineBatch.quantity > 0,
        )
        .all()
    )
    count = 0
    for b in expired:
        b.status = BatchStatus.EXPIRED.value
        b.hold_reason = f"Automatically marked EXPIRED on {today.isoformat()} (expiry: {b.expiry_date.isoformat()})."
        count += 1
    if count > 0:
        db.flush()
    return count


def serialize_batch(batch: MedicineBatch, fefo_rank: Optional[int] = None) -> dict:
    today = date.today()
    days_to_expiry = (batch.expiry_date - today).days
    return {
        "id": batch.id,
        "batch_number": batch.batch_number,
        "medicine_id": batch.medicine_id,
        "medicine_name": batch.medicine.name if batch.medicine else None,
        "medicine_sku": batch.medicine.sku if batch.medicine else None,
        "facility_id": batch.facility_id,
        "facility_name": batch.facility.name if batch.facility else None,
        "facility_code": batch.facility.code if batch.facility else None,
        "supplier_id": batch.supplier_id,
        "supplier_name": batch.supplier.name if batch.supplier else None,
        "quantity": batch.quantity,
        "reserved_quantity": batch.reserved_quantity,
        "available_quantity": batch.available_quantity,
        "initial_quantity": batch.initial_quantity,
        "manufacture_date": batch.manufacture_date,
        "expiry_date": batch.expiry_date,
        "received_date": batch.received_date,
        "unit_cost": batch.unit_cost,
        "status": batch.status,
        "hold_reason": batch.hold_reason,
        "qr_code_token": batch.qr_code_token,
        "barcode_value": batch.barcode_value,
        "days_to_expiry": days_to_expiry,
        "fefo_rank": fefo_rank,
        "created_at": batch.created_at,
    }


def list_batches_with_fefo(
    db: Session,
    facility_id: Optional[int] = None,
    medicine_id: Optional[int] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
) -> List[dict]:
    sync_expired_batches(db)
    query = (
        db.query(MedicineBatch)
        .options(
            joinedload(MedicineBatch.medicine),
            joinedload(MedicineBatch.facility),
            joinedload(MedicineBatch.supplier),
        )
    )
    if facility_id:
        query = query.filter(MedicineBatch.facility_id == facility_id)
    if medicine_id:
        query = query.filter(MedicineBatch.medicine_id == medicine_id)
    if status:
        query = query.filter(MedicineBatch.status == status)

    batches = query.order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc()).all()

    if search:
        term = search.strip().lower()
        batches = [
            b
            for b in batches
            if term in b.batch_number.lower()
            or (b.medicine and (term in b.medicine.name.lower() or term in b.medicine.sku.lower()))
            or (b.facility and term in b.facility.name.lower())
        ]

    today = date.today()
    rank_counters: dict[tuple[int, int], int] = {}
    results = []
    for b in batches:
        fefo_rank = None
        if (
            b.status == BatchStatus.ACTIVE.value
            and b.available_quantity > 0
            and b.expiry_date >= today
        ):
            key = (b.facility_id, b.medicine_id)
            rank_counters[key] = rank_counters.get(key, 0) + 1
            fefo_rank = rank_counters[key]
        results.append(serialize_batch(b, fefo_rank=fefo_rank))
    return results


def get_fefo_recommendations(
    db: Session,
    facility_id: Optional[int] = None,
    medicine_id: Optional[int] = None,
) -> List[dict]:
    """Return FEFO ordered eligible batches per facility+medicine, excluding expired/held batches."""
    sync_expired_batches(db)
    today = date.today()
    query = (
        db.query(MedicineBatch)
        .options(
            joinedload(MedicineBatch.medicine),
            joinedload(MedicineBatch.facility),
            joinedload(MedicineBatch.supplier),
        )
        .filter(
            MedicineBatch.status == BatchStatus.ACTIVE.value,
            MedicineBatch.expiry_date >= today,
            MedicineBatch.quantity > MedicineBatch.reserved_quantity,
        )
    )
    if facility_id:
        query = query.filter(MedicineBatch.facility_id == facility_id)
    if medicine_id:
        query = query.filter(MedicineBatch.medicine_id == medicine_id)

    batches = query.order_by(
        MedicineBatch.facility_id.asc(),
        MedicineBatch.medicine_id.asc(),
        MedicineBatch.expiry_date.asc(),
    ).all()

    grouped: dict[tuple[int, int], list[MedicineBatch]] = {}
    for b in batches:
        grouped.setdefault((b.facility_id, b.medicine_id), []).append(b)

    recommendations = []
    for (fid, mid), group in grouped.items():
        first = group[0]
        recommendations.append(
            {
                "facility_id": fid,
                "facility_name": first.facility.name if first.facility else "",
                "medicine_id": mid,
                "medicine_name": first.medicine.name if first.medicine else "",
                "recommended_batch_id": first.id,
                "recommended_batch_number": first.batch_number,
                "expiry_date": first.expiry_date,
                "days_to_expiry": (first.expiry_date - today).days,
                "available_quantity": first.available_quantity,
                "total_eligible_batches": len(group),
                "reason": (
                    f"Earliest expiring eligible ACTIVE batch ({first.expiry_date.isoformat()}, "
                    f"{(first.expiry_date - today).days} days remaining). Expired and held batches excluded."
                ),
            }
        )
    return recommendations


def create_batch(db: Session, payload, user) -> MedicineBatch:
    existing = db.query(MedicineBatch).filter(MedicineBatch.batch_number == payload.batch_number).first()
    if existing:
        raise ValueError(f"Batch number '{payload.batch_number}' already exists.")

    med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
    if not med:
        raise ValueError("Medicine not found.")
    fac = db.query(Facility).filter(Facility.id == payload.facility_id).first()
    if not fac:
        raise ValueError("Facility not found.")
    if payload.expiry_date <= payload.manufacture_date:
        raise ValueError("Expiry date must be after manufacture date.")

    today = date.today()
    status = BatchStatus.EXPIRED.value if payload.expiry_date < today else BatchStatus.ACTIVE.value
    rec_date = payload.received_date or today
    next_seq = (db.query(MedicineBatch).count() or 0) + 10001
    barcode_val = f"MS{next_seq:08d}"
    while db.query(MedicineBatch).filter(MedicineBatch.barcode_value == barcode_val).first():
        next_seq += 1
        barcode_val = f"MS{next_seq:08d}"

    batch = MedicineBatch(
        batch_number=payload.batch_number.strip(),
        medicine_id=payload.medicine_id,
        facility_id=payload.facility_id,
        supplier_id=payload.supplier_id,
        quantity=payload.quantity,
        reserved_quantity=0,
        initial_quantity=payload.quantity,
        manufacture_date=payload.manufacture_date,
        expiry_date=payload.expiry_date,
        received_date=rec_date,
        unit_cost=payload.unit_cost if payload.unit_cost is not None else med.unit_cost,
        status=status,
        qr_code_token=f"MSAI-QR-{payload.batch_number.strip()}",
        barcode_value=barcode_val,
    )
    db.add(batch)
    db.flush()

    db.add(
        InventoryTransaction(
            batch_id=batch.id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            transaction_type="ADD",
            quantity_delta=batch.quantity,
            balance_after=batch.quantity,
            reference_type="BATCH_CREATE",
            reference_id=batch.id,
            notes="New batch registered",
            performed_by_user_id=user.id if user else None,
        )
    )
    record_audit_log(
        db,
        action="BATCH_CREATED",
        entity_type="MedicineBatch",
        entity_id=batch.id,
        facility_id=batch.facility_id,
        user=user,
        description=f"Registered batch {batch.batch_number} ({med.name}) qty {batch.quantity} at {fac.name}.",
    )
    db.commit()
    db.refresh(batch)
    return batch


def adjust_batch_stock(db: Session, batch_id: int, delta: int, notes: Optional[str], user) -> MedicineBatch:
    if delta == 0:
        raise ValueError("Stock adjustment delta cannot be zero.")

    batch = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first()
    if not batch:
        raise ValueError("Batch not found.")

    if batch.status in (BatchStatus.HOLD.value, BatchStatus.QUARANTINE.value) and delta < 0:
        raise ValueError(f"Cannot dispense or reduce stock from a batch in {batch.status} status.")
    if batch.status == BatchStatus.EXPIRED.value and delta > 0:
        raise ValueError("Cannot add usable stock to an EXPIRED batch.")

    new_qty = batch.quantity + delta
    if new_qty < 0:
        raise ValueError("Insufficient batch quantity for reduction.")
    if new_qty < batch.reserved_quantity:
        raise ValueError(
            f"Cannot reduce quantity to {new_qty}; {batch.reserved_quantity} units are reserved for active transfers."
        )

    batch.quantity = new_qty
    if new_qty == 0 and batch.status == BatchStatus.ACTIVE.value:
        batch.status = BatchStatus.DEPLETED.value
    elif new_qty > 0 and batch.status == BatchStatus.DEPLETED.value and batch.expiry_date >= date.today():
        batch.status = BatchStatus.ACTIVE.value

    tx_type = "ADD" if delta > 0 else "REDUCE"
    db.add(
        InventoryTransaction(
            batch_id=batch.id,
            facility_id=batch.facility_id,
            medicine_id=batch.medicine_id,
            transaction_type=tx_type,
            quantity_delta=delta,
            balance_after=new_qty,
            reference_type="MANUAL_ADJUSTMENT",
            reference_id=batch.id,
            notes=notes or f"Stock {tx_type.lower()} by {abs(delta)} units",
            performed_by_user_id=user.id if user else None,
        )
    )
    record_audit_log(
        db,
        action=f"STOCK_{tx_type}",
        entity_type="MedicineBatch",
        entity_id=batch.id,
        facility_id=batch.facility_id,
        user=user,
        description=f"{tx_type} {abs(delta)} units on batch {batch.batch_number} (new balance: {new_qty}).",
        metadata={"delta": delta, "balance_after": new_qty, "notes": notes},
    )

    # Check safety-stock violation across facility
    cfg = (
        db.query(FacilityInventoryConfig)
        .filter(
            FacilityInventoryConfig.facility_id == batch.facility_id,
            FacilityInventoryConfig.medicine_id == batch.medicine_id,
        )
        .first()
    )
    if cfg and delta < 0:
        total_active = sum(
            b.available_quantity
            for b in db.query(MedicineBatch)
            .filter(
                MedicineBatch.facility_id == batch.facility_id,
                MedicineBatch.medicine_id == batch.medicine_id,
                MedicineBatch.status == BatchStatus.ACTIVE.value,
                MedicineBatch.expiry_date >= date.today(),
            )
            .all()
        )
        if total_active < cfg.safety_stock:
            med = db.query(Medicine).filter(Medicine.id == batch.medicine_id).first()
            fac = db.query(Facility).filter(Facility.id == batch.facility_id).first()
            create_notification(
                db,
                title=f"Safety Stock Breach: {med.name if med else batch.medicine_id}",
                message=(
                    f"{fac.name if fac else 'Facility'} available stock ({total_active}) fell below "
                    f"safety stock ({cfg.safety_stock})."
                ),
                category="STOCKOUT",
                severity="Critical" if total_active <= cfg.daily_consumption_rate * 3 else "High",
                facility_id=batch.facility_id,
                medicine_id=batch.medicine_id,
                batch_id=batch.id,
            )

    db.commit()
    db.refresh(batch)
    return batch

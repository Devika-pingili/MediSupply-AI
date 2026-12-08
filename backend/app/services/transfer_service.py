from datetime import date, timedelta
from typing import List, Optional
from sqlalchemy.orm import Session, joinedload

from app.models.batch import BatchStatus, MedicineBatch
from app.models.consumption import InventoryTransaction
from app.models.transfer import Transfer, TransferHistory, TransferStatus
from app.services.audit_service import record_audit_log
from app.services.notification_service import create_notification
from app.services.redistribution_service import validate_transfer_request

VALID_TRANSITIONS = {
    TransferStatus.PENDING.value: [
        TransferStatus.APPROVED.value,
        TransferStatus.REJECTED.value,
        TransferStatus.CANCELLED.value,
    ],
    TransferStatus.APPROVED.value: [
        TransferStatus.DISPATCHED.value,
        TransferStatus.CANCELLED.value,
    ],
    TransferStatus.DISPATCHED.value: [
        TransferStatus.IN_TRANSIT.value,
    ],
    TransferStatus.IN_TRANSIT.value: [
        TransferStatus.DELIVERED.value,
    ],
    TransferStatus.DELIVERED.value: [],
    TransferStatus.REJECTED.value: [],
    TransferStatus.CANCELLED.value: [],
}


def serialize_transfer(t: Transfer) -> dict:
    return {
        "id": t.id,
        "transfer_code": t.transfer_code,
        "source_facility_id": t.source_facility_id,
        "source_facility_name": t.source_facility.name if t.source_facility else "",
        "destination_facility_id": t.destination_facility_id,
        "destination_facility_name": t.destination_facility.name if t.destination_facility else "",
        "medicine_id": t.medicine_id,
        "medicine_name": t.medicine.name if t.medicine else "",
        "batch_id": t.batch_id,
        "batch_number": t.batch.batch_number if t.batch else "",
        "quantity": t.quantity,
        "status": t.status,
        "estimated_transit_days": t.estimated_transit_days,
        "estimated_delivery_date": t.estimated_delivery_date,
        "recommended_by_engine": t.recommended_by_engine,
        "decision_notes": t.decision_notes,
        "tracking_disclaimer": "Simulated/illustrative transit schedule (no live GPS telemetry)",
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "history": [
            {
                "id": h.id,
                "from_status": h.from_status,
                "to_status": h.to_status,
                "changed_by_username": h.changed_by.username if h.changed_by else "system",
                "notes": h.notes,
                "changed_at": h.changed_at,
            }
            for h in sorted(t.history, key=lambda x: x.changed_at)
        ],
    }


def list_transfers(db: Session, status: Optional[str] = None, facility_id: Optional[int] = None) -> List[dict]:
    query = db.query(Transfer).options(
        joinedload(Transfer.source_facility),
        joinedload(Transfer.destination_facility),
        joinedload(Transfer.medicine),
        joinedload(Transfer.batch),
        joinedload(Transfer.history).joinedload(TransferHistory.changed_by),
    )
    if status:
        query = query.filter(Transfer.status == status)
    if facility_id:
        query = query.filter(
            (Transfer.source_facility_id == facility_id) | (Transfer.destination_facility_id == facility_id)
        )
    transfers = query.order_by(Transfer.created_at.desc()).all()
    return [serialize_transfer(t) for t in transfers]


def create_transfer(db: Session, payload, user) -> Transfer:
    batch, transit_days = validate_transfer_request(
        db,
        source_facility_id=payload.source_facility_id,
        destination_facility_id=payload.destination_facility_id,
        medicine_id=payload.medicine_id,
        batch_id=payload.batch_id,
        quantity=payload.quantity,
        idempotency_key=payload.idempotency_key,
    )

    seq = (db.query(Transfer).count() or 0) + 1
    code = f"TRF-{date.today().year}-{seq:04d}"
    while db.query(Transfer).filter(Transfer.transfer_code == code).first():
        seq += 1
        code = f"TRF-{date.today().year}-{seq:04d}"

    transfer = Transfer(
        transfer_code=code,
        source_facility_id=payload.source_facility_id,
        destination_facility_id=payload.destination_facility_id,
        medicine_id=payload.medicine_id,
        batch_id=batch.id,
        quantity=payload.quantity,
        status=TransferStatus.PENDING.value,
        estimated_transit_days=transit_days,
        estimated_delivery_date=date.today() + timedelta(days=max(1, int(round(transit_days)))),
        recommended_by_engine=payload.recommended_by_engine,
        decision_notes=payload.decision_notes,
        idempotency_key=payload.idempotency_key,
        requested_by_user_id=user.id if user else None,
    )
    db.add(transfer)
    db.flush()

    db.add(
        TransferHistory(
            transfer_id=transfer.id,
            from_status=None,
            to_status=TransferStatus.PENDING.value,
            changed_by_user_id=user.id if user else None,
            notes=payload.decision_notes or "Transfer request created.",
        )
    )
    record_audit_log(
        db,
        action="TRANSFER_REQUESTED",
        entity_type="Transfer",
        entity_id=transfer.id,
        facility_id=transfer.source_facility_id,
        user=user,
        description=f"Requested transfer {transfer.transfer_code} of {transfer.quantity} units (batch {batch.batch_number}).",
    )
    create_notification(
        db,
        title=f"Transfer Request Created: {transfer.transfer_code}",
        message=f"Pending approval for {transfer.quantity} units of batch {batch.batch_number}.",
        category="TRANSFER",
        severity="Medium",
        facility_id=transfer.destination_facility_id,
        medicine_id=transfer.medicine_id,
        batch_id=batch.id,
    )
    db.commit()
    db.refresh(transfer)
    return transfer


def transition_transfer(
    db: Session,
    transfer_id: int,
    target_status: str,
    notes: Optional[str],
    user,
) -> Transfer:
    """
    Atomic state transition handler:
    - Pending -> Approved: Reserves stock on source batch (`reserved_quantity += qty`) after re-validating constraints.
    - Approved -> Cancelled: Releases reserved stock (`reserved_quantity -= qty`).
    - In Transit -> Delivered: Deducts source batch (`quantity -= qty`, `reserved_quantity -= qty`)
      and credits a destination batch, recording both TRANSFER_OUT and TRANSFER_IN transactions.
    """
    transfer = (
        db.query(Transfer)
        .options(joinedload(Transfer.batch))
        .filter(Transfer.id == transfer_id)
        .first()
    )
    if not transfer:
        raise ValueError("Transfer not found.")

    current = transfer.status
    allowed = VALID_TRANSITIONS.get(current, [])
    if target_status not in allowed:
        raise ValueError(
            f"Invalid state transition from '{current}' to '{target_status}'. Allowed: {allowed or 'none (terminal state)'}."
        )

    batch = db.query(MedicineBatch).filter(MedicineBatch.id == transfer.batch_id).first()
    if not batch:
        raise ValueError("Associated source batch not found.")

    if target_status == TransferStatus.APPROVED.value:
        if batch.status != BatchStatus.ACTIVE.value or batch.expiry_date < date.today():
            raise ValueError(f"Cannot approve transfer: source batch {batch.batch_number} is {batch.status} or expired.")
        if batch.available_quantity < transfer.quantity:
            raise ValueError(
                f"Cannot approve transfer: insufficient unreserved stock ({batch.available_quantity} available < {transfer.quantity} needed)."
            )
        batch.reserved_quantity += transfer.quantity
        transfer.approved_by_user_id = user.id if user else None

    elif target_status == TransferStatus.CANCELLED.value:
        if current == TransferStatus.APPROVED.value:
            batch.reserved_quantity = max(0, batch.reserved_quantity - transfer.quantity)

    elif target_status == TransferStatus.DELIVERED.value:
        if batch.reserved_quantity < transfer.quantity or batch.quantity < transfer.quantity:
            raise ValueError("Stock reservation integrity error during delivery completion.")

        # Deduct source batch atomically
        batch.reserved_quantity -= transfer.quantity
        batch.quantity -= transfer.quantity
        if batch.quantity == 0:
            batch.status = BatchStatus.DEPLETED.value

        db.add(
            InventoryTransaction(
                batch_id=batch.id,
                facility_id=transfer.source_facility_id,
                medicine_id=transfer.medicine_id,
                transaction_type="TRANSFER_OUT",
                quantity_delta=-transfer.quantity,
                balance_after=batch.quantity,
                reference_type="Transfer",
                reference_id=transfer.id,
                notes=f"Delivered via {transfer.transfer_code} to facility #{transfer.destination_facility_id}",
                performed_by_user_id=user.id if user else None,
            )
        )

        # Credit destination batch (preserve traceability lineage)
        dest_batch_num = f"{batch.batch_number}-T{transfer.id}"
        next_seq = (db.query(MedicineBatch).count() or 0) + 20001
        barcode_val = f"MS{next_seq:08d}"
        while db.query(MedicineBatch).filter(MedicineBatch.barcode_value == barcode_val).first():
            next_seq += 1
            barcode_val = f"MS{next_seq:08d}"

        dest_batch = MedicineBatch(
            batch_number=dest_batch_num,
            medicine_id=transfer.medicine_id,
            facility_id=transfer.destination_facility_id,
            supplier_id=batch.supplier_id,
            quantity=transfer.quantity,
            reserved_quantity=0,
            initial_quantity=transfer.quantity,
            manufacture_date=batch.manufacture_date,
            expiry_date=batch.expiry_date,
            received_date=date.today(),
            unit_cost=batch.unit_cost,
            status=BatchStatus.ACTIVE.value,
            qr_code_token=f"MSAI-QR-{dest_batch_num}",
            barcode_value=barcode_val,
        )
        db.add(dest_batch)
        db.flush()

        db.add(
            InventoryTransaction(
                batch_id=dest_batch.id,
                facility_id=transfer.destination_facility_id,
                medicine_id=transfer.medicine_id,
                transaction_type="TRANSFER_IN",
                quantity_delta=transfer.quantity,
                balance_after=dest_batch.quantity,
                reference_type="Transfer",
                reference_id=transfer.id,
                notes=f"Received via {transfer.transfer_code} from source batch {batch.batch_number}",
                performed_by_user_id=user.id if user else None,
            )
        )

    transfer.status = target_status
    if notes:
        transfer.decision_notes = notes

    db.add(
        TransferHistory(
            transfer_id=transfer.id,
            from_status=current,
            to_status=target_status,
            changed_by_user_id=user.id if user else None,
            notes=notes or f"Transitioned from {current} to {target_status}.",
        )
    )

    action_map = {
        TransferStatus.APPROVED.value: "TRANSFER_APPROVED",
        TransferStatus.REJECTED.value: "TRANSFER_REJECTED",
        TransferStatus.DISPATCHED.value: "TRANSFER_DISPATCHED",
        TransferStatus.IN_TRANSIT.value: "TRANSFER_IN_TRANSIT",
        TransferStatus.DELIVERED.value: "TRANSFER_DELIVERED",
        TransferStatus.CANCELLED.value: "TRANSFER_CANCELLED",
    }
    record_audit_log(
        db,
        action=action_map.get(target_status, "TRANSFER_UPDATED"),
        entity_type="Transfer",
        entity_id=transfer.id,
        facility_id=transfer.source_facility_id,
        user=user,
        description=f"Transfer {transfer.transfer_code} transitioned {current} -> {target_status}.",
        metadata={"notes": notes},
    )
    create_notification(
        db,
        title=f"Transfer {transfer.transfer_code}: {target_status}",
        message=f"{transfer.quantity} units of batch {batch.batch_number} moved to status '{target_status}'.",
        category="TRANSFER",
        severity="Info" if target_status == TransferStatus.DELIVERED.value else "Medium",
        facility_id=transfer.destination_facility_id,
        medicine_id=transfer.medicine_id,
        batch_id=batch.id,
        deduplicate_unresolved=False,
    )

    db.commit()
    db.refresh(transfer)
    return transfer

import io
from typing import Optional
import barcode
from barcode.writer import ImageWriter
import qrcode
from sqlalchemy.orm import Session, joinedload

from app.models.batch import BatchScan, MedicineBatch
from app.models.consumption import InventoryTransaction
from app.services.audit_service import record_audit_log
from app.services.inventory_service import serialize_batch, sync_expired_batches


def generate_qr_png(data: str) -> bytes:
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=3,
    )
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0f172a", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def generate_barcode_png(code_value: str) -> bytes:
    code128 = barcode.get_barcode_class("code128")
    writer = ImageWriter()
    bc = code128(code_value, writer=writer)
    buf = io.BytesIO()
    bc.write(buf, options={"module_height": 10.0, "font_size": 8, "text_distance": 3.0, "quiet_zone": 3.0})
    return buf.getvalue()


def lookup_batch_by_code(db: Session, code: str) -> Optional[MedicineBatch]:
    sync_expired_batches(db)
    clean = code.strip()
    return (
        db.query(MedicineBatch)
        .options(
            joinedload(MedicineBatch.medicine),
            joinedload(MedicineBatch.facility),
            joinedload(MedicineBatch.supplier),
            joinedload(MedicineBatch.scans).joinedload(BatchScan.scanned_by),
            joinedload(MedicineBatch.scans).joinedload(BatchScan.facility),
        )
        .filter(
            (MedicineBatch.batch_number == clean)
            | (MedicineBatch.qr_code_token == clean)
            | (MedicineBatch.barcode_value == clean)
        )
        .first()
    )


def record_batch_scan(
    db: Session,
    *,
    code: str,
    scan_method: str,
    facility_id: Optional[int],
    notes: Optional[str],
    user,
) -> dict:
    batch = lookup_batch_by_code(db, code)
    if not batch:
        raise ValueError(f"No medicine batch matched code '{code}'.")

    scan = BatchScan(
        batch_id=batch.id,
        scanned_by_user_id=user.id if user else None,
        facility_id=facility_id or batch.facility_id,
        scan_method=scan_method,
        notes=notes,
    )
    db.add(scan)
    db.flush()

    record_audit_log(
        db,
        action="BATCH_SCANNED",
        entity_type="MedicineBatch",
        entity_id=batch.id,
        facility_id=scan.facility_id,
        user=user,
        description=f"Batch {batch.batch_number} looked up via {scan_method} scan.",
        metadata={"code": code, "scan_method": scan_method},
    )
    db.commit()
    db.refresh(batch)

    movements = (
        db.query(InventoryTransaction)
        .filter(InventoryTransaction.batch_id == batch.id)
        .order_by(InventoryTransaction.created_at.desc())
        .limit(20)
        .all()
    )

    return {
        "scan_id": scan.id,
        "scan_method": scan.scan_method,
        "scanned_at": scan.scanned_at,
        "batch": serialize_batch(batch),
        "scan_history": [
            {
                "id": s.id,
                "scan_method": s.scan_method,
                "scanned_by": s.scanned_by.username if s.scanned_by else "system",
                "facility_name": s.facility.name if s.facility else "",
                "notes": s.notes,
                "scanned_at": s.scanned_at,
            }
            for s in sorted(batch.scans, key=lambda x: x.scanned_at, reverse=True)
        ],
        "movement_history": [
            {
                "id": m.id,
                "transaction_type": m.transaction_type,
                "quantity_delta": m.quantity_delta,
                "balance_after": m.balance_after,
                "notes": m.notes,
                "created_at": m.created_at,
            }
            for m in movements
        ],
    }

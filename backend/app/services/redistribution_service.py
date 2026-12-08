from datetime import date, timedelta
from typing import List, Optional, Tuple
from sqlalchemy.orm import Session, joinedload

from app.models.batch import BatchStatus, MedicineBatch
from app.models.facility import Facility, FacilityConnection
from app.models.medicine import FacilityInventoryConfig, Medicine
from app.models.transfer import Transfer, TransferStatus
from app.services.inventory_service import sync_expired_batches

EXPIRY_BUFFER_DAYS = 5


def get_transit_days(db: Session, source_facility_id: int, destination_facility_id: int) -> float:
    conn = (
        db.query(FacilityConnection)
        .filter(
            FacilityConnection.source_facility_id == source_facility_id,
            FacilityConnection.target_facility_id == destination_facility_id,
        )
        .first()
    )
    return conn.estimated_transit_days if conn else 1.5


def compute_facility_medicine_metrics(db: Session) -> dict:
    """Compute usable stock, safety stock, daily rate, and inbound transfers per (facility_id, medicine_id)."""
    sync_expired_batches(db)
    today = date.today()
    configs = db.query(FacilityInventoryConfig).all()
    batches = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.status == BatchStatus.ACTIVE.value,
            MedicineBatch.expiry_date >= today,
        )
        .order_by(MedicineBatch.expiry_date.asc())
        .all()
    )
    inbound_transfers = (
        db.query(Transfer)
        .filter(
            Transfer.status.in_(
                [
                    TransferStatus.PENDING.value,
                    TransferStatus.APPROVED.value,
                    TransferStatus.DISPATCHED.value,
                    TransferStatus.IN_TRANSIT.value,
                ]
            )
        )
        .all()
    )

    batches_by_key: dict[tuple[int, int], list[MedicineBatch]] = {}
    for b in batches:
        batches_by_key.setdefault((b.facility_id, b.medicine_id), []).append(b)

    inbound_by_key: dict[tuple[int, int], int] = {}
    for t in inbound_transfers:
        k = (t.destination_facility_id, t.medicine_id)
        inbound_by_key[k] = inbound_by_key.get(k, 0) + t.quantity

    metrics = {}
    for cfg in configs:
        k = (cfg.facility_id, cfg.medicine_id)
        f_batches = batches_by_key.get(k, [])
        usable = sum(b.available_quantity for b in f_batches)
        inbound = inbound_by_key.get(k, 0)
        rate = max(0.1, cfg.daily_consumption_rate)
        days_cover = round(usable / rate, 1)
        # Surplus above safety stock + 10-day operational buffer
        donor_reserve = cfg.safety_stock + int(round(rate * 10))
        surplus = max(0, usable - max(cfg.safety_stock, donor_reserve))
        # Recipient target: safety stock + 14-day runway
        target_stock = cfg.safety_stock + int(round(rate * 14))
        need = max(0, target_stock - (usable + inbound))
        metrics[k] = {
            "config": cfg,
            "batches": f_batches,
            "usable": usable,
            "inbound": inbound,
            "rate": rate,
            "days_cover": days_cover,
            "surplus": surplus,
            "need": need,
            "target_stock": target_stock,
        }
    return metrics


def get_redistribution_recommendations(
    db: Session,
    medicine_id: Optional[int] = None,
) -> List[dict]:
    """
    Identify shortage recipients and surplus donors, match eligible FEFO batches,
    and compute optimal validated transfer quantities.
    """
    today = date.today()
    metrics = compute_facility_medicine_metrics(db)
    facilities = {f.id: f for f in db.query(Facility).all()}
    medicines = {m.id: m for m in db.query(Medicine).all()}

    med_ids = [medicine_id] if medicine_id else list(medicines.keys())
    recommendations = []

    for mid in med_ids:
        med = medicines.get(mid)
        if not med:
            continue

        med_entries = [(fid, m) for (fid, m_id), m in metrics.items() if m_id == mid]
        # Recipients: critical/high shortage (below safety stock or < 7 days cover)
        recipients = [
            (fid, m)
            for fid, m in med_entries
            if m["need"] > 0 and (m["days_cover"] <= 7.0 or (m["usable"] + m["inbound"]) <= m["config"].safety_stock)
        ]
        # Donors: surplus available and > 14 days cover
        donors = [
            (fid, m)
            for fid, m in med_entries
            if m["surplus"] > 0 and m["days_cover"] >= 14.0
        ]
        recipients.sort(key=lambda item: item[1]["days_cover"])
        donors.sort(key=lambda item: -item[1]["surplus"])

        for rec_fid, rec_m in recipients:
            remaining_need = rec_m["need"]
            if remaining_need <= 0:
                continue

            for don_fid, don_m in donors:
                if don_fid == rec_fid or don_m["surplus"] <= 0 or remaining_need <= 0:
                    continue

                transit_days = get_transit_days(db, don_fid, rec_fid)
                min_expiry_date = today + timedelta(days=int(round(transit_days)) + EXPIRY_BUFFER_DAYS)

                # FEFO eligible batches that satisfy expiry buffer and are ACTIVE
                eligible_batches = [
                    b
                    for b in don_m["batches"]
                    if b.status == BatchStatus.ACTIVE.value
                    and b.available_quantity > 0
                    and b.expiry_date >= min_expiry_date
                ]
                if not eligible_batches:
                    continue

                best_batch = eligible_batches[0]  # Earliest expiry meeting safety buffer
                consumption_during_transit = round(rec_m["rate"] * transit_days, 1)
                adjusted_need = max(0, remaining_need + int(round(consumption_during_transit)))
                # Cap by max recipient need (do not exceed target_stock - usable - inbound + transit consumption)
                max_recipient_cap = max(
                    0, rec_m["target_stock"] - (rec_m["usable"] + rec_m["inbound"]) + int(round(consumption_during_transit))
                )
                donor_max_safe = min(don_m["surplus"], best_batch.available_quantity)
                qty = min(donor_max_safe, adjusted_need, max_recipient_cap)
                if qty <= 0:
                    continue

                don_fac = facilities[don_fid]
                rec_fac = facilities[rec_fid]
                donor_after = don_m["usable"] - qty
                recipient_after = rec_m["usable"] + qty
                recipient_days_after = round(recipient_after / rec_m["rate"], 1)

                recommendations.append(
                    {
                        "medicine_id": mid,
                        "medicine_sku": med.sku,
                        "medicine_name": med.name,
                        "unit": med.unit,
                        "source_facility_id": don_fid,
                        "source_facility_name": don_fac.name,
                        "destination_facility_id": rec_fid,
                        "destination_facility_name": rec_fac.name,
                        "batch_id": best_batch.id,
                        "batch_number": best_batch.batch_number,
                        "batch_expiry_date": best_batch.expiry_date.isoformat(),
                        "batch_available_quantity": best_batch.available_quantity,
                        "recommended_quantity": int(qty),
                        "donor_current_stock": don_m["usable"],
                        "donor_safety_stock": don_m["config"].safety_stock,
                        "donor_stock_after": donor_after,
                        "donor_surplus": don_m["surplus"],
                        "recipient_current_stock": rec_m["usable"],
                        "recipient_safety_stock": rec_m["config"].safety_stock,
                        "recipient_daily_consumption": rec_m["rate"],
                        "recipient_days_before": rec_m["days_cover"],
                        "recipient_days_after": recipient_days_after,
                        "estimated_transit_days": transit_days,
                        "consumption_during_transit": consumption_during_transit,
                        "expiry_buffer_days": EXPIRY_BUFFER_DAYS,
                        "priority": "Critical" if rec_m["days_cover"] <= 3.0 else "High",
                        "explanation": (
                            f"{don_fac.name} holds {don_m['usable']} {med.unit} (surplus {don_m['surplus']} above safety+buffer). "
                            f"Transferring {qty} {med.unit} from FEFO batch {best_batch.batch_number} keeps donor at {donor_after} "
                            f"(>= safety {don_m['config'].safety_stock}) and lifts {rec_fac.name} from {rec_m['days_cover']}d to {recipient_days_after}d coverage "
                            f"(accounting for {consumption_during_transit} {med.unit} consumed over {transit_days}d illustrative transit)."
                        ),
                    }
                )

                don_m["surplus"] -= qty
                don_m["usable"] -= qty
                remaining_need -= qty

    prio_order = {"Critical": 0, "High": 1}
    recommendations.sort(key=lambda x: (prio_order.get(x["priority"], 9), x["recipient_days_before"]))
    return recommendations


def validate_transfer_request(
    db: Session,
    *,
    source_facility_id: int,
    destination_facility_id: int,
    medicine_id: int,
    batch_id: int,
    quantity: int,
    idempotency_key: Optional[str] = None,
) -> Tuple[MedicineBatch, float]:
    """Strict backend validation preventing unsafe, expired, held, or duplicate transfers."""
    sync_expired_batches(db)
    today = date.today()

    if source_facility_id == destination_facility_id:
        raise ValueError("Source and destination facilities must be different.")
    if quantity <= 0:
        raise ValueError("Transfer quantity must be greater than zero.")

    if idempotency_key:
        dup_key = db.query(Transfer).filter(Transfer.idempotency_key == idempotency_key).first()
        if dup_key:
            raise ValueError(f"Duplicate transfer request detected (idempotency key already used by {dup_key.transfer_code}).")

    batch = (
        db.query(MedicineBatch)
        .options(joinedload(MedicineBatch.medicine))
        .filter(MedicineBatch.id == batch_id)
        .first()
    )
    if not batch:
        raise ValueError("Selected batch does not exist.")
    if batch.facility_id != source_facility_id:
        raise ValueError("Selected batch does not belong to the source facility.")
    if batch.medicine_id != medicine_id:
        raise ValueError("Selected batch does not match the specified medicine.")
    if batch.status == BatchStatus.EXPIRED.value or batch.expiry_date < today:
        raise ValueError("Transfer blocked: Cannot transfer an EXPIRED batch.")
    if batch.status in (BatchStatus.HOLD.value, BatchStatus.QUARANTINE.value):
        raise ValueError(f"Transfer blocked: Batch is currently on {batch.status} (e.g., cold-chain excursion or quality hold).")
    if batch.status != BatchStatus.ACTIVE.value:
        raise ValueError(f"Transfer blocked: Batch status '{batch.status}' is not eligible for transfer.")

    if quantity > batch.available_quantity:
        raise ValueError(
            f"Transfer blocked: Requested quantity ({quantity}) exceeds batch available quantity ({batch.available_quantity}, with {batch.reserved_quantity} reserved)."
        )

    transit_days = get_transit_days(db, source_facility_id, destination_facility_id)
    days_left = (batch.expiry_date - today).days
    if days_left < (transit_days + EXPIRY_BUFFER_DAYS):
        raise ValueError(
            f"Transfer blocked: Batch expires in {days_left} days, below minimum transit + expiry safety buffer ({transit_days + EXPIRY_BUFFER_DAYS} days)."
        )

    # Check donor safety stock and donor surplus across all active non-expired batches at source
    donor_cfg = (
        db.query(FacilityInventoryConfig)
        .filter(
            FacilityInventoryConfig.facility_id == source_facility_id,
            FacilityInventoryConfig.medicine_id == medicine_id,
        )
        .first()
    )
    donor_total_avail = sum(
        b.available_quantity
        for b in db.query(MedicineBatch)
        .filter(
            MedicineBatch.facility_id == source_facility_id,
            MedicineBatch.medicine_id == medicine_id,
            MedicineBatch.status == BatchStatus.ACTIVE.value,
            MedicineBatch.expiry_date >= today,
        )
        .all()
    )
    if donor_cfg:
        donor_surplus = max(0, donor_total_avail - donor_cfg.safety_stock)
        if quantity > donor_surplus:
            raise ValueError(
                f"Transfer blocked: Quantity ({quantity}) exceeds donor surplus ({donor_surplus}) above safety stock ({donor_cfg.safety_stock})."
            )
        if (donor_total_avail - quantity) < donor_cfg.safety_stock:
            raise ValueError(
                f"Transfer blocked: Donor stock would fall below safety stock ({donor_cfg.safety_stock})."
            )

    # Check recipient need cap
    rec_cfg = (
        db.query(FacilityInventoryConfig)
        .filter(
            FacilityInventoryConfig.facility_id == destination_facility_id,
            FacilityInventoryConfig.medicine_id == medicine_id,
        )
        .first()
    )
    if rec_cfg:
        rec_total_avail = sum(
            b.available_quantity
            for b in db.query(MedicineBatch)
            .filter(
                MedicineBatch.facility_id == destination_facility_id,
                MedicineBatch.medicine_id == medicine_id,
                MedicineBatch.status == BatchStatus.ACTIVE.value,
                MedicineBatch.expiry_date >= today,
            )
            .all()
        )
        rec_inbound = sum(
            t.quantity
            for t in db.query(Transfer)
            .filter(
                Transfer.destination_facility_id == destination_facility_id,
                Transfer.medicine_id == medicine_id,
                Transfer.status.in_(
                    [
                        TransferStatus.PENDING.value,
                        TransferStatus.APPROVED.value,
                        TransferStatus.DISPATCHED.value,
                        TransferStatus.IN_TRANSIT.value,
                    ]
                ),
            )
            .all()
        )
        # Allow up to 30 days cover + safety stock + transit consumption
        max_need = max(
            0,
            int(round(rec_cfg.safety_stock + rec_cfg.daily_consumption_rate * (30 + transit_days)))
            - (rec_total_avail + rec_inbound),
        )
        if max_need <= 0:
            raise ValueError("Transfer blocked: Recipient facility already meets or exceeds maximum target stock.")
        if quantity > max_need:
            raise ValueError(
                f"Transfer blocked: Requested quantity ({quantity}) exceeds recipient facility maximum need ({max_need})."
            )

    # Prevent duplicate active transfer on same source/dest/batch/quantity
    duplicate_active = (
        db.query(Transfer)
        .filter(
            Transfer.source_facility_id == source_facility_id,
            Transfer.destination_facility_id == destination_facility_id,
            Transfer.batch_id == batch_id,
            Transfer.quantity == quantity,
            Transfer.status.in_(
                [
                    TransferStatus.PENDING.value,
                    TransferStatus.APPROVED.value,
                    TransferStatus.DISPATCHED.value,
                    TransferStatus.IN_TRANSIT.value,
                ]
            ),
        )
        .first()
    )
    if duplicate_active:
        raise ValueError(
            f"Duplicate transfer blocked: Active transfer {duplicate_active.transfer_code} already exists for this batch and quantity."
        )

    return batch, transit_days

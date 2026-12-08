from datetime import date
from typing import List, Optional
from sqlalchemy.orm import Session, joinedload

from app.models.batch import BatchStatus, MedicineBatch
from app.models.medicine import FacilityInventoryConfig
from app.services.inventory_service import sync_expired_batches


def analyze_expiry_intelligence(
    db: Session,
    facility_id: Optional[int] = None,
    risk_filter: Optional[str] = None,
) -> dict:
    """
    Detect expired batches, near-expiry batches, remaining shelf life,
    estimated consumption before expiry, and excess stock eligible for redistribution.
    Never recommends transferring expired or held batches.
    """
    sync_expired_batches(db)
    today = date.today()

    query = (
        db.query(MedicineBatch)
        .options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.facility))
        .filter(MedicineBatch.quantity > 0)
    )
    if facility_id:
        query = query.filter(MedicineBatch.facility_id == facility_id)

    batches = query.order_by(MedicineBatch.expiry_date.asc()).all()
    configs = {
        (c.facility_id, c.medicine_id): c
        for c in db.query(FacilityInventoryConfig).all()
    }

    items: List[dict] = []
    summary = {
        "expired_batches": 0,
        "critical_near_expiry": 0,
        "high_near_expiry": 0,
        "medium_near_expiry": 0,
        "excess_units_at_risk": 0,
        "estimated_value_at_risk": 0.0,
    }

    for b in batches:
        days_to_expiry = (b.expiry_date - today).days
        total_shelf_days = max(1, (b.expiry_date - b.manufacture_date).days)
        shelf_life_pct = round(max(0.0, min(100.0, (days_to_expiry / total_shelf_days) * 100.0)), 1)

        cfg = configs.get((b.facility_id, b.medicine_id))
        daily_rate = cfg.daily_consumption_rate if cfg else 5.0
        est_consumed_before_expiry = round(max(0, days_to_expiry) * daily_rate, 1)
        excess_before_expiry = max(0, int(round(b.available_quantity - est_consumed_before_expiry)))

        is_expired = b.status == BatchStatus.EXPIRED.value or days_to_expiry < 0
        is_held = b.status in (BatchStatus.HOLD.value, BatchStatus.QUARANTINE.value)

        if is_expired:
            risk = "Expired"
            summary["expired_batches"] += 1
            recommendation = "Quarantine and write off expired batch. Excluded from FEFO and redistribution."
        elif days_to_expiry <= 15:
            risk = "Critical"
            summary["critical_near_expiry"] += 1
            if is_held:
                recommendation = "Batch is on HOLD; inspect before any use. Do NOT redistribute."
            elif excess_before_expiry > 0:
                recommendation = f"Prioritize via FEFO immediately and redistribute up to {excess_before_expiry} excess units."
            else:
                recommendation = "Consume via FEFO priority within 15 days."
        elif days_to_expiry <= 30:
            risk = "High"
            summary["high_near_expiry"] += 1
            if is_held:
                recommendation = "Batch is on HOLD; resolve cold-chain/quality hold before action."
            elif excess_before_expiry > 0:
                recommendation = f"Surplus of {excess_before_expiry} units unlikely to be consumed before expiry; redistribute to high-demand facility."
            else:
                recommendation = "Use first under FEFO schedule."
        elif days_to_expiry <= 60:
            risk = "Medium"
            summary["medium_near_expiry"] += 1
            recommendation = "Monitor FEFO depletion rate."
        else:
            risk = "Low"
            recommendation = "Normal shelf life."

        if risk in ("Expired", "Critical", "High") and (excess_before_expiry > 0 or is_expired):
            at_risk_units = b.quantity if is_expired else excess_before_expiry
            summary["excess_units_at_risk"] += at_risk_units
            summary["estimated_value_at_risk"] = round(
                summary["estimated_value_at_risk"] + at_risk_units * b.unit_cost, 2
            )

        eligible_for_redistribution = (
            b.status == BatchStatus.ACTIVE.value
            and not is_expired
            and not is_held
            and days_to_expiry > 5
            and excess_before_expiry > 0
        )

        if risk_filter and risk.lower() != risk_filter.lower():
            continue

        items.append(
            {
                "batch_id": b.id,
                "batch_number": b.batch_number,
                "medicine_id": b.medicine_id,
                "medicine_name": b.medicine.name if b.medicine else "",
                "medicine_sku": b.medicine.sku if b.medicine else "",
                "facility_id": b.facility_id,
                "facility_name": b.facility.name if b.facility else "",
                "quantity": b.quantity,
                "available_quantity": b.available_quantity,
                "status": b.status,
                "expiry_date": b.expiry_date.isoformat(),
                "days_to_expiry": days_to_expiry,
                "remaining_shelf_life_pct": shelf_life_pct,
                "daily_consumption_rate": daily_rate,
                "estimated_consumption_before_expiry": est_consumed_before_expiry,
                "excess_stock_before_expiry": excess_before_expiry,
                "expiry_risk": risk,
                "eligible_for_redistribution": eligible_for_redistribution,
                "recommendation": recommendation,
            }
        )

    return {"summary": summary, "batches": items}

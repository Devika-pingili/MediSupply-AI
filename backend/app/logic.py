
from datetime import date, timedelta
from sqlalchemy.orm import Session
from . import models


ACTIVE_TRANSFER_STATUSES = (
    "PENDING",
    "APPROVED",
    "DISPATCHED",
    "IN_TRANSIT",
)


def usable_batch_quantity(batch, today=None):
    """Return inventory that is currently available for safe use or transfer."""
    today = today or date.today()
    if (
        getattr(batch, "status", "AVAILABLE") != "AVAILABLE"
        or batch.expiry_date is None
        or batch.expiry_date < today
    ):
        return 0
    return max(0, batch.quantity or 0)


def stock_metrics(batch, today=None):
    today = today or date.today()

    quantity = usable_batch_quantity(batch, today)
    consumption = max(0, batch.daily_consumption or 0)
    safety = max(0, batch.safety_stock or 0)
    lead_days = max(0, batch.lead_days or 0)

    days = quantity / consumption if consumption > 0 else 9999
    stockout = today + timedelta(days=int(days)) if days < 9999 else None
    reorder_point = safety + consumption * lead_days

    if quantity <= safety:
        risk = "CRITICAL"
    elif quantity <= reorder_point:
        risk = "HIGH"
    elif days <= lead_days + 5:
        risk = "MEDIUM"
    else:
        risk = "LOW"

    return {
        "days_remaining": round(days, 1) if days < 9999 else None,
        "stockout_date": stockout.isoformat() if stockout else None,
        "reorder_point": round(reorder_point, 1),
        "risk": risk,
        "reorder_quantity": max(0, int(round(reorder_point - quantity)))
    }


def expiry_metrics(batch, today=None):
    today = today or date.today()

    if batch.expiry_date is None:
        return {
            "days_to_expiry": None,
            "expected_consumption_before_expiry": 0,
            "potential_excess": 0,
            "risk": "UNKNOWN"
        }

    remaining = (batch.expiry_date - today).days
    consumption = max(0, batch.daily_consumption or 0)
    quantity = max(0, batch.quantity or 0)

    expected = int(consumption * max(0, remaining))
    excess = max(0, quantity - expected)

    if remaining < 0:
        risk = "EXPIRED"
    elif remaining <= 7:
        risk = "CRITICAL"
    elif remaining <= 30:
        risk = "HIGH"
    elif remaining <= 60:
        risk = "MEDIUM"
    else:
        risk = "LOW"

    return {
        "days_to_expiry": remaining,
        "expected_consumption_before_expiry": expected,
        "potential_excess": excess,
        "risk": risk
    }


def fefo_batches(db: Session, facility_id: int, medicine_id: int):
    return (
        db.query(models.Batch)
        .filter_by(
            facility_id=facility_id,
            medicine_id=medicine_id,
            status="AVAILABLE"
        )
        .filter(
            models.Batch.quantity > 0,
            models.Batch.expiry_date >= date.today()
        )
        .order_by(models.Batch.expiry_date.asc())
        .all()
    )


def redistribution_opportunities(db: Session, today=None, transit_days=2):
    today = today or date.today()
    cutoff = today + timedelta(days=max(0, int(transit_days)))

    batches = db.query(models.Batch).all()
    batches_by_medicine = {}
    for batch in batches:
        batches_by_medicine.setdefault(batch.medicine_id, []).append(batch)
    active_inbound = {}
    active_pairs = set()
    pending_outbound = {}
    for transfer in db.query(models.Transfer).filter(
        models.Transfer.status.in_(ACTIVE_TRANSFER_STATUSES)
    ).all():
        key = (transfer.medicine_id, transfer.recipient_id)
        active_inbound[key] = active_inbound.get(key, 0) + transfer.quantity
        active_pairs.add((transfer.batch_id, transfer.recipient_id))
        if transfer.status == "PENDING":
            pending_outbound[transfer.batch_id] = (
                pending_outbound.get(transfer.batch_id, 0) + transfer.quantity
            )

    result = []

    for med_id, group in sorted(batches_by_medicine.items()):

        facilities = {}

        for batch in group:
            fid = batch.facility_id
            data = facilities.setdefault(
                fid, {"stock": 0, "required": 0}
            )

            quantity = usable_batch_quantity(batch, today)
            safety = max(0, batch.safety_stock or 0)
            consumption = max(0, batch.daily_consumption or 0)

            data["stock"] += quantity
            data["required"] += safety + consumption * 7

        needs = {
            fid: max(
                0,
                int(
                    data["required"]
                    - data["stock"]
                    - active_inbound.get((med_id, fid), 0)
                ),
            )
            for fid, data in facilities.items()
        }

        donors = {}

        for batch in group:
            if batch.expiry_date is None or batch.expiry_date <= cutoff:
                continue

            quantity = usable_batch_quantity(batch, today)
            safety = max(0, batch.safety_stock or 0)
            consumption = max(0, batch.daily_consumption or 0)

            surplus = max(
                0,
                int(
                    quantity
                    - safety
                    - consumption * 2
                    - pending_outbound.get(batch.id, 0)
                ),
            )

            if surplus:
                donors.setdefault(batch.facility_id, []).append({
                    "batch": batch,
                    "remaining": surplus
                })

        for donor_id in sorted(donors):
            pool = sorted(
                donors[donor_id],
                key=lambda item: item["batch"].expiry_date
            )

            for recipient_id in sorted(needs):
                if recipient_id == donor_id or needs[recipient_id] <= 0:
                    continue

                for item in pool:
                    if needs[recipient_id] <= 0:
                        break
                    if (item["batch"].id, recipient_id) in active_pairs:
                        continue

                    quantity = min(
                        item["remaining"],
                        needs[recipient_id]
                    )

                    if quantity <= 0:
                        continue

                    result.append({
                        "batch_id": item["batch"].id,
                        "medicine_id": med_id,
                        "donor_id": donor_id,
                        "recipient_id": recipient_id,
                        "quantity": quantity,
                        "donor_surplus": item["remaining"],
                        "recipient_need": needs[recipient_id]
                    })

                    item["remaining"] -= quantity
                    needs[recipient_id] -= quantity

    return result


def audit(db, actor, action, entity, entity_id, detail):
    db.add(
        models.AuditLog(
            actor=actor,
            action=action,
            entity=entity,
            entity_id=entity_id,
            detail=detail
        )
    )


def smart_redistribution_plan(
    db: Session,
    today=None,
    transit_days: int = 2,
    expiry_buffer_days: int = 7
):
    """Build an enriched, deduplicated redistribution plan with facility/medicine names."""
    today = today or date.today()
    transit_days = max(0, int(transit_days))
    expiry_buffer_days = max(0, int(expiry_buffer_days))
    cutoff = today + timedelta(days=transit_days + expiry_buffer_days)

    batches = db.query(models.Batch).all()
    batches_by_medicine = {}
    for batch in batches:
        batches_by_medicine.setdefault(batch.medicine_id, []).append(batch)
    active_transfers = set()
    active_inbound = {}
    pending_outbound = {}
    for transfer in db.query(models.Transfer).filter(
        models.Transfer.status.in_(ACTIVE_TRANSFER_STATUSES)
    ).all():
        active_transfers.add((transfer.batch_id, transfer.recipient_id))
        key = (transfer.medicine_id, transfer.recipient_id)
        active_inbound[key] = active_inbound.get(key, 0) + transfer.quantity
        if transfer.status == "PENDING":
            pending_outbound[transfer.batch_id] = (
                pending_outbound.get(transfer.batch_id, 0) + transfer.quantity
            )

    facilities_map = {f.id: f.name for f in db.query(models.Facility).all()}
    medicines_map = {m.id: m.name for m in db.query(models.Medicine).all()}

    plan = []
    for med_id, group in sorted(batches_by_medicine.items()):
        needs = {}
        for b in group:
            fid = b.facility_id
            qty = usable_batch_quantity(b, today)
            safety = max(0, b.safety_stock or 0)
            cons = max(0, b.daily_consumption or 0)
            batch_need = max(0, int(safety + cons * (transit_days + 7) - qty))
            needs[fid] = needs.get(fid, 0) + batch_need
        for fid in needs:
            needs[fid] = max(
                0,
                needs[fid] - active_inbound.get((med_id, fid), 0),
            )

        donors = {}
        for b in group:
            if b.expiry_date is None or b.expiry_date <= cutoff:
                continue
            qty = usable_batch_quantity(b, today)
            safety = max(0, b.safety_stock or 0)
            cons = max(0, b.daily_consumption or 0)
            surplus = max(
                0,
                int(
                    qty
                    - safety
                    - cons * transit_days
                    - pending_outbound.get(b.id, 0)
                ),
            )
            if surplus > 0:
                donors.setdefault(b.facility_id, []).append({"batch": b, "remaining": surplus})

        for donor_id in sorted(donors):
            pool = sorted(donors[donor_id], key=lambda item: item["batch"].expiry_date)
            for recipient_id in sorted(needs):
                if recipient_id == donor_id or needs[recipient_id] <= 0:
                    continue
                for item in pool:
                    if needs[recipient_id] <= 0:
                        break
                    b = item["batch"]
                    if (b.id, recipient_id) in active_transfers:
                        continue
                    qty = min(item["remaining"], needs[recipient_id])
                    if qty <= 0:
                        continue
                    plan.append({
                        "batch_id": b.id,
                        "batch_number": b.batch_number,
                        "medicine_id": med_id,
                        "medicine_name": medicines_map.get(med_id, f"Medicine #{med_id}"),
                        "donor_id": donor_id,
                        "donor_name": facilities_map.get(donor_id, f"Facility #{donor_id}"),
                        "recipient_id": recipient_id,
                        "recipient_name": facilities_map.get(recipient_id, f"Facility #{recipient_id}"),
                        "donor_surplus": item["remaining"],
                        "recipient_need": needs[recipient_id],
                        "suggested_quantity": qty,
                        "days_to_expiry": (b.expiry_date - today).days,
                        "transport_days": transit_days,
                    })
                    item["remaining"] -= qty
                    needs[recipient_id] -= qty

    return plan


def inventory_forecast(db: Session, facility_id: int | None = None, today=None):
    """Deterministic 7, 14, and 30-day stock projections without modifying stored inventory."""
    today = today or date.today()
    q = db.query(models.Batch)
    if facility_id is not None:
        q = q.filter(models.Batch.facility_id == facility_id)
    batches = q.all()

    facilities_map = {f.id: f.name for f in db.query(models.Facility).all()}
    medicines_map = {m.id: m.name for m in db.query(models.Medicine).all()}

    forecasts = []
    for b in batches:
        qty = usable_batch_quantity(b, today)
        cons = max(0.0, float(b.daily_consumption or 0))
        safety = max(0, b.safety_stock or 0)
        days_rem = round(qty / cons, 1) if cons > 0 else None
        stockout_date = (today + timedelta(days=int(qty / cons))).isoformat() if cons > 0 else None

        proj_7 = max(0, round(qty - cons * 7, 1))
        proj_14 = max(0, round(qty - cons * 14, 1))
        proj_30 = max(0, round(qty - cons * 30, 1))

        is_critical = (qty <= safety) or (days_rem is not None and days_rem <= 7)
        forecasts.append({
            "batch_id": b.id,
            "batch_number": b.batch_number,
            "medicine_id": b.medicine_id,
            "medicine_name": medicines_map.get(b.medicine_id, f"Medicine #{b.medicine_id}"),
            "facility_id": b.facility_id,
            "facility_name": facilities_map.get(b.facility_id, f"Facility #{b.facility_id}"),
            "current_quantity": qty,
            "safety_stock": safety,
            "daily_consumption": cons,
            "days_remaining": days_rem,
            "stockout_date": stockout_date,
            "projected_7d": proj_7,
            "projected_14d": proj_14,
            "projected_30d": proj_30,
            "critical": is_critical,
            "is_estimate": True,
        })

    forecasts.sort(key=lambda x: (0 if x["critical"] else 1, x["days_remaining"] if x["days_remaining"] is not None else 9999))
    return forecasts


def smart_procurement_plan(db: Session, today=None):
    """Deterministic, explainable procurement prioritization aggregated per (facility, medicine)."""
    today = today or date.today()
    batches = db.query(models.Batch).all()
    facilities_map = {f.id: f.name for f in db.query(models.Facility).all()}
    medicines_map = {m.id: m.name for m in db.query(models.Medicine).all()}

    redist_by_med_rec = {}
    for r in smart_redistribution_plan(db, today=today):
        key = (r["medicine_id"], r["recipient_id"])
        redist_by_med_rec[key] = redist_by_med_rec.get(key, 0) + r["suggested_quantity"]
    active_inbound = {}
    for transfer in db.query(models.Transfer).filter(
        models.Transfer.status.in_(ACTIVE_TRANSFER_STATUSES)
    ).all():
        key = (transfer.medicine_id, transfer.recipient_id)
        active_inbound[key] = active_inbound.get(key, 0) + transfer.quantity

    grouped = {}
    for b in batches:
        key = (b.facility_id, b.medicine_id)
        g = grouped.setdefault(key, {
            "usable_qty": 0,
            "safety": 0,
            "cons": 0.0,
            "lead": 0,
            "expiring_soon": 0,
            "expired_excluded": 0,
            "undated_excluded": 0,
            "unavailable_excluded": 0,
        })
        raw_qty = max(0, b.quantity or 0)
        qty = usable_batch_quantity(b, today)
        cons = max(0.0, float(b.daily_consumption or 0))
        safety = max(0, b.safety_stock or 0)
        lead = max(0, b.lead_days or 7)
        days_to_exp = (b.expiry_date - today).days if b.expiry_date else None

        g["safety"] += safety
        g["cons"] += cons
        g["lead"] = max(g["lead"], lead)

        if days_to_exp is None:
            g["undated_excluded"] += raw_qty
            continue
        if days_to_exp < 0:
            g["expired_excluded"] += raw_qty
            continue
        if b.status != "AVAILABLE":
            g["unavailable_excluded"] += raw_qty
            continue

        horizon = lead + 14
        if days_to_exp is not None and days_to_exp < horizon:
            usable = min(qty, int(cons * days_to_exp))
            g["expiring_soon"] += max(0, qty - usable)
        else:
            usable = qty
        g["usable_qty"] += usable

    items = []
    for (fid, mid), g in grouped.items():
        qty = g["usable_qty"]
        cons = g["cons"]
        safety = g["safety"]
        lead = g["lead"] or 7
        target_stock = safety + cons * (lead + 14)
        gross_order = max(0, int(round(target_stock - qty)))
        redist_avail = redist_by_med_rec.get((mid, fid), 0)
        inbound_reserved = active_inbound.get((mid, fid), 0)
        recommended_order = max(
            0,
            gross_order - redist_avail - inbound_reserved,
        )
        if recommended_order <= 0:
            continue

        days_rem = round(qty / cons, 1) if cons > 0 else 9999
        if qty <= safety:
            urgency = "CRITICAL"
            score = 100 - min(99, days_rem)
        elif days_rem <= lead:
            urgency = "HIGH"
            score = 70 - min(69, days_rem)
        elif days_rem <= lead + 7:
            urgency = "MEDIUM"
            score = 40 - min(39, days_rem)
        else:
            urgency = "LOW"
            score = 10

        reasons = []
        if qty <= safety:
            reasons.append(f"At/below safety stock ({qty} <= {safety})")
        if cons > 0:
            reasons.append(f"{days_rem}d cover vs {lead}d supplier lead time")
        if g["expired_excluded"] > 0:
            reasons.append(f"Excluded {g['expired_excluded']} expired units")
        if g["undated_excluded"] > 0:
            reasons.append(
                f"Excluded {g['undated_excluded']} units without an expiry date"
            )
        if g["unavailable_excluded"] > 0:
            reasons.append(
                f"Excluded {g['unavailable_excluded']} unavailable units"
            )
        if g["expiring_soon"] > 0:
            reasons.append(f"{g['expiring_soon']} units expire before horizon")
        if redist_avail > 0:
            reasons.append(f"Deducted {redist_avail} units available via redistribution")
        if inbound_reserved > 0:
            reasons.append(f"Deducted {inbound_reserved} units reserved inbound")

        items.append({
            "medicine_id": mid,
            "medicine_name": medicines_map.get(mid, f"Medicine #{mid}"),
            "facility_id": fid,
            "facility_name": facilities_map.get(fid, f"Facility #{fid}"),
            "current_quantity": qty,
            "safety_stock": safety,
            "daily_consumption": round(cons, 2),
            "lead_days": lead,
            "days_remaining": days_rem if days_rem < 9999 else None,
            "gross_order": gross_order,
            "redistribution_available": redist_avail,
            "inbound_reserved": inbound_reserved,
            "recommended_order": recommended_order,
            "urgency": urgency,
            "priority_score": round(score, 1),
            "reason": "; ".join(reasons) if reasons else "Routine replenishment",
        })

    items.sort(key=lambda x: (-x["priority_score"], -x["recommended_order"]))
    return items

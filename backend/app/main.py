
from datetime import date, timedelta, datetime
import io
import os
import math
import re

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from .database import Base, engine, get_db
from . import models
from .logic import (
    stock_metrics,
    expiry_metrics,
    redistribution_opportunities,
    smart_procurement_plan,
    audit,
    ACTIVE_TRANSFER_STATUSES,
    usable_batch_quantity,
)
from .seed import seed
from .security import current_actor, require


app = FastAPI(
    title="MediSupply AI API",
    version="1.1.0",
    description="Synthetic-data medicine supply intelligence demo"
)


def parse_frontend_origins(value: str) -> list[str]:
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError(
            "FRONTEND_ORIGINS must contain explicit origins "
            "when credentials are enabled"
        )
    return origins


FRONTEND_ORIGINS = parse_frontend_origins(
    os.getenv(
        "FRONTEND_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173"
    )
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Demo-User", "X-Demo-Role"]
)


def strict_integer(value, field_name: str) -> int:
    if isinstance(value, bool) or value is None:
        raise HTTPException(400, f"{field_name} must be an integer")
    if isinstance(value, int):
        return value
    if (
        isinstance(value, float)
        and math.isfinite(value)
        and value.is_integer()
    ):
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        digits = stripped[1:] if stripped[:1] in ("+", "-") else stripped
        if digits and digits.isdigit():
            return int(stripped)
    raise HTTPException(400, f"{field_name} must be an integer")


def finite_number(value, field_name: str) -> float:
    if isinstance(value, bool) or value is None:
        raise HTTPException(400, f"{field_name} must be a finite number")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        raise HTTPException(400, f"{field_name} must be a finite number")
    if not math.isfinite(number):
        raise HTTPException(400, f"{field_name} must be a finite number")
    return number


def strict_boolean(value, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise HTTPException(400, f"{field_name} must be a boolean")
    return value


def lock_facilities(
    db: Session,
    facility_ids: tuple[int, ...],
) -> list[models.Facility]:
    ordered_ids = sorted(set(facility_ids))
    return (
        db.query(models.Facility)
        .filter(models.Facility.id.in_(ordered_ids))
        .order_by(models.Facility.id)
        .with_for_update()
        .all()
    )


# --------------------------------------------------
# STARTUP
# --------------------------------------------------

@app.on_event("startup")
def startup():
    Base.metadata.create_all(bind=engine)

    db = next(get_db())

    try:
        seed(db)
    finally:
        db.close()


# --------------------------------------------------
# HEALTH
# --------------------------------------------------

@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "demo_data": True
    }


# --------------------------------------------------
# FACILITIES
# --------------------------------------------------

@app.get("/api/facilities")
def facilities(db: Session = Depends(get_db)):
    return [
        {
            "id": f.id,
            "name": f.name,
            "region": f.region,
            "latitude": f.latitude,
            "longitude": f.longitude
        }
        for f in db.query(models.Facility).all()
    ]


# --------------------------------------------------
# MEDICINES
# --------------------------------------------------

@app.get("/api/medicines")
def medicines(db: Session = Depends(get_db)):
    return [
        {
            "id": m.id,
            "name": m.name,
            "category": m.category
        }
        for m in db.query(models.Medicine).all()
    ]


# --------------------------------------------------
# BATCH SERIALIZATION
# --------------------------------------------------

def batch_dict(b, stock=None, expiry=None):
    return {
        "id": b.id,
        "medicine_id": b.medicine_id,
        "medicine": b.medicine.name,
        "facility_id": b.facility_id,
        "facility": b.facility.name,
        "batch_number": b.batch_number,
        "quantity": b.quantity,
        "safety_stock": b.safety_stock,
        "daily_consumption": b.daily_consumption,
        "expiry_date": b.expiry_date.isoformat() if b.expiry_date else None,
        "supplier": b.supplier,
        "lead_days": b.lead_days,
        "status": b.status,
        "temperature_sensitive": b.temperature_sensitive,
        "stock": stock if stock is not None else stock_metrics(b),
        "expiry": expiry if expiry is not None else expiry_metrics(b)
    }


# --------------------------------------------------
# BATCHES
# --------------------------------------------------

@app.get("/api/batches")
def batches(
    facility_id: int | None = None,
    search: str = "",
    db: Session = Depends(get_db)
):
    q = db.query(models.Batch).options(
        joinedload(models.Batch.medicine),
        joinedload(models.Batch.facility),
    )

    if facility_id is not None:
        q = q.filter_by(facility_id=facility_id)

    rows = q.all()

    if search:
        search_text = search.lower()

        rows = [
            b for b in rows
            if search_text in b.medicine.name.lower()
            or search_text in b.batch_number.lower()
        ]

    return [batch_dict(b) for b in rows]


@app.post("/api/batches")
def create_batch(
    payload: dict,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    require(
        actor,
        "ADMIN",
        "FACILITY_MANAGER",
        "INVENTORY_OFFICER"
    )

    try:
        medicine_id = strict_integer(payload.get("medicine_id"), "medicine_id")
        facility_id = strict_integer(payload.get("facility_id"), "facility_id")
        quantity = strict_integer(payload.get("quantity"), "quantity")
        safety_stock = strict_integer(
            payload.get("safety_stock", 0),
            "safety_stock",
        )
        daily_consumption = finite_number(
            payload.get("daily_consumption", 1),
            "daily_consumption",
        )
        lead_days = strict_integer(
            payload.get("lead_days", 7),
            "lead_days",
        )

        if not db.get(models.Medicine, medicine_id):
            raise HTTPException(400, "Invalid medicine ID")

        if not db.get(models.Facility, facility_id):
            raise HTTPException(400, "Invalid facility ID")

        if (
            quantity < 0
            or safety_stock < 0
            or daily_consumption < 0
            or lead_days < 0
        ):
            raise HTTPException(
                400,
                "Batch values cannot be negative"
            )

        temp_min = payload.get("temp_min")
        temp_max = payload.get("temp_max")

        if (temp_min is None) != (temp_max is None):
            raise HTTPException(
                400,
                "Both temperature limits must be provided together"
            )

        if temp_min is not None:
            temp_min = finite_number(temp_min, "temp_min")
            temp_max = finite_number(temp_max, "temp_max")

            if temp_min >= temp_max:
                raise HTTPException(
                    400,
                    "Minimum temperature must be below maximum temperature"
                )

        batch_number = payload.get("batch_number")
        if not isinstance(batch_number, str):
            raise HTTPException(400, "batch_number must be a string")
        expiry_value = payload.get("expiry_date")
        if not isinstance(expiry_value, str):
            raise HTTPException(400, "expiry_date must be an ISO date")
        temperature_sensitive = strict_boolean(
            payload.get("temperature_sensitive", False),
            "temperature_sensitive",
        )

        b = models.Batch(
            medicine_id=medicine_id,
            facility_id=facility_id,
            batch_number=batch_number.strip(),
            quantity=quantity,
            safety_stock=safety_stock,
            daily_consumption=daily_consumption,
            expiry_date=date.fromisoformat(expiry_value),
            supplier=payload.get("supplier", "Unknown"),
            lead_days=lead_days,
            temperature_sensitive=temperature_sensitive,
            temp_min=temp_min,
            temp_max=temp_max
        )

        if not b.batch_number:
            raise HTTPException(
                400,
                "Batch number cannot be empty"
            )

        if b.temperature_sensitive and (
            b.temp_min is None or b.temp_max is None
        ):
            raise HTTPException(
                400,
                "Cold-chain batches require both temperature limits"
            )

        db.add(b)
        db.flush()

        audit(
            db,
            actor["username"],
            "BATCH_CREATED",
            "batch",
            b.id,
            b.batch_number
        )

        db.commit()
        db.refresh(b)

        return batch_dict(b)

    except HTTPException:
        db.rollback()
        raise

    except (KeyError, ValueError, TypeError) as e:
        db.rollback()
        raise HTTPException(
            400,
            f"Invalid batch data: {e}",
        ) from e

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            400,
            "Batch number already exists or referenced data is invalid",
        )


# --------------------------------------------------
# QR CODE
# --------------------------------------------------

@app.get("/api/batches/{bid}/qr")
def batch_qr(
    bid: int,
    db: Session = Depends(get_db)
):
    import qrcode

    b = db.get(models.Batch, bid)

    if not b:
        raise HTTPException(404, "Batch not found")

    batch_number = b.batch_number or f"batch-{b.id}"
    img = qrcode.make(
        f"MEDISUPPLY:BATCH:{batch_number}"
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="image/png",
        headers={
            "Content-Disposition": (
                "inline; filename=\""
                + re.sub(r"[^A-Za-z0-9._-]", "_", batch_number)
                + "-qr.png\""
            )
        }
    )


# --------------------------------------------------
# BARCODE
# --------------------------------------------------

@app.get("/api/batches/{bid}/barcode")
def batch_barcode(
    bid: int,
    db: Session = Depends(get_db)
):
    import barcode
    from barcode.writer import ImageWriter

    b = db.get(models.Batch, bid)

    if not b:
        raise HTTPException(404, "Batch not found")

    buf = io.BytesIO()

    barcode.get(
        "code128",
        b.batch_number,
        writer=ImageWriter()
    ).write(buf)

    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="image/png"
    )


# --------------------------------------------------
# BATCH SCANNING / MANUAL LOOKUP
# --------------------------------------------------

@app.get("/api/scan/{batch_number}")
def scan_batch(
    batch_number: str,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    b = db.query(models.Batch).filter_by(
        batch_number=batch_number
    ).first()

    if not b:
        raise HTTPException(404, "Batch not found")

    db.add(models.BatchScan(
        batch_id=b.id,
        method="MANUAL_LOOKUP",
        actor=actor["username"]
    ))

    db.commit()

    return {
        "scan_method": "MANUAL_LOOKUP",
        "batch": batch_dict(b),
        "message": (
            "Batch found by manual batch-number lookup; "
            "no camera scan occurred."
        )
    }


@app.get("/api/scans")
def scan_history(db: Session = Depends(get_db)):
    scans = (
        db.query(models.BatchScan)
        .order_by(models.BatchScan.created_at.desc())
        .limit(200)
        .all()
    )
    batch_ids = {scan.batch_id for scan in scans}
    batches_by_id = {}
    if batch_ids:
        batches_by_id = {
            batch.id: batch
            for batch in db.query(models.Batch)
            .filter(models.Batch.id.in_(batch_ids))
            .all()
        }

    result = []

    for s in scans:
        b = batches_by_id.get(s.batch_id)
        if not b:
            continue

        result.append({
            "id": s.id,
            "batch_id": s.batch_id,
            "batch_number": b.batch_number,
            "method": s.method,
            "actor": s.actor,
            "created_at": s.created_at.isoformat()
        })

    return result


# --------------------------------------------------
# DASHBOARD
# --------------------------------------------------

@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db)):
    bs = db.query(models.Batch).all()

    open_alerts = db.query(models.Alert).filter(
        models.Alert.state != "RESOLVED"
    ).count()

    critical = sum(
        stock_metrics(b)["risk"] == "CRITICAL"
        for b in bs
    )

    near = sum(
        days is not None and 0 <= days <= 30
        for days in (expiry_metrics(b)["days_to_expiry"] for b in bs)
    )

    return {
        "facilities": db.query(models.Facility).count(),
        "medicines": db.query(models.Medicine).count(),
        "total_units": sum(usable_batch_quantity(b) for b in bs),
        "critical_batches": critical,
        "near_expiry_batches": near,
        "pending_transfers": (
            db.query(models.Transfer)
            .filter_by(status="PENDING")
            .count()
        ),
        "open_alerts": open_alerts,
        "inventory_health": round(
            100 * (1 - critical / max(1, len(bs))),
            1
        )
    }


# --------------------------------------------------
# INTELLIGENCE
# --------------------------------------------------

@app.get("/api/intelligence")
def intelligence(db: Session = Depends(get_db)):
    bs = (
        db.query(models.Batch)
        .options(
            joinedload(models.Batch.medicine),
            joinedload(models.Batch.facility),
        )
        .all()
    )

    stock = []
    expiry = []
    procurement = []
    for batch in bs:
        stock_data = stock_metrics(batch)
        expiry_data = expiry_metrics(batch)
        batch_data = batch_dict(batch, stock_data, expiry_data)
        if stock_data["risk"] in ("CRITICAL", "HIGH"):
            stock.append({**batch_data, "type": "stockout"})
        if expiry_data["risk"] in ("EXPIRED", "CRITICAL", "HIGH"):
            expiry.append({**batch_data, "type": "expiry"})
        if stock_data["reorder_quantity"] > 0:
            procurement.append({
                **batch_data,
                "recommended_order": stock_data["reorder_quantity"],
            })

    return {
        "stockout_risks": stock,
        "expiry_risks": expiry,
        "redistribution": redistribution_opportunities(db),
        "procurement": procurement
    }


@app.get("/api/redistribution/smart")
def get_smart_redistribution(
    transport_days: int = Query(default=2, ge=0, le=90),
    expiry_buffer_days: int = Query(default=7, ge=0, le=365),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db)
):
    from .logic import smart_redistribution_plan
    return smart_redistribution_plan(
        db,
        transit_days=transport_days,
        expiry_buffer_days=expiry_buffer_days
    )[:limit]


@app.get("/api/forecast")
def get_inventory_forecast(
    facility_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db)
):
    from .logic import inventory_forecast
    return inventory_forecast(db, facility_id=facility_id)[:limit]


@app.get("/api/procurement/smart")
def get_smart_procurement(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db)
):
    from .logic import smart_procurement_plan
    return smart_procurement_plan(db)[:limit]


# --------------------------------------------------
# FEFO
# --------------------------------------------------

@app.get("/api/fefo/{facility_id}/{medicine_id}")
def fefo(
    facility_id: int,
    medicine_id: int,
    db: Session = Depends(get_db)
):
    rows = (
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

    return [batch_dict(b) for b in rows]


# --------------------------------------------------
# TRANSFER LIST
# --------------------------------------------------

@app.get("/api/transfers")
def transfers(db: Session = Depends(get_db)):
    all_transfers = (
        db.query(models.Transfer)
        .order_by(models.Transfer.created_at.desc())
        .all()
    )
    if not all_transfers:
        return []

    medicine_ids = {transfer.medicine_id for transfer in all_transfers}
    facility_ids = {
        facility_id
        for transfer in all_transfers
        for facility_id in (transfer.donor_id, transfer.recipient_id)
    }
    transfer_ids = {transfer.id for transfer in all_transfers}
    medicines_by_id = {
        medicine.id: medicine.name
        for medicine in db.query(models.Medicine)
        .filter(models.Medicine.id.in_(medicine_ids))
        .all()
    }
    facilities_by_id = {
        facility.id: facility.name
        for facility in db.query(models.Facility)
        .filter(models.Facility.id.in_(facility_ids))
        .all()
    }
    events_by_transfer = {}
    for event in (
        db.query(models.TransferEvent)
        .filter(models.TransferEvent.transfer_id.in_(transfer_ids))
        .order_by(models.TransferEvent.created_at.asc())
        .all()
    ):
        events_by_transfer.setdefault(event.transfer_id, []).append(event)

    return [
        {
            "id": t.id,
            "medicine": medicines_by_id.get(t.medicine_id),
            "batch_id": t.batch_id,
            "donor": facilities_by_id.get(t.donor_id),
            "recipient": facilities_by_id.get(t.recipient_id),
            "quantity": t.quantity,
            "status": t.status,
            "eta": t.eta.isoformat() if t.eta else None,
            "notes": t.notes,
            "events": [
                {
                    "status": e.status,
                    "note": e.note,
                    "at": e.created_at.isoformat()
                }
                for e in events_by_transfer.get(t.id, [])
            ]
        }
        for t in all_transfers
    ]


# --------------------------------------------------
# CREATE TRANSFER
# --------------------------------------------------

@app.post("/api/transfers")
def create_transfer(
    p: dict,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    require(
        actor,
        "ADMIN",
        "FACILITY_MANAGER",
        "INVENTORY_OFFICER"
    )

    try:
        batch_id = strict_integer(p.get("batch_id"), "batch_id")
        qty = strict_integer(p.get("quantity"), "quantity")
        recipient = strict_integer(p.get("recipient_id"), "recipient_id")
        transit = strict_integer(p.get("transport_days", 2), "transport_days")
        buffer = strict_integer(
            p.get("expiry_buffer_days", 7),
            "expiry_buffer_days",
        )

        b = db.get(models.Batch, batch_id)
        if not b:
            raise HTTPException(400, "Valid batch and positive quantity required")

        donor_raw = p.get("donor_id")
        donor_is_zero = (
            not isinstance(donor_raw, bool)
            and donor_raw == 0
        )
        donor = (
            b.facility_id
            if donor_raw is None or donor_raw == "" or donor_is_zero
            else strict_integer(donor_raw, "donor_id")
        )

        if qty <= 0:
            raise HTTPException(
                400,
                "Valid batch and positive quantity required"
            )

        locked_facilities = lock_facilities(db, (donor, recipient))
        if len(locked_facilities) != len(set((donor, recipient))):
            raise HTTPException(400, "Invalid donor or recipient facility")

        # Lock the donor batch and recipient facility rows before computing
        # stock and active reservations.
        b = (
            db.query(models.Batch)
            .filter_by(id=batch_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not b:
            raise HTTPException(400, "Valid batch and positive quantity required")

        if b.expiry_date is None:
            raise HTTPException(
                400,
                "Batch has no expiry date"
            )

        if donor == recipient or b.facility_id != donor:
            raise HTTPException(
                400,
                "Donor and recipient must differ; "
                "batch must belong to donor"
            )

        if transit < 0 or buffer < 0:
            raise HTTPException(
                400,
                "Transport days and expiry buffer cannot be negative"
            )

        if b.status != "AVAILABLE":
            raise HTTPException(
                400,
                "Only available batches can be transferred"
            )

        days_to_expiry = (
            b.expiry_date - date.today()
        ).days

        if days_to_expiry < 0 or days_to_expiry <= transit + buffer:
            raise HTTPException(
                400,
                "Batch may expire before safe delivery"
            )

        recipient_batches = (
            db.query(models.Batch)
            .filter_by(
                medicine_id=b.medicine_id,
                facility_id=recipient,
            )
            .order_by(models.Batch.id)
            .with_for_update()
            .all()
        )

        active_transfers = (
            db.query(models.Transfer)
            .filter(
                models.Transfer.status == "PENDING",
                models.Transfer.batch_id == b.id,
            )
            .all()
        )
        pending_outbound = sum(
            transfer.quantity for transfer in active_transfers
        )
        donor_safety = max(0, b.safety_stock or 0)
        donor_consumption = max(0, b.daily_consumption or 0)

        surplus = (
            usable_batch_quantity(b)
            - donor_safety
            - donor_consumption * transit
            - pending_outbound
        )

        if qty > surplus:
            raise HTTPException(
                400,
                f"Transfer exceeds safe donor surplus "
                f"({max(0, int(surplus))})"
            )

        recipient_need = sum(
            max(
                0,
                int(
                    max(0, batch.safety_stock or 0)
                    + max(0, batch.daily_consumption or 0) * (transit + 7)
                ) - usable_batch_quantity(batch)
            )
            for batch in recipient_batches
        )
        reserved_inbound = sum(
            transfer.quantity
            for transfer in db.query(models.Transfer)
            .filter(
                models.Transfer.status.in_(ACTIVE_TRANSFER_STATUSES),
                models.Transfer.recipient_id == recipient,
                models.Transfer.medicine_id == b.medicine_id,
            )
            .all()
        )
        need = max(0, recipient_need - reserved_inbound)

        if qty > need:
            raise HTTPException(
                400,
                f"Transfer exceeds recipient need ({need})"
            )

        duplicate = (
            db.query(models.Transfer)
            .filter(
                models.Transfer.batch_id == b.id,
                models.Transfer.recipient_id == recipient,
                models.Transfer.status.in_([
                    "PENDING",
                    "APPROVED",
                    "DISPATCHED",
                    "IN_TRANSIT"
                ])
            )
            .first()
        )

        if duplicate:
            raise HTTPException(
                409,
                "An active transfer already exists for this batch and recipient"
            )

        t = models.Transfer(
            medicine_id=b.medicine_id,
            batch_id=b.id,
            donor_id=donor,
            recipient_id=recipient,
            quantity=qty,
            eta=date.today() + timedelta(days=transit),
            notes=p.get("notes", "")
        )

        db.add(t)
        db.flush()

        db.add(models.TransferEvent(
            transfer_id=t.id,
            status="PENDING",
            note="Recommendation submitted"
        ))

        audit(
            db,
            actor["username"],
            "TRANSFER_CREATED",
            "transfer",
            t.id,
            f"{qty} units"
        )

        db.commit()

        return {
            "id": t.id,
            "status": t.status
        }

    except HTTPException:
        db.rollback()
        raise

    except (KeyError, ValueError, TypeError) as e:
        db.rollback()

        raise HTTPException(
            400,
            f"Invalid transfer data: {e}"
        )

    except Exception:
        db.rollback()
        raise


# --------------------------------------------------
# TRANSFER ACTIONS
# --------------------------------------------------

@app.post("/api/transfers/{tid}/action")
def transfer_action(
    tid: int,
    p: dict,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    require(actor, "ADMIN", "FACILITY_MANAGER")

    try:
        t = db.get(models.Transfer, tid)

        if not t:
            raise HTTPException(
                404,
                "Transfer not found"
            )

        locked_facilities = lock_facilities(
            db,
            (t.donor_id, t.recipient_id),
        )
        if len(locked_facilities) != len(set((t.donor_id, t.recipient_id))):
            raise HTTPException(409, "Transfer facility is unavailable")

        t = (
            db.query(models.Transfer)
            .filter_by(id=tid)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not t:
            raise HTTPException(404, "Transfer not found")

        action = str(p.get("action", "")).upper()

        allowed = {
            "APPROVE": ["PENDING"],
            "DISPATCH": ["APPROVED"],
            "IN_TRANSIT": ["DISPATCHED"],
            "DELIVER": ["IN_TRANSIT"],
            "REJECT": ["PENDING"],
            "CANCEL": ["PENDING", "APPROVED"]
        }

        if (
            action not in allowed
            or t.status not in allowed[action]
        ):
            raise HTTPException(
                409,
                "Invalid or repeated transfer transition"
            )

        b = (
            db.query(models.Batch)
            .filter_by(id=t.batch_id)
            .with_for_update()
            .populate_existing()
            .first()
        )

        if not b:
            raise HTTPException(
                409,
                "Original batch not found"
            )

        # APPROVE
        if action == "APPROVE":
            remaining_transit = (
                max(0, (t.eta - date.today()).days)
                if t.eta else 0
            )

            other_pending = sum(
                transfer.quantity
                for transfer in db.query(models.Transfer)
                .filter(
                    models.Transfer.id != t.id,
                    models.Transfer.status == "PENDING",
                    models.Transfer.batch_id == b.id,
                )
                .all()
            )
            safe_surplus = (
                usable_batch_quantity(b)
                - max(0, b.safety_stock or 0)
                - max(0, b.daily_consumption or 0) * remaining_transit
                - other_pending
            )

            if (
                b.status != "AVAILABLE"
                or t.quantity > safe_surplus
            ):
                raise HTTPException(
                    409,
                    "Batch no longer has sufficient safe stock"
                )

            b.quantity -= t.quantity

            t.approved_at = datetime.utcnow()
            t.status = "APPROVED"

        # DISPATCH
        elif action == "DISPATCH":
            t.status = "DISPATCHED"

        # IN TRANSIT
        elif action == "IN_TRANSIT":
            t.status = "IN_TRANSIT"

        # DELIVER
        elif action == "DELIVER":
            recipient_batch_number = (
                f"{b.batch_number}-R-{t.id}"
            )

            dest = db.query(models.Batch).filter_by(
                medicine_id=t.medicine_id,
                facility_id=t.recipient_id,
                batch_number=recipient_batch_number
            ).first()

            if dest:
                dest.quantity += t.quantity
            else:
                dest = models.Batch(
                    medicine_id=t.medicine_id,
                    facility_id=t.recipient_id,
                    batch_number=recipient_batch_number,
                    quantity=t.quantity,
                    safety_stock=0,
                    daily_consumption=b.daily_consumption,
                    expiry_date=b.expiry_date,
                    supplier=b.supplier,
                    lead_days=b.lead_days,
                    status="AVAILABLE",
                    temperature_sensitive=b.temperature_sensitive,
                    temp_min=b.temp_min,
                    temp_max=b.temp_max
                )

                db.add(dest)

            t.status = "DELIVERED"

        # REJECT
        elif action == "REJECT":
            t.status = "REJECTED"

        # CANCEL
        elif action == "CANCEL":
            # Stock was deducted only during APPROVE.
            # Restore it only when cancelling an APPROVED transfer.
            if t.status == "APPROVED":
                b.quantity += t.quantity

            t.status = "CANCELLED"

        db.add(models.TransferEvent(
            transfer_id=t.id,
            status=t.status,
            note=p.get("note", "")
        ))

        audit(
            db,
            actor["username"],
            "TRANSFER_" + t.status,
            "transfer",
            t.id,
            p.get("note", "")
        )

        db.commit()

        return {
            "id": t.id,
            "status": t.status
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        raise


# --------------------------------------------------
# ALERTS
# --------------------------------------------------

@app.get("/api/alerts")
def alerts(db: Session = Depends(get_db)):
    rows = (
        db.query(models.Alert)
        .order_by(models.Alert.created_at.desc())
        .all()
    )

    return [
        {
            "id": a.id,
            "kind": a.kind,
            "severity": a.severity,
            "message": a.message,
            "state": a.state,
            "created_at": a.created_at.isoformat()
        }
        for a in rows
    ]


@app.post("/api/alerts/{aid}/state")
def alert_state(
    aid: int,
    p: dict,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    require(
        actor,
        "ADMIN",
        "FACILITY_MANAGER",
        "PROCUREMENT_OFFICER",
        "INVENTORY_OFFICER"
    )

    a = db.get(models.Alert, aid)

    if not a:
        raise HTTPException(
            404,
            "Alert not found"
        )

    new_state = p.get("state")

    if new_state not in [
        "READ",
        "UNREAD",
        "RESOLVED"
    ]:
        raise HTTPException(
            400,
            "Invalid alert state"
        )

    try:
        a.state = new_state

        audit(
            db,
            actor["username"],
            "ALERT_STATE",
            "alert",
            aid,
            a.state
        )

        db.commit()

        return {
            "id": aid,
            "state": a.state
        }

    except Exception:
        db.rollback()
        raise


# --------------------------------------------------
# TEMPERATURE HISTORY
# --------------------------------------------------

@app.get("/api/temperature/{bid}")
def temperature_history(
    bid: int,
    db: Session = Depends(get_db)
):
    if not db.get(models.Batch, bid):
        raise HTTPException(
            404,
            "Batch not found"
        )

    rows = (
        db.query(models.TemperatureReading)
        .filter_by(batch_id=bid)
        .order_by(
            models.TemperatureReading.created_at.desc()
        )
        .all()
    )

    return [
        {
            "temperature": r.temperature,
            "simulated": r.simulated,
            "created_at": r.created_at.isoformat()
        }
        for r in rows
    ]


# --------------------------------------------------
# TEMPERATURE MONITORING
# --------------------------------------------------

@app.post("/api/temperature")
def temperature(
    p: dict,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    require(
        actor,
        "ADMIN",
        "FACILITY_MANAGER",
        "INVENTORY_OFFICER"
    )

    try:
        batch_id = strict_integer(p.get("batch_id"), "batch_id")
        temp = finite_number(p.get("temperature"), "temperature")

        b = db.get(models.Batch, batch_id)

        if not b or not b.temperature_sensitive:
            raise HTTPException(
                400,
                "Batch is not configured for cold-chain monitoring"
            )

        if b.temp_min is None or b.temp_max is None:
            raise HTTPException(
                400,
                "Cold-chain temperature limits are not configured"
            )

        db.add(models.TemperatureReading(
            batch_id=b.id,
            temperature=temp,
            simulated=True
        ))

        outside_range = (
            temp < b.temp_min
            or temp > b.temp_max
        )

        if outside_range:
            b.status = "HOLD"

            db.add(models.Alert(
                batch_id=b.id,
                facility_id=b.facility_id,
                kind="COLD_CHAIN",
                severity="CRITICAL",
                message=(
                    f"Simulated excursion: {temp}°C for "
                    f"{b.batch_number}; batch placed on HOLD"
                )
            ))

        audit(
            db,
            actor["username"],
            "SIMULATED_TEMPERATURE",
            "batch",
            b.id,
            f"{temp} C"
        )

        db.commit()

        return {
            "simulated": True,
            "batch_status": b.status,
            "temperature": temp,
            "within_range": not outside_range
        }

    except HTTPException:
        db.rollback()
        raise

    except (KeyError, ValueError, TypeError) as e:
        db.rollback()

        raise HTTPException(
            400,
            f"Invalid temperature data: {e}"
        )

    except Exception:
        db.rollback()
        raise


# --------------------------------------------------
# RELEASE BATCH
# --------------------------------------------------

@app.post("/api/batches/{bid}/release")
def release_batch(
    bid: int,
    p: dict,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    require(
        actor,
        "ADMIN",
        "FACILITY_MANAGER"
    )

    b = db.get(models.Batch, bid)

    if not b:
        raise HTTPException(
            404,
            "Batch not found"
        )

    inspection_note = p.get("inspection_note", "")

    if not isinstance(inspection_note, str) or not inspection_note.strip():
        raise HTTPException(
            400,
            "Inspection note required"
        )

    try:
        b.status = "AVAILABLE"

        audit(
            db,
            actor["username"],
            "BATCH_RELEASED",
            "batch",
            bid,
            inspection_note.strip()
        )

        db.commit()

        return {
            "status": b.status
        }

    except Exception:
        db.rollback()
        raise


# --------------------------------------------------
# WHAT-IF SIMULATION
# --------------------------------------------------

@app.post("/api/simulate")
def simulate(
    p: dict,
    db: Session = Depends(get_db)
):
    try:
        demand = finite_number(
            p.get("demand_change_pct", 0),
            "demand_change_pct",
        ) / 100
        delay = strict_integer(
            p.get("delay_days", 0),
            "delay_days",
        )
        reduction = finite_number(
            p.get("stock_reduction_pct", 0),
            "stock_reduction_pct",
        ) / 100

        if (
            demand <= -1
            or delay < 0
            or not 0 <= reduction <= 1
        ):
            raise HTTPException(
                400,
                "Invalid simulation parameters"
            )

        out = []

        for b in (
            db.query(models.Batch)
            .options(joinedload(models.Batch.medicine), joinedload(models.Batch.facility))
            .all()
        ):
            qty = max(
                0,
                b.quantity * (1 - reduction)
            )

            rate = b.daily_consumption * (1 + demand)

            days = (
                qty / rate
                if rate > 0
                else 999
            )

            out.append({
                "batch": b.batch_number,
                "medicine": b.medicine.name,
                "facility": b.facility.name,
                "projected_days": round(days, 1),
                "risk": (
                    "CRITICAL"
                    if days <= b.lead_days + delay
                    else "HIGH"
                    if days <= b.lead_days + 7 + delay
                    else "LOW"
                )
            })

        return {
            "simulation_only": True,
            "assumptions": {
                "demand_change_pct": demand * 100,
                "delay_days": delay,
                "stock_reduction_pct": reduction * 100
            },
            "results": out
        }

    except HTTPException:
        raise

    except (ValueError, TypeError) as e:
        raise HTTPException(
            400,
            f"Invalid simulation data: {e}"
        )


# --------------------------------------------------
# AUDIT LOGS
# --------------------------------------------------

@app.get("/api/audit")
def audit_logs(
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    require(actor, "ADMIN")
    rows = (
        db.query(models.AuditLog)
        .order_by(models.AuditLog.created_at.desc())
        .limit(200)
        .all()
    )

    return [
        {
            "id": x.id,
            "actor": x.actor,
            "action": x.action,
            "entity": x.entity,
            "entity_id": x.entity_id,
            "detail": x.detail,
            "created_at": x.created_at.isoformat()
        }
        for x in rows
    ]


# --------------------------------------------------
# DETERMINISTIC ASSISTANT
# --------------------------------------------------

@app.get("/api/assistant")
def assistant(
    question: str = Query(...),
    db: Session = Depends(get_db)
):
    d = dashboard(db)
    risks = intelligence(db)

    q = question.lower()

    if "run out" in q or "stockout" in q:
        answer = (
            f"There are {len(risks['stockout_risks'])} "
            "high/critical batch risks. Review the stockout "
            "table and prioritize batches with the fewest "
            "days remaining."
        )

    elif "expir" in q:
        answer = (
            f"There are {len(risks['expiry_risks'])} batches "
            "with expiry risk. Use FEFO and evaluate "
            "redistribution before expiry."
        )

    elif "surplus" in q or "redistribut" in q:
        answer = (
            f"The engine found {len(risks['redistribution'])} "
            "possible donor-recipient opportunities. Each must "
            "be reviewed and validated before approval."
        )

    elif "procure" in q:
        answer = (
            f"There are {len(risks['procurement'])} batches "
            "with a positive reorder recommendation. Quantities "
            "use safety stock plus lead-time demand."
        )

    else:
        answer = (
            f"Current network: {d['facilities']} facilities, "
            f"{d['medicines']} medicines, {d['total_units']} units, "
            f"{d['critical_batches']} critical batches, and "
            f"{d['near_expiry_batches']} near-expiry batches. "
            "Ask about stockouts, expiry, redistribution, "
            "or procurement."
        )

    return {
        "answer": answer,
        "grounded_in_live_database": True,
        "mode": "deterministic_fallback",
        "note": (
            "No LLM call was made. Configure a server-side "
            "Gemini integration to enable generative explanations."
        )
    }


# --------------------------------------------------
# PDF REPORTS
# --------------------------------------------------

@app.get("/api/reports/{kind}")
def report(
    kind: str,
    db: Session = Depends(get_db),
    actor=Depends(current_actor)
):
    if kind == "audit":
        require(actor, "ADMIN")
    else:
        require(actor, "ADMIN", "FACILITY_MANAGER", "PROCUREMENT_OFFICER", "INVENTORY_OFFICER")
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    allowed_reports = [
        "inventory",
        "stockouts",
        "expiry",
        "procurement",
        "transfers",
        "alerts",
        "audit"
    ]

    if kind not in allowed_reports:
        raise HTTPException(
            404,
            "Unknown report"
        )

    buf = io.BytesIO()

    c = canvas.Canvas(
        buf,
        pagesize=A4
    )

    c.setFont("Helvetica-Bold", 16)

    c.drawString(
        45,
        800,
        "MediSupply AI - " + kind.title() + " Report"
    )

    c.setFont("Helvetica", 9)

    c.drawString(
        45,
        780,
        "Synthetic demonstration data | Generated "
        + date.today().isoformat()
    )

    batch_rows = []
    if kind in {"inventory", "stockouts", "expiry"}:
        batch_rows = (
            db.query(models.Batch)
            .options(
                joinedload(models.Batch.medicine),
                joinedload(models.Batch.facility),
            )
            .all()
        )

    rows = []

    if kind == "inventory":
        rows = [
            (
                f"{b.batch_number} | {b.medicine.name} | "
                f"{b.facility.name} | Qty {b.quantity} | "
                f"Usable {usable_batch_quantity(b)} | "
                f"Exp {b.expiry_date}"
            )
            for b in batch_rows
        ]

    elif kind == "stockouts":
        for b in batch_rows:
            metrics = stock_metrics(b)
            if metrics["risk"] in ("CRITICAL", "HIGH", "MEDIUM"):
                rows.append(
                    f"{b.batch_number} | {b.medicine.name} | "
                    f"{b.facility.name} | "
                    f"{metrics['risk']} | "
                    f"{metrics['days_remaining']} days"
                )

    elif kind == "expiry":
        for b in batch_rows:
            metrics = expiry_metrics(b)
            if (
                metrics["days_to_expiry"] is None
                or metrics["days_to_expiry"] <= 60
            ):
                expiry_label = (
                    b.expiry_date.isoformat()
                    if b.expiry_date
                    else "UNKNOWN"
                )
                rows.append(
                    f"{b.batch_number} | {b.medicine.name} | "
                    f"{b.facility.name} | {metrics['risk']} | "
                    f"{expiry_label}"
                )

    elif kind == "procurement":
        rows = [
            f"{item['medicine_name']} | {item['facility_name']} | "
            f"Order {item['recommended_order']} | {item['urgency']} | "
            f"{item['reason']}"
            for item in smart_procurement_plan(db)
        ]

    elif kind == "transfers":
        rows = [
            (
                f"Transfer {t.id} | {t.status} | "
                f"Qty {t.quantity} | ETA {t.eta}"
            )
            for t in db.query(models.Transfer).all()
        ]

    elif kind == "alerts":
        rows = [
            (
                f"{a.severity} | {a.state} | {a.message}"
            )
            for a in db.query(models.Alert).all()
        ]

    elif kind == "audit":
        rows = [
            (
                f"{a.actor} | {a.action} | "
                f"{a.entity} #{a.entity_id} | {a.detail}"
            )
            for a in db.query(models.AuditLog).all()
        ]

    y = 760

    for line in rows:
        if y < 55:
            c.showPage()
            c.setFont("Helvetica", 9)
            y = 800

        c.drawString(
            45,
            y,
            line[:115]
        )

        y -= 13

    c.save()
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="application/pdf",
        headers={
            "Content-Disposition":
                f"attachment; filename=medisupply-{kind}.pdf"
        }
    )

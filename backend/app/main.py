
from datetime import date, timedelta, datetime
import io
import os
import math

from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, joinedload

from .database import Base, engine, get_db
from . import models
from .logic import (
    stock_metrics,
    expiry_metrics,
    redistribution_opportunities,
    audit
)
from .seed import seed
from .security import current_actor, require


app = FastAPI(
    title="MediSupply AI API",
    version="1.1.0",
    description="Synthetic-data medicine supply intelligence demo"
)


FRONTEND_ORIGINS = os.getenv(
    "FRONTEND_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in FRONTEND_ORIGINS.split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "X-Demo-User", "X-Demo-Role"]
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

def batch_dict(b):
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
        "expiry_date": b.expiry_date.isoformat(),
        "supplier": b.supplier,
        "lead_days": b.lead_days,
        "status": b.status,
        "temperature_sensitive": b.temperature_sensitive,
        "stock": stock_metrics(b),
        "expiry": expiry_metrics(b)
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
    q = db.query(models.Batch)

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
        medicine_id = int(payload["medicine_id"])
        facility_id = int(payload["facility_id"])

        quantity = int(payload["quantity"])
        safety_stock = int(payload.get("safety_stock", 0))
        daily_consumption = float(
            payload.get("daily_consumption", 1)
        )
        lead_days = int(payload.get("lead_days", 7))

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
            temp_min = float(temp_min)
            temp_max = float(temp_max)

            if temp_min >= temp_max:
                raise HTTPException(
                    400,
                    "Minimum temperature must be below maximum temperature"
                )

        b = models.Batch(
            medicine_id=medicine_id,
            facility_id=facility_id,
            batch_number=str(payload["batch_number"]).strip(),
            quantity=quantity,
            safety_stock=safety_stock,
            daily_consumption=daily_consumption,
            expiry_date=date.fromisoformat(payload["expiry_date"]),
            supplier=payload.get("supplier", "Unknown"),
            lead_days=lead_days,
            temperature_sensitive=bool(
                payload.get("temperature_sensitive", False)
            ),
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

    except Exception as e:
        db.rollback()

        raise HTTPException(
            400,
            f"Invalid batch data or duplicate batch number: {e}"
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

    img = qrcode.make(
        f"MEDISUPPLY:BATCH:{b.batch_number}"
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="image/png",
        headers={
            "Content-Disposition":
                f"inline; filename={b.batch_number}-qr.png"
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

    result = []

    for s in scans:
        b = db.get(models.Batch, s.batch_id)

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
        expiry_metrics(b)["days_to_expiry"] <= 30
        for b in bs
    )

    return {
        "facilities": db.query(models.Facility).count(),
        "medicines": db.query(models.Medicine).count(),
        "total_units": sum(b.quantity for b in bs),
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
    bs = db.query(models.Batch).all()

    stock = [
        {**batch_dict(b), "type": "stockout"}
        for b in bs
        if stock_metrics(b)["risk"] in ("CRITICAL", "HIGH")
    ]

    expiry = [
        {**batch_dict(b), "type": "expiry"}
        for b in bs
        if expiry_metrics(b)["risk"] in (
            "EXPIRED",
            "CRITICAL",
            "HIGH"
        )
    ]

    procurement = [
        {
            **batch_dict(b),
            "recommended_order": stock_metrics(b)["reorder_quantity"]
        }
        for b in bs
        if stock_metrics(b)["reorder_quantity"] > 0
    ]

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
    out = []

    all_transfers = (
        db.query(models.Transfer)
        .order_by(models.Transfer.created_at.desc())
        .all()
    )

    for t in all_transfers:
        medicine = db.get(models.Medicine, t.medicine_id)
        donor = db.get(models.Facility, t.donor_id)
        recipient = db.get(models.Facility, t.recipient_id)

        events = (
            db.query(models.TransferEvent)
            .filter_by(transfer_id=t.id)
            .order_by(models.TransferEvent.created_at.asc())
            .all()
        )

        out.append({
            "id": t.id,
            "medicine": medicine.name if medicine else None,
            "batch_id": t.batch_id,
            "donor": donor.name if donor else None,
            "recipient": recipient.name if recipient else None,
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
                for e in events
            ]
        })

    return out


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
        b = db.get(models.Batch, int(p["batch_id"]))

        qty = int(p["quantity"])
        donor_raw = p.get("donor_id")
        donor = int(donor_raw) if donor_raw not in (None, "", 0) else (b.facility_id if b else 0)
        recipient = int(p["recipient_id"])

        transit = int(p.get("transport_days", 2))
        buffer = int(p.get("expiry_buffer_days", 7))

        if not b or qty <= 0:
            raise HTTPException(
                400,
                "Valid batch and positive quantity required"
            )

        if b.expiry_date is None:
            raise HTTPException(
                400,
                "Batch has no expiry date"
            )

        if not db.get(models.Facility, donor):
            raise HTTPException(
                400,
                "Invalid donor facility"
            )

        if not db.get(models.Facility, recipient):
            raise HTTPException(
                400,
                "Invalid recipient facility"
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

        if days_to_expiry <= transit + buffer:
            raise HTTPException(
                400,
                "Batch may expire before safe delivery"
            )

        surplus = (
            b.quantity
            - b.safety_stock
            - b.daily_consumption * transit
        )

        if qty > surplus:
            raise HTTPException(
                400,
                f"Transfer exceeds safe donor surplus "
                f"({max(0, int(surplus))})"
            )

        recipient_batches = (
            db.query(models.Batch)
            .filter_by(
                medicine_id=b.medicine_id,
                facility_id=recipient,
                status="AVAILABLE"
            )
            .all()
        )

        # Calculate shortage per batch independently.
        # A surplus in one batch must not cancel another
        # batch's shortage.
        need = sum(
            max(
                0,
                int(
                    x.safety_stock
                    + x.daily_consumption * (transit + 7)
                    - x.quantity
                )
            )
            for x in recipient_batches
        )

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

        b = db.get(models.Batch, t.batch_id)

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

            safe_surplus = (
                b.quantity
                - b.safety_stock
                - b.daily_consumption * remaining_transit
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
        batch_id = int(p["batch_id"])
        temp = float(p["temperature"])

        if not math.isfinite(temp):
            raise HTTPException(
                400,
                "Temperature must be a finite number"
            )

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
        demand = float(
            p.get("demand_change_pct", 0)
        ) / 100

        delay = int(
            p.get("delay_days", 0)
        )

        reduction = float(
            p.get("stock_reduction_pct", 0)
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

    rows = []

    if kind == "inventory":
        rows = [
            (
                f"{b.batch_number} | {b.medicine.name} | "
                f"{b.facility.name} | Qty {b.quantity} | "
                f"Exp {b.expiry_date}"
            )
            for b in db.query(models.Batch).all()
        ]

    elif kind == "stockouts":
        rows = [
            (
                f"{b.batch_number} | {b.medicine.name} | "
                f"{b.facility.name} | "
                f"{stock_metrics(b)['risk']} | "
                f"{stock_metrics(b)['days_remaining']} days"
            )
            for b in db.query(models.Batch).all()
            if stock_metrics(b)["risk"] in (
                "CRITICAL",
                "HIGH",
                "MEDIUM"
            )
        ]

    elif kind == "expiry":
        rows = [
            (
                f"{b.batch_number} | {b.medicine.name} | "
                f"{b.facility.name} | "
                f"{expiry_metrics(b)['risk']} | "
                f"{b.expiry_date}"
            )
            for b in db.query(models.Batch).all()
            if expiry_metrics(b)["days_to_expiry"] <= 60
        ]

    elif kind == "procurement":
        rows = [
            (
                f"{b.batch_number} | {b.medicine.name} | "
                f"{b.facility.name} | "
                f"Order {stock_metrics(b)['reorder_quantity']}"
            )
            for b in db.query(models.Batch).all()
            if stock_metrics(b)["reorder_quantity"] > 0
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

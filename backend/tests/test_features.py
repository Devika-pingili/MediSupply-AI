import base64
from datetime import date, timedelta
import re
import zlib
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app import models
from app.logic import (
    inventory_forecast,
    redistribution_opportunities,
    smart_procurement_plan,
    smart_redistribution_plan,
)
from app.main import (
    create_batch,
    create_transfer,
    dashboard,
    batch_qr,
    parse_frontend_origins,
    report,
    scan_history,
    simulate,
    temperature,
    transfer_action,
)


def pdf_content_stream(response):
    encoded = re.search(
        rb"stream\r?\n(.*?)\r?endstream",
        response.content,
        re.DOTALL,
    ).group(1)
    return zlib.decompress(base64.a85decode(encoded[:-2]))


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    session = Session()
    try:
        f1 = models.Facility(id=1, name="Central Hub", region="North", latitude=0.0, longitude=0.0)
        f2 = models.Facility(id=2, name="Rural Clinic", region="South", latitude=1.0, longitude=1.0)
        m1 = models.Medicine(id=1, name="Amoxicillin", category="Antibiotic", unit="units")
        session.add_all([f1, f2, m1])
        session.flush()

        # Donor batch with surplus
        b1 = models.Batch(
            id=1,
            medicine_id=1,
            facility_id=1,
            batch_number="AMX-001",
            quantity=200,
            safety_stock=20,
            daily_consumption=5,
            expiry_date=date.today() + timedelta(days=90),
            lead_days=7,
            status="AVAILABLE",
        )
        # Recipient batch with shortage
        b2 = models.Batch(
            id=2,
            medicine_id=1,
            facility_id=2,
            batch_number="AMX-002",
            quantity=5,
            safety_stock=20,
            daily_consumption=5,
            expiry_date=date.today() + timedelta(days=90),
            lead_days=7,
            status="AVAILABLE",
        )
        session.add_all([b1, b2])
        session.commit()
        yield session
    finally:
        session.close()


def test_transfer_validation_and_duplicate_prevention(db):
    actor = {"username": "tester", "role": "ADMIN"}

    # Same donor and recipient
    with pytest.raises(HTTPException) as exc:
        create_transfer({"batch_id": 1, "donor_id": 1, "recipient_id": 1, "quantity": 10}, db=db, actor=actor)
    assert exc.value.status_code == 400

    # Insufficient donor surplus (200 - 20 - 5*2 = 170)
    with pytest.raises(HTTPException) as exc:
        create_transfer({"batch_id": 1, "donor_id": 1, "recipient_id": 2, "quantity": 180}, db=db, actor=actor)
    assert exc.value.status_code == 400

    # Insufficient recipient need (20 + 5*9 - 5 = 60)
    with pytest.raises(HTTPException) as exc:
        create_transfer({"batch_id": 1, "donor_id": 1, "recipient_id": 2, "quantity": 80}, db=db, actor=actor)
    assert exc.value.status_code == 400

    # Valid transfer with omitted donor_id (auto-identified from batch.facility_id)
    res = create_transfer({"batch_id": 1, "recipient_id": 2, "quantity": 30}, db=db, actor=actor)
    assert res["status"] == "PENDING"

    # Duplicate active transfer prevented
    with pytest.raises(HTTPException) as exc:
        create_transfer({"batch_id": 1, "recipient_id": 2, "quantity": 10}, db=db, actor=actor)
    assert exc.value.status_code == 409


def test_transfer_expiry_safety(db):
    actor = {"username": "tester", "role": "ADMIN"}
    b = db.get(models.Batch, 1)
    b.expiry_date = date.today() + timedelta(days=3)
    db.commit()

    with pytest.raises(HTTPException) as exc:
        create_transfer({"batch_id": 1, "recipient_id": 2, "quantity": 10, "transport_days": 2, "expiry_buffer_days": 7}, db=db, actor=actor)
    assert exc.value.status_code == 400


def test_cors_origins_require_explicit_values():
    assert parse_frontend_origins(
        "https://demo.example, http://localhost:5173"
    ) == ["https://demo.example", "http://localhost:5173"]
    with pytest.raises(ValueError, match="explicit origins"):
        parse_frontend_origins("*")


def test_qr_download_filename_sanitizes_untrusted_batch_number(db):
    batch = db.get(models.Batch, 1)
    batch.batch_number = "AMX\r\nX-Injected: yes"
    db.commit()

    response = batch_qr(1, db=db)

    assert response.headers["content-disposition"] == (
        'inline; filename="AMX__X-Injected__yes-qr.png"'
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("medicine_id", 1.5),
        ("facility_id", True),
        ("quantity", 10.5),
        ("safety_stock", True),
        ("lead_days", 1.5),
        ("daily_consumption", "inf"),
        ("temperature_sensitive", "false"),
    ],
)
def test_batch_creation_rejects_invalid_numeric_and_boolean_values(db, field, value):
    payload = {
        "medicine_id": 1,
        "facility_id": 1,
        "batch_number": "AMX-NEW",
        "quantity": 10,
        "safety_stock": 0,
        "daily_consumption": 1,
        "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
        "lead_days": 7,
    }
    payload[field] = value

    with pytest.raises(HTTPException) as exc:
        create_batch(
            payload,
            db=db,
            actor={"username": "tester", "role": "ADMIN"},
        )

    assert exc.value.status_code == 400
    assert field in exc.value.detail


def test_duplicate_batch_creation_preserves_bad_request_status(db):
    with pytest.raises(HTTPException) as exc:
        create_batch(
            {
                "medicine_id": 1,
                "facility_id": 1,
                "batch_number": "AMX-001",
                "quantity": 10,
                "expiry_date": (date.today() + timedelta(days=90)).isoformat(),
            },
            db=db,
            actor={"username": "tester", "role": "ADMIN"},
        )
    assert exc.value.status_code == 400


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("batch_id", 1.5),
        ("batch_id", True),
        ("recipient_id", 2.5),
        ("recipient_id", True),
        ("donor_id", 1.5),
        ("donor_id", True),
        ("quantity", 10.5),
        ("quantity", True),
        ("transport_days", 2.5),
        ("transport_days", True),
        ("expiry_buffer_days", 7.5),
        ("expiry_buffer_days", True),
    ],
)
def test_transfer_rejects_fractional_and_boolean_integer_fields(db, field, value):
    payload = {
        "batch_id": 1,
        "donor_id": 1,
        "recipient_id": 2,
        "quantity": 10,
        "transport_days": 2,
        "expiry_buffer_days": 7,
    }
    payload[field] = value

    with pytest.raises(HTTPException) as exc:
        create_transfer(payload, db=db, actor={"username": "tester", "role": "ADMIN"})

    assert exc.value.status_code == 400
    assert field in exc.value.detail


def test_transfer_reservations_with_no_usable_recipient_stock(db):
    db.get(models.Batch, 2).expiry_date = date.today() - timedelta(days=1)
    db.add_all([
        models.Batch(
            id=10,
            medicine_id=1,
            facility_id=2,
            batch_number="AMX-UNDATED",
            quantity=500,
            safety_stock=20,
            daily_consumption=5,
            expiry_date=None,
            lead_days=7,
            status="AVAILABLE",
        ),
        models.Batch(
            id=11,
            medicine_id=1,
            facility_id=2,
            batch_number="AMX-ZERO",
            quantity=0,
            safety_stock=0,
            daily_consumption=0,
            expiry_date=date.today() + timedelta(days=90),
            lead_days=7,
            status="AVAILABLE",
        ),
        models.Facility(id=3, name="Second Donor", region="East", latitude=2.0, longitude=2.0),
        models.Batch(
            id=12,
            medicine_id=1,
            facility_id=3,
            batch_number="AMX-003",
            quantity=200,
            safety_stock=20,
            daily_consumption=5,
            expiry_date=date.today() + timedelta(days=90),
            lead_days=7,
            status="AVAILABLE",
        ),
    ])
    db.commit()
    actor = {"username": "tester", "role": "ADMIN"}

    result = create_transfer(
        {"batch_id": 1, "recipient_id": 2, "quantity": 130},
        db=db,
        actor=actor,
    )
    assert result["status"] == "PENDING"

    # A different donor cannot reserve the same remaining recipient shortage.
    with pytest.raises(HTTPException) as exc:
        create_transfer(
            {"batch_id": 12, "recipient_id": 2, "quantity": 10},
            db=db,
            actor=actor,
        )
    assert exc.value.status_code == 400
    assert "recipient need" in exc.value.detail.lower()


def test_transfer_approval_deducts_donor_stock_once_per_reserved_transfer(db):
    db.add(models.Facility(id=3, name="Second Clinic", region="East", latitude=2.0, longitude=2.0))
    db.add(models.Batch(
        id=3,
        medicine_id=1,
        facility_id=3,
        batch_number="AMX-003",
        quantity=5,
        safety_stock=20,
        daily_consumption=5,
        expiry_date=date.today() + timedelta(days=90),
        lead_days=7,
        status="AVAILABLE",
    ))
    db.commit()
    actor = {"username": "tester", "role": "ADMIN"}

    first = create_transfer(
        {"batch_id": 1, "recipient_id": 2, "quantity": 30},
        db=db,
        actor=actor,
    )
    second = create_transfer(
        {"batch_id": 1, "recipient_id": 3, "quantity": 30},
        db=db,
        actor=actor,
    )

    transfer_action(first["id"], {"action": "APPROVE"}, db=db, actor=actor)
    transfer_action(second["id"], {"action": "APPROVE"}, db=db, actor=actor)

    assert db.get(models.Batch, 1).quantity == 140
    assert db.get(models.Transfer, first["id"]).status == "APPROVED"
    assert db.get(models.Transfer, second["id"]).status == "APPROVED"


def test_transfer_validation_handles_nullable_stock_parameters(db):
    donor = db.get(models.Batch, 1)
    recipient = db.get(models.Batch, 2)
    donor.safety_stock = None
    donor.daily_consumption = None
    recipient.quantity = 0
    recipient.daily_consumption = None
    db.commit()
    actor = {"username": "tester", "role": "ADMIN"}

    transfer = create_transfer(
        {"batch_id": 1, "recipient_id": 2, "quantity": 10},
        db=db,
        actor=actor,
    )
    result = transfer_action(
        transfer["id"],
        {"action": "APPROVE"},
        db=db,
        actor=actor,
    )

    assert result["status"] == "APPROVED"
    assert db.get(models.Batch, 1).quantity == 190


def test_transfer_can_replenish_recipient_with_only_unavailable_stock(db):
    db.get(models.Batch, 2).status = "HOLD"
    db.commit()

    transfer = create_transfer(
        {"batch_id": 1, "recipient_id": 2, "quantity": 10},
        db=db,
        actor={"username": "tester", "role": "ADMIN"},
    )

    assert transfer["status"] == "PENDING"


def test_dashboard_excludes_expired_and_undated_inventory(db):
    db.add_all([
        models.Batch(
            id=10,
            medicine_id=1,
            facility_id=1,
            batch_number="AMX-EXP",
            quantity=500,
            safety_stock=0,
            daily_consumption=0,
            expiry_date=date.today() - timedelta(days=1),
            lead_days=7,
            status="AVAILABLE",
        ),
        models.Batch(
            id=11,
            medicine_id=1,
            facility_id=1,
            batch_number="AMX-UNDATED",
            quantity=500,
            safety_stock=0,
            daily_consumption=0,
            expiry_date=None,
            lead_days=7,
            status="AVAILABLE",
        ),
    ])
    db.commit()

    metrics = dashboard(db=db)

    assert metrics["total_units"] == 205
    assert metrics["near_expiry_batches"] == 0


def test_scan_history_preserves_results_after_batch_prefetch(db):
    db.add_all([
        models.BatchScan(batch_id=1, method="QR", actor="tester"),
        models.BatchScan(batch_id=2, method="BARCODE", actor="tester"),
    ])
    db.commit()

    select_count = 0

    def count_selects(connection, cursor, statement, parameters, context, executemany):
        nonlocal select_count
        if statement.lstrip().upper().startswith("SELECT"):
            select_count += 1

    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", count_selects)
    try:
        rows = scan_history(db=db)
    finally:
        event.remove(bind, "before_cursor_execute", count_selects)

    assert len(rows) == 2
    assert {row["batch_number"] for row in rows} == {"AMX-001", "AMX-002"}
    assert select_count == 2


@pytest.mark.parametrize("delay", [1.5, True])
def test_simulation_rejects_fractional_and_boolean_delay_days(db, delay):
    with pytest.raises(HTTPException) as exc:
        simulate({"delay_days": delay}, db=db)
    assert exc.value.status_code == 400
    assert "delay_days" in exc.value.detail


def test_inventory_forecast_calculations(db):
    rows = inventory_forecast(db)
    assert len(rows) == 2
    # Most critical first (b2 has qty=5, daily=5 -> 1 day remaining)
    assert rows[0]["batch_id"] == 2
    assert rows[0]["critical"] is True
    assert rows[0]["projected_7d"] == 0
    assert rows[0]["is_estimate"] is True

    # b1 has qty=200, daily=5 -> 7d=165, 14d=130, 30d=50
    b1_row = next(r for r in rows if r["batch_id"] == 1)
    assert b1_row["projected_7d"] == 165
    assert b1_row["projected_14d"] == 130
    assert b1_row["projected_30d"] == 50


def test_forecast_keeps_unusable_stock_visible_as_zero(db):
    db.add_all([
        models.Batch(
            id=3,
            medicine_id=1,
            facility_id=2,
            batch_number="AMX-EXPIRED",
            quantity=50,
            safety_stock=10,
            daily_consumption=2,
            expiry_date=date.today() - timedelta(days=1),
            status="AVAILABLE",
        ),
        models.Batch(
            id=4,
            medicine_id=1,
            facility_id=2,
            batch_number="AMX-UNDATED",
            quantity=30,
            safety_stock=10,
            daily_consumption=2,
            expiry_date=None,
            status="AVAILABLE",
        ),
    ])
    db.get(models.Batch, 2).status = "HOLD"
    db.commit()

    rows = {row["batch_id"]: row for row in inventory_forecast(db)}

    for batch_id in (2, 3, 4):
        assert rows[batch_id]["current_quantity"] == 0
        assert rows[batch_id]["critical"] is True


def test_forecast_handles_missing_consumption_history(db):
    batch = db.get(models.Batch, 1)
    batch.quantity = 0
    batch.daily_consumption = None
    db.commit()

    forecast = next(
        row for row in inventory_forecast(db)
        if row["batch_id"] == 1
    )

    assert forecast["current_quantity"] == 0
    assert forecast["daily_consumption"] == 0
    assert forecast["days_remaining"] is None
    assert forecast["stockout_date"] is None
    assert forecast["critical"] is True


@pytest.mark.parametrize("quantity", [0, -5])
def test_nonpositive_stock_remains_visible_to_forecast_and_redistribution(db, quantity):
    db.add(models.Batch(
        id=3,
        medicine_id=1,
        facility_id=2,
        batch_number="AMX-ZERO",
        quantity=quantity,
        safety_stock=20,
        daily_consumption=5,
        expiry_date=date.today() + timedelta(days=90),
        lead_days=7,
        status="AVAILABLE",
    ))
    db.commit()

    forecast = inventory_forecast(db)
    zero_row = next(row for row in forecast if row["batch_id"] == 3)
    assert zero_row["current_quantity"] == 0
    assert zero_row["critical"] is True

    plan = smart_redistribution_plan(db)
    recipient_plan = next(
        item for item in plan
        if item["medicine_id"] == 1 and item["recipient_id"] == 2
    )
    assert recipient_plan["suggested_quantity"] == 125


def test_expiry_report_handles_batches_without_expiry_date(db):
    db.add(models.Batch(
        id=3,
        medicine_id=1,
        facility_id=2,
        batch_number="AMX-UNDATED",
        quantity=50,
        safety_stock=10,
        daily_consumption=2,
        expiry_date=None,
        lead_days=7,
        status="AVAILABLE",
    ))
    db.commit()

    select_count = 0

    def count_selects(connection, cursor, statement, parameters, context, executemany):
        nonlocal select_count
        if statement.lstrip().upper().startswith("SELECT"):
            select_count += 1

    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", count_selects)
    try:
        response = report(
            "expiry",
            db=db,
            actor={"username": "tester", "role": "ADMIN"},
        )
    finally:
        event.remove(bind, "before_cursor_execute", count_selects)

    assert response.media_type == "application/pdf"
    assert select_count == 1


def test_smart_procurement_and_redistribution(db):
    redist = smart_redistribution_plan(db)
    assert len(redist) == 1
    assert redist[0]["medicine_name"] == "Amoxicillin"
    assert redist[0]["donor_name"] == "Central Hub"
    assert redist[0]["recipient_name"] == "Rural Clinic"
    assert redist[0]["suggested_quantity"] == 60

    proc = smart_procurement_plan(db)
    assert len(proc) == 1
    assert proc[0]["facility_id"] == 2
    assert proc[0]["urgency"] == "CRITICAL"
    # gross = 20 + 5*(7+14) - 5 = 120; redist = 60 -> net = 60
    assert proc[0]["gross_order"] == 120
    assert proc[0]["redistribution_available"] == 60
    assert proc[0]["recommended_order"] == 60
    assert "safety stock" in proc[0]["reason"].lower()


def test_unavailable_batches_still_create_recipient_need(db):
    db.get(models.Batch, 2).status = "HOLD"
    db.commit()

    legacy_plan = redistribution_opportunities(db)
    smart_plan = smart_redistribution_plan(db)
    procurement = smart_procurement_plan(db)

    assert any(item["recipient_id"] == 2 for item in legacy_plan)
    assert any(item["recipient_id"] == 2 for item in smart_plan)
    recipient_order = next(
        item for item in procurement
        if item["facility_id"] == 2 and item["medicine_id"] == 1
    )
    assert recipient_order["current_quantity"] == 0
    assert recipient_order["gross_order"] == 125
    assert recipient_order["redistribution_available"] == 65
    assert recipient_order["recommended_order"] == 60
    assert "excluded 5 unavailable units" in recipient_order["reason"].lower()


def test_pending_outbound_reservations_reduce_recommendable_donor_stock(db):
    db.add(models.Facility(id=3, name="Third Clinic", region="East"))
    db.add(models.Transfer(
        medicine_id=1,
        batch_id=1,
        donor_id=1,
        recipient_id=3,
        quantity=170,
        status="PENDING",
        eta=date.today() + timedelta(days=2),
    ))
    db.commit()

    assert smart_redistribution_plan(db) == []
    assert redistribution_opportunities(db) == []
    recipient_order = next(
        item for item in smart_procurement_plan(db)
        if item["facility_id"] == 2 and item["medicine_id"] == 1
    )
    assert recipient_order["recommended_order"] == recipient_order["gross_order"]


def test_active_inbound_transfers_reduce_procurement_recommendation(db):
    db.add(models.Transfer(
        medicine_id=1,
        batch_id=1,
        donor_id=1,
        recipient_id=2,
        quantity=30,
        status="PENDING",
        eta=date.today() + timedelta(days=2),
    ))
    db.commit()

    recipient_order = next(
        item for item in smart_procurement_plan(db)
        if item["facility_id"] == 2 and item["medicine_id"] == 1
    )

    assert recipient_order["inbound_reserved"] == 30
    assert recipient_order["recommended_order"] == 90


def test_reports_use_usable_stock_and_procurement_recommendations(db):
    from fastapi.testclient import TestClient
    from app.database import get_db
    from app.main import app

    db.get(models.Batch, 2).status = "HOLD"
    db.add(models.Transfer(
        medicine_id=1,
        batch_id=1,
        donor_id=1,
        recipient_id=2,
        quantity=30,
        status="PENDING",
        eta=date.today() + timedelta(days=2),
    ))
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        headers = {"X-Demo-User": "tester", "X-Demo-Role": "ADMIN"}
        inventory_report = client.get(
            "/api/reports/inventory",
            headers=headers,
        )
        procurement_report = client.get(
            "/api/reports/procurement",
            headers=headers,
        )
    finally:
        app.dependency_overrides.clear()

    assert inventory_report.status_code == 200
    assert b"Qty 5 | Usable 0" in pdf_content_stream(inventory_report)
    assert procurement_report.status_code == 200
    procurement_text = pdf_content_stream(procurement_report)
    assert b"Order 95" in procurement_text
    assert b"Order 50" not in procurement_text


def test_procurement_deduplication_and_expiry(db):
    # Add a second batch of Amoxicillin at Rural Clinic (facility 2) that is already expired
    b_exp = models.Batch(
        id=3,
        medicine_id=1,
        facility_id=2,
        batch_number="AMX-EXP",
        quantity=500,
        safety_stock=0,
        daily_consumption=0,
        expiry_date=date.today() - timedelta(days=1),
        lead_days=7,
        status="AVAILABLE",
    )
    db.add(b_exp)
    db.commit()

    proc = smart_procurement_plan(db)
    # Still only 1 aggregated recommendation for (facility 2, medicine 1), and expired 500 units excluded
    f2_items = [p for p in proc if p["facility_id"] == 2 and p["medicine_id"] == 1]
    assert len(f2_items) == 1
    assert f2_items[0]["current_quantity"] == 5
    assert "excluded 500 expired" in f2_items[0]["reason"].lower()


def test_role_authorization_and_negative_bounds(db):
    from app.security import require
    # Unauthorized role blocked
    with pytest.raises(HTTPException) as exc:
        require({"username": "viewer", "role": "PROCUREMENT_OFFICER"}, "ADMIN", "FACILITY_MANAGER")
    assert exc.value.status_code == 403

    # Negative transport_days rejected
    actor = {"username": "tester", "role": "ADMIN"}
    with pytest.raises(HTTPException) as exc:
        create_transfer({"batch_id": 1, "recipient_id": 2, "quantity": 10, "transport_days": -1}, db=db, actor=actor)
    assert exc.value.status_code == 400


def test_security_actor_audit_and_reports(db):
    from fastapi.testclient import TestClient
    from app.database import get_db
    from app.main import app

    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)

        preflight = client.options(
            "/api/batches/1",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PATCH",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        assert preflight.status_code == 200
        assert "PATCH" in preflight.headers["access-control-allow-methods"]

        # Missing identity headers default to INVENTORY_OFFICER, not ADMIN (blocked from /api/audit)
        assert client.get("/api/audit").status_code == 403

        # Invalid role rejected
        assert client.get("/api/audit", headers={"X-Demo-User": "alice", "X-Demo-Role": "SUPERUSER"}).status_code == 403

        # Empty / whitespace username rejected
        assert client.get("/api/audit", headers={"X-Demo-User": "   ", "X-Demo-Role": "ADMIN"}).status_code == 400

        # Non-admin cannot access audit logs
        assert client.get("/api/audit", headers={"X-Demo-User": "u1", "X-Demo-Role": "FACILITY_MANAGER"}).status_code == 403

        # Admin can access audit logs
        assert client.get("/api/audit", headers={"X-Demo-User": "adm", "X-Demo-Role": "ADMIN"}).status_code == 200

        # Non-admin cannot download audit PDF
        assert client.get("/api/reports/audit", headers={"X-Demo-User": "u1", "X-Demo-Role": "INVENTORY_OFFICER"}).status_code == 403

        # Authorized user can download ordinary operational report
        r_inv = client.get("/api/reports/inventory", headers={"X-Demo-User": "u1", "X-Demo-Role": "INVENTORY_OFFICER"})
        assert r_inv.status_code == 200
        assert r_inv.headers["content-type"] == "application/pdf"

        # Unknown report kind returns 404
        assert client.get("/api/reports/unknown_kind", headers={"X-Demo-User": "adm", "X-Demo-Role": "ADMIN"}).status_code == 404
    finally:
        app.dependency_overrides.clear()


def test_empty_database_edge_cases():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine)
    empty_db = Session()
    try:
        assert inventory_forecast(empty_db) == []
        assert smart_redistribution_plan(empty_db) == []
        assert smart_procurement_plan(empty_db) == []
    finally:
        empty_db.close()


@pytest.mark.parametrize("invalid_temp", ["nan", "inf", "-inf"])
def test_temperature_rejects_non_finite_values(db, invalid_temp):
    actor = {"username": "tester", "role": "ADMIN"}

    with pytest.raises(HTTPException) as exc:
        temperature(
            {"batch_id": 1, "temperature": invalid_temp},
            db=db,
            actor=actor,
        )

    assert exc.value.status_code == 400

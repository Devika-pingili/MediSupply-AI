from datetime import date, timedelta
import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base
from app import models
from app.logic import inventory_forecast, smart_procurement_plan, smart_redistribution_plan
from app.main import create_transfer, temperature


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

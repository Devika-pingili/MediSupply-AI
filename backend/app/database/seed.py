from datetime import date, datetime, timedelta, timezone
import math
import random
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models.audit import AuditLog
from app.models.batch import (
    BatchScan,
    BatchStatus,
    ColdChainInspection,
    ColdChainReading,
    MedicineBatch,
)
from app.models.consumption import DailyConsumption, InventoryTransaction
from app.models.facility import Facility, FacilityConnection
from app.models.medicine import FacilityInventoryConfig, Medicine, Supplier
from app.models.notification import Notification
from app.models.procurement import ProcurementOrder, ProcurementStatus
from app.models.transfer import Transfer, TransferHistory, TransferStatus
from app.models.user import User, UserRole


def seed_database(db: Session) -> bool:
    """Populate synthetic healthcare supply-chain data if database is empty."""
    if db.query(Facility).count() > 0:
        return False

    rng = random.Random(42)
    today = date.today()
    now = datetime.now(timezone.utc)

    # 1. Facilities (6 synthetic facilities)
    facilities_data = [
        dict(
            code="FAC-HUB",
            name="Metro Central Supply Hub",
            facility_type="Central Distribution Hub",
            city="Metro Core",
            region="Central Region",
            x_coord=50.0,
            y_coord=46.0,
            storage_capacity=120000,
            cold_storage_enabled=True,
            contact_name="Dr. Elena Vance",
            contact_phone="+1-555-0101",
        ),
        dict(
            code="FAC-NORTH",
            name="Northridge Regional Medical Center",
            facility_type="Regional Hospital",
            city="Northridge",
            region="North District",
            x_coord=48.0,
            y_coord=15.0,
            storage_capacity=65000,
            cold_storage_enabled=True,
            contact_name="Marcus Chen",
            contact_phone="+1-555-0102",
        ),
        dict(
            code="FAC-EAST",
            name="Eastside General Clinic",
            facility_type="District Clinic",
            city="Eastside",
            region="East Valley",
            x_coord=83.0,
            y_coord=38.0,
            storage_capacity=30000,
            cold_storage_enabled=True,
            contact_name="Priya Nair",
            contact_phone="+1-555-0103",
        ),
        dict(
            code="FAC-SOUTH",
            name="Southgate Trauma & Emergency Center",
            facility_type="Trauma Center",
            city="Southgate",
            region="South Harbor",
            x_coord=50.0,
            y_coord=84.0,
            storage_capacity=55000,
            cold_storage_enabled=True,
            contact_name="Dr. Mateo Silva",
            contact_phone="+1-555-0104",
        ),
        dict(
            code="FAC-WEST",
            name="Westview Community Hospital",
            facility_type="Community Hospital",
            city="Westview",
            region="West Hills",
            x_coord=16.0,
            y_coord=44.0,
            storage_capacity=42000,
            cold_storage_enabled=True,
            contact_name="Hannah Brooks",
            contact_phone="+1-555-0105",
        ),
        dict(
            code="FAC-VALLEY",
            name="Valley Rural Health Post",
            facility_type="Rural Clinic",
            city="Oak Valley",
            region="Outer Valley",
            x_coord=80.0,
            y_coord=78.0,
            storage_capacity=18000,
            cold_storage_enabled=True,
            contact_name="Samuel Okafor",
            contact_phone="+1-555-0106",
        ),
    ]
    facilities = []
    for f in facilities_data:
        obj = Facility(**f)
        db.add(obj)
        facilities.append(obj)
    db.flush()
    fac_by_code = {f.code: f for f in facilities}

    # 2. Illustrative Facility Connections (synthetic transit times)
    connections_spec = [
        ("FAC-HUB", "FAC-NORTH", 1.0, "Illustrative North Corridor"),
        ("FAC-HUB", "FAC-EAST", 1.0, "Illustrative East Arterial"),
        ("FAC-HUB", "FAC-SOUTH", 1.0, "Illustrative South Express"),
        ("FAC-HUB", "FAC-WEST", 1.5, "Illustrative West Highway"),
        ("FAC-HUB", "FAC-VALLEY", 2.0, "Illustrative Valley Route"),
        ("FAC-NORTH", "FAC-EAST", 1.5, "Illustrative Northern Link"),
        ("FAC-NORTH", "FAC-WEST", 2.0, "Illustrative Cross-Hills Link"),
        ("FAC-EAST", "FAC-VALLEY", 1.0, "Illustrative Valley Connector"),
        ("FAC-SOUTH", "FAC-VALLEY", 1.5, "Illustrative Southern Spur"),
        ("FAC-SOUTH", "FAC-WEST", 2.0, "Illustrative Harbor-West Link"),
    ]
    for src_code, dst_code, days, label in connections_spec:
        src = fac_by_code[src_code]
        dst = fac_by_code[dst_code]
        db.add(
            FacilityConnection(
                source_facility_id=src.id,
                target_facility_id=dst.id,
                estimated_transit_days=days,
                route_label=label,
                is_illustrative=True,
            )
        )
        db.add(
            FacilityConnection(
                source_facility_id=dst.id,
                target_facility_id=src.id,
                estimated_transit_days=days,
                route_label=label,
                is_illustrative=True,
            )
        )

    # 3. Users (4 RBAC roles)
    users_data = [
        dict(
            username="admin",
            email="admin@medisupply.local",
            full_name="Dr. Elena Vance (System Admin)",
            hashed_password=hash_password("Admin@123"),
            role=UserRole.ADMIN.value,
            facility_id=fac_by_code["FAC-HUB"].id,
        ),
        dict(
            username="manager",
            email="manager@medisupply.local",
            full_name="Marcus Chen (Northridge Manager)",
            hashed_password=hash_password("Manager@123"),
            role=UserRole.FACILITY_MANAGER.value,
            facility_id=fac_by_code["FAC-NORTH"].id,
        ),
        dict(
            username="procurement",
            email="procurement@medisupply.local",
            full_name="Aisha Patel (Lead Procurement Officer)",
            hashed_password=hash_password("Procure@123"),
            role=UserRole.PROCUREMENT_OFFICER.value,
            facility_id=fac_by_code["FAC-HUB"].id,
        ),
        dict(
            username="inventory",
            email="inventory@medisupply.local",
            full_name="Liam Torres (Hub Inventory Officer)",
            hashed_password=hash_password("Inventory@123"),
            role=UserRole.INVENTORY_OFFICER.value,
            facility_id=fac_by_code["FAC-HUB"].id,
        ),
    ]
    users = []
    for u in users_data:
        obj = User(**u)
        db.add(obj)
        users.append(obj)
    db.flush()
    user_by_name = {u.username: u for u in users}

    # 4. Suppliers
    suppliers_data = [
        dict(code="SUP-APEX", name="Apex Pharma Logistics", contact_email="orders@apexpharma.local", phone="+1-555-2001", default_lead_time_days=4, reliability_score=0.97),
        dict(code="SUP-BIO", name="BioCold Biologics Corp", contact_email="coldchain@biocold.local", phone="+1-555-2002", default_lead_time_days=6, reliability_score=0.95),
        dict(code="SUP-NOVA", name="NovaMed Generics Ltd", contact_email="supply@novamed.local", phone="+1-555-2003", default_lead_time_days=5, reliability_score=0.93),
        dict(code="SUP-CRIT", name="CareLine Critical Care", contact_email="urgent@careline.local", phone="+1-555-2004", default_lead_time_days=3, reliability_score=0.98),
    ]
    suppliers = []
    for s in suppliers_data:
        obj = Supplier(**s)
        db.add(obj)
        suppliers.append(obj)
    db.flush()
    sup_by_code = {s.code: s for s in suppliers}

    # 5. Medicines (20 realistic synthetic medicines)
    medicines_spec = [
        ("MED-AMOX", "Amoxicillin 500mg", "Amoxicillin Trihydrate", "Antibiotics", "Capsule", "capsules", False, None, None, 0.45, True, "SUP-APEX"),
        ("MED-CEFT", "Ceftriaxone 1g IV", "Ceftriaxone Sodium", "Antibiotics", "Vial", "vials", False, None, None, 4.80, True, "SUP-CRIT"),
        ("MED-AZIT", "Azithromycin 250mg", "Azithromycin Dihydrate", "Antibiotics", "Tablet", "tablets", False, None, None, 1.15, False, "SUP-NOVA"),
        ("MED-INSG", "Insulin Glargine 100U/mL", "Insulin Glargine", "Endocrine", "Pen", "pens", True, 2.0, 8.0, 18.50, True, "SUP-BIO"),
        ("MED-METF", "Metformin 500mg", "Metformin Hydrochloride", "Endocrine", "Tablet", "tablets", False, None, None, 0.18, False, "SUP-NOVA"),
        ("MED-EPIN", "Epinephrine 0.3mg Auto-Injector", "Epinephrine", "Emergency", "Auto-Injector", "units", True, 15.0, 25.0, 42.00, True, "SUP-CRIT"),
        ("MED-SALB", "Salbutamol Inhaler 100mcg", "Albuterol Sulfate", "Respiratory", "Inhaler", "inhalers", False, None, None, 6.20, True, "SUP-APEX"),
        ("MED-PARA", "Paracetamol 500mg", "Acetaminophen", "Analgesics", "Tablet", "tablets", False, None, None, 0.09, False, "SUP-NOVA"),
        ("MED-MORP", "Morphine Sulfate 10mg/mL", "Morphine Sulfate", "Analgesics", "Ampoule", "ampoules", False, None, None, 5.40, True, "SUP-CRIT"),
        ("MED-HEPA", "Heparin Sodium 5000U/mL", "Heparin Sodium", "Cardiovascular", "Vial", "vials", False, None, None, 7.90, True, "SUP-CRIT"),
        ("MED-ATOR", "Atorvastatin 20mg", "Atorvastatin Calcium", "Cardiovascular", "Tablet", "tablets", False, None, None, 0.35, False, "SUP-NOVA"),
        ("MED-AMLO", "Amlodipine 5mg", "Amlodipine Besylate", "Cardiovascular", "Tablet", "tablets", False, None, None, 0.22, False, "SUP-NOVA"),
        ("MED-OMEP", "Omeprazole 20mg", "Omeprazole", "Gastrointestinal", "Capsule", "capsules", False, None, None, 0.28, False, "SUP-APEX"),
        ("MED-NSAL", "Normal Saline 0.9% 500mL", "Sodium Chloride", "IV Fluids", "IV Bag", "bags", False, None, None, 2.10, True, "SUP-APEX"),
        ("MED-RLAC", "Ringer's Lactate 500mL", "Compound Sodium Lactate", "IV Fluids", "IV Bag", "bags", False, None, None, 2.35, True, "SUP-APEX"),
        ("MED-OXIT", "Oxytocin 10 IU/mL", "Oxytocin", "Maternal Health", "Ampoule", "ampoules", True, 2.0, 8.0, 3.10, True, "SUP-BIO"),
        ("MED-ROTA", "Rotavirus Oral Vaccine", "Live Attenuated Rotavirus", "Vaccines", "Dose Tube", "doses", True, 2.0, 8.0, 12.40, True, "SUP-BIO"),
        ("MED-NALO", "Naloxone 0.4mg/mL", "Naloxone Hydrochloride", "Emergency", "Vial", "vials", False, None, None, 14.50, True, "SUP-CRIT"),
        ("MED-DEXAM", "Dexamethasone 4mg/mL", "Dexamethasone Phosphate", "Corticosteroids", "Vial", "vials", False, None, None, 3.25, True, "SUP-APEX"),
        ("MED-VANCO", "Vancomycin 1g IV", "Vancomycin Hydrochloride", "Antibiotics", "Vial", "vials", False, None, None, 11.20, True, "SUP-CRIT"),
    ]

    medicines = []
    med_default_sup = {}
    for sku, name, gen, cat, form, unit, cold, tmin, tmax, cost, crit, sup_code in medicines_spec:
        m = Medicine(
            sku=sku,
            name=name,
            generic_name=gen,
            category=cat,
            dosage_form=form,
            unit=unit,
            requires_cold_chain=cold,
            min_temp_c=tmin,
            max_temp_c=tmax,
            unit_cost=cost,
            is_critical=crit,
            description=f"Synthetic catalog entry for {name} ({gen}).",
        )
        db.add(m)
        medicines.append(m)
        med_default_sup[sku] = sup_by_code[sup_code]
    db.flush()
    med_by_sku = {m.sku: m for m in medicines}

    # Scenario matrix for compelling, realistic supply intelligence:
    # (facility_code, medicine_sku) -> (days_cover_target, daily_rate, safety_days, lead_time_days)
    scenario_overrides = {
        # Critical shortages with nearby excess!
        ("FAC-SOUTH", "MED-AMOX"): (1.5, 45.0, 7, 4),
        ("FAC-HUB", "MED-AMOX"): (42.0, 30.0, 7, 4),
        ("FAC-NORTH", "MED-AMOX"): (36.0, 22.0, 7, 4),

        ("FAC-EAST", "MED-INSG"): (1.8, 18.0, 6, 6),
        ("FAC-HUB", "MED-INSG"): (44.0, 15.0, 6, 6),
        ("FAC-NORTH", "MED-INSG"): (32.0, 12.0, 6, 6),

        ("FAC-VALLEY", "MED-EPIN"): (2.0, 6.0, 5, 3),
        ("FAC-HUB", "MED-EPIN"): (48.0, 5.0, 5, 3),

        ("FAC-WEST", "MED-CEFT"): (2.4, 20.0, 6, 3),
        ("FAC-HUB", "MED-CEFT"): (40.0, 18.0, 6, 3),

        # High risk / approaching safety stock
        ("FAC-SOUTH", "MED-NSAL"): (4.5, 50.0, 7, 4),
        ("FAC-HUB", "MED-NSAL"): (38.0, 40.0, 7, 4),
        ("FAC-EAST", "MED-VANCO"): (5.0, 8.0, 6, 4),
        ("FAC-NORTH", "MED-VANCO"): (34.0, 7.0, 6, 4),

        # Unusual demand spike candidates
        ("FAC-SOUTH", "MED-AZIT"): (11.0, 28.0, 6, 5),
        ("FAC-WEST", "MED-SALB"): (9.0, 16.0, 5, 4),

        # Cold-chain excursion facility
        ("FAC-WEST", "MED-OXIT"): (14.0, 10.0, 5, 6),
        ("FAC-HUB", "MED-OXIT"): (40.0, 10.0, 5, 6),
    }

    batch_counter = 1001
    created_batches = []
    excursion_batch = None
    near_expiry_batches = []

    for fac in facilities:
        for med in medicines:
            sup = med_default_sup[med.sku]
            key = (fac.code, med.sku)
            if key in scenario_overrides:
                days_cover, daily_rate, safety_days, lead_days = scenario_overrides[key]
            else:
                # Deterministic varied baseline across facilities
                base_rate = 8.0 if med.is_critical else 14.0
                fac_mult = {"FAC-HUB": 2.0, "FAC-NORTH": 1.4, "FAC-SOUTH": 1.3, "FAC-WEST": 1.0, "FAC-EAST": 0.85, "FAC-VALLEY": 0.55}[fac.code]
                daily_rate = round(base_rate * fac_mult * rng.uniform(0.85, 1.2), 1)
                if fac.code == "FAC-HUB":
                    days_cover = rng.uniform(28, 48)
                elif fac.code == "FAC-VALLEY":
                    days_cover = rng.uniform(8, 22)
                else:
                    days_cover = rng.uniform(12, 30)
                safety_days = 6
                lead_days = sup.default_lead_time_days

            safety_stock = max(15, int(round(daily_rate * safety_days)))
            cfg = FacilityInventoryConfig(
                facility_id=fac.id,
                medicine_id=med.id,
                safety_stock=safety_stock,
                daily_consumption_rate=daily_rate,
                reorder_lead_time_days=lead_days,
                supplier_id=sup.id,
            )
            db.add(cfg)

            total_qty = max(12, int(round(daily_rate * days_cover)))

            # Create 2 batches for central hub or critical items to demonstrate FEFO
            split_two = (fac.code == "FAC-HUB") or (med.sku in ("MED-AMOX", "MED-INSG", "MED-PARA", "MED-ROTA") and total_qty > 80)
            if split_two:
                q1 = int(total_qty * 0.35)
                q2 = total_qty - q1
                parts = [
                    (q1, 22 if fac.code in ("FAC-NORTH", "FAC-EAST") and med.sku in ("MED-PARA", "MED-ROTA") else 55),
                    (q2, 240),
                ]
            else:
                exp_days = 16 if (fac.code == "FAC-EAST" and med.sku == "MED-METF") else rng.randint(90, 320)
                parts = [(total_qty, exp_days)]

            for idx_p, (qty, exp_days) in enumerate(parts):
                bnum = f"BTH-{med.sku.split('-')[1]}-{fac.code.split('-')[1]}-{batch_counter}"
                batch_counter += 1
                exp_date = today + timedelta(days=exp_days)
                mfg_date = today - timedelta(days=rng.randint(60, 180))
                rec_date = today - timedelta(days=rng.randint(10, 50))
                status = BatchStatus.ACTIVE.value
                hold_reason = None

                # Specific cold-chain excursion hold scenario on FAC-WEST Oxytocin
                if fac.code == "FAC-WEST" and med.sku == "MED-OXIT" and idx_p == 0:
                    status = BatchStatus.HOLD.value
                    hold_reason = "Automated hold: Simulated cold-chain temperature excursion (11.4°C > 8.0°C max threshold)."

                batch = MedicineBatch(
                    batch_number=bnum,
                    medicine_id=med.id,
                    facility_id=fac.id,
                    supplier_id=sup.id,
                    quantity=qty,
                    reserved_quantity=0,
                    initial_quantity=qty + rng.randint(20, 80),
                    manufacture_date=mfg_date,
                    expiry_date=exp_date,
                    received_date=rec_date,
                    unit_cost=med.unit_cost,
                    status=status,
                    hold_reason=hold_reason,
                    qr_code_token=f"MSAI-QR-{bnum}",
                    barcode_value=f"MS{batch_counter:08d}",
                )
                db.add(batch)
                created_batches.append((batch, fac, med))
                if status == BatchStatus.HOLD.value:
                    excursion_batch = (batch, fac, med)
                if exp_days <= 30:
                    near_expiry_batches.append((batch, fac, med))

            # 60 days of synthetic daily consumption history
            for d_offset in range(60, 0, -1):
                c_date = today - timedelta(days=d_offset)
                noise = rng.uniform(0.82, 1.18)
                val = daily_rate * noise
                # Inject realistic statistical anomalies in the last 3 days
                if fac.code == "FAC-SOUTH" and med.sku == "MED-AZIT" and d_offset <= 3:
                    val = daily_rate * 2.85  # Spike anomaly
                elif fac.code == "FAC-WEST" and med.sku == "MED-SALB" and d_offset <= 3:
                    val = daily_rate * 2.55  # Spike anomaly
                elif fac.code == "FAC-EAST" and med.sku == "MED-METF" and d_offset <= 3:
                    val = daily_rate * 0.20  # Sudden drop anomaly

                db.add(
                    DailyConsumption(
                        facility_id=fac.id,
                        medicine_id=med.id,
                        consumption_date=c_date,
                        quantity_consumed=round(val, 2),
                        is_synthetic=True,
                    )
                )

    # Add 1 explicit EXPIRED batch at FAC-VALLEY so expiry intelligence & FEFO exclusion are directly testable
    expired_med = med_by_sku["MED-ROTA"]
    expired_fac = fac_by_code["FAC-VALLEY"]
    expired_batch = MedicineBatch(
        batch_number="BTH-ROTA-VALLEY-EXP01",
        medicine_id=expired_med.id,
        facility_id=expired_fac.id,
        supplier_id=sup_by_code["SUP-BIO"].id,
        quantity=45,
        reserved_quantity=0,
        initial_quantity=120,
        manufacture_date=today - timedelta(days=390),
        expiry_date=today - timedelta(days=9),
        received_date=today - timedelta(days=180),
        unit_cost=expired_med.unit_cost,
        status=BatchStatus.EXPIRED.value,
        hold_reason="Expired 9 days ago; excluded from FEFO and redistribution.",
        qr_code_token="MSAI-QR-BTH-ROTA-VALLEY-EXP01",
        barcode_value="MS00009999",
    )
    db.add(expired_batch)
    db.flush()

    # Cold-chain readings for cold-chain batches
    for batch, fac, med in created_batches:
        if med.requires_cold_chain:
            tmin = med.min_temp_c if med.min_temp_c is not None else 2.0
            tmax = med.max_temp_c if med.max_temp_c is not None else 8.0
            mid = (tmin + tmax) / 2.0
            for hr in range(6, 0, -1):
                temp = round(mid + rng.uniform(-1.1, 1.1), 1)
                is_exc = False
                if excursion_batch and batch.id == excursion_batch[0].id and hr == 1:
                    temp = 11.4
                    is_exc = True
                db.add(
                    ColdChainReading(
                        batch_id=batch.id,
                        facility_id=fac.id,
                        temperature_c=temp,
                        min_threshold_c=tmin,
                        max_threshold_c=tmax,
                        is_excursion=is_exc,
                        is_simulated=True,
                        recorded_at=now - timedelta(hours=hr * 4),
                        recorded_by_user_id=user_by_name["inventory"].id,
                    )
                )

    # Sample inventory transactions & scans
    sample_batch = created_batches[0][0]
    db.add(
        BatchScan(
            batch_id=sample_batch.id,
            scanned_by_user_id=user_by_name["inventory"].id,
            facility_id=sample_batch.facility_id,
            scan_method="MANUAL",
            notes="Initial receiving verification scan",
            scanned_at=now - timedelta(days=2),
        )
    )
    db.add(
        InventoryTransaction(
            batch_id=sample_batch.id,
            facility_id=sample_batch.facility_id,
            medicine_id=sample_batch.medicine_id,
            transaction_type="ADD",
            quantity_delta=sample_batch.quantity,
            balance_after=sample_batch.quantity,
            reference_type="INITIAL_SEED",
            notes="Initial synthetic facility stock receipt",
            performed_by_user_id=user_by_name["inventory"].id,
        )
    )

    # Sample Transfers (1 Pending, 1 In Transit with reserved stock, 1 Delivered)
    hub_amox_batch = next(
        b for b, f, m in created_batches if f.code == "FAC-HUB" and m.sku == "MED-AMOX" and b.quantity > 150
    )
    hub_insg_batch = next(
        b for b, f, m in created_batches if f.code == "FAC-HUB" and m.sku == "MED-INSG" and b.quantity > 120
    )

    trf_pending = Transfer(
        transfer_code="TRF-2026-0001",
        source_facility_id=fac_by_code["FAC-HUB"].id,
        destination_facility_id=fac_by_code["FAC-SOUTH"].id,
        medicine_id=med_by_sku["MED-AMOX"].id,
        batch_id=hub_amox_batch.id,
        quantity=180,
        status=TransferStatus.PENDING.value,
        estimated_transit_days=1.0,
        estimated_delivery_date=today + timedelta(days=1),
        recommended_by_engine=True,
        decision_notes="Suggested by redistribution engine to prevent Southgate Amoxicillin stockout.",
        requested_by_user_id=user_by_name["inventory"].id,
    )
    db.add(trf_pending)
    db.flush()
    db.add(
        TransferHistory(
            transfer_id=trf_pending.id,
            from_status=None,
            to_status=TransferStatus.PENDING.value,
            changed_by_user_id=user_by_name["inventory"].id,
            notes="Transfer requested from redistribution recommendation.",
        )
    )

    # In-transit transfer: reserve stock on hub_insg_batch cleanly
    in_transit_qty = 60
    hub_insg_batch.reserved_quantity += in_transit_qty
    trf_transit = Transfer(
        transfer_code="TRF-2026-0002",
        source_facility_id=fac_by_code["FAC-HUB"].id,
        destination_facility_id=fac_by_code["FAC-EAST"].id,
        medicine_id=med_by_sku["MED-INSG"].id,
        batch_id=hub_insg_batch.id,
        quantity=in_transit_qty,
        status=TransferStatus.IN_TRANSIT.value,
        estimated_transit_days=1.0,
        estimated_delivery_date=today + timedelta(days=1),
        recommended_by_engine=True,
        decision_notes="Approved & dispatched cold-chain insulated transport (simulated transit).",
        requested_by_user_id=user_by_name["inventory"].id,
        approved_by_user_id=user_by_name["manager"].id,
    )
    db.add(trf_transit)
    db.flush()
    for f_s, t_s, note in [
        (None, TransferStatus.PENDING.value, "Transfer requested"),
        (TransferStatus.PENDING.value, TransferStatus.APPROVED.value, "Approved by Facility Manager; stock reserved"),
        (TransferStatus.APPROVED.value, TransferStatus.DISPATCHED.value, "Dispatched from Metro Central Hub"),
        (TransferStatus.DISPATCHED.value, TransferStatus.IN_TRANSIT.value, "In transit along East Arterial (simulated)"),
    ]:
        db.add(
            TransferHistory(
                transfer_id=trf_transit.id,
                from_status=f_s,
                to_status=t_s,
                changed_by_user_id=user_by_name["manager"].id,
                notes=note,
            )
        )

    # Sample Procurement Orders
    db.add(
        ProcurementOrder(
            order_code="PO-2026-0001",
            facility_id=fac_by_code["FAC-SOUTH"].id,
            medicine_id=med_by_sku["MED-NSAL"].id,
            supplier_id=sup_by_code["SUP-APEX"].id,
            quantity_ordered=400,
            unit_cost=2.10,
            status=ProcurementStatus.ORDERED.value,
            urgency="High",
            expected_delivery_date=today + timedelta(days=3),
            notes="Replenishment order for Normal Saline at Southgate Trauma Center.",
            created_by_user_id=user_by_name["procurement"].id,
        )
    )
    db.add(
        ProcurementOrder(
            order_code="PO-2026-0002",
            facility_id=fac_by_code["FAC-VALLEY"].id,
            medicine_id=med_by_sku["MED-EPIN"].id,
            supplier_id=sup_by_code["SUP-CRIT"].id,
            quantity_ordered=40,
            unit_cost=42.00,
            status=ProcurementStatus.PENDING.value,
            urgency="Critical",
            expected_delivery_date=today + timedelta(days=3),
            notes="Urgent epinephrine replenishment pending confirmation.",
            created_by_user_id=user_by_name["procurement"].id,
        )
    )

    # Notifications
    notifications_seed = [
        ("Critical Stockout Risk: Amoxicillin 500mg", "Southgate Trauma & Emergency Center has ~1.5 days of Amoxicillin 500mg remaining.", "STOCKOUT", "Critical", fac_by_code["FAC-SOUTH"].id, med_by_sku["MED-AMOX"].id, None),
        ("Critical Stockout Risk: Insulin Glargine", "Eastside General Clinic has ~1.8 days of Insulin Glargine remaining. Redistribution TRF-2026-0002 is in transit.", "STOCKOUT", "Critical", fac_by_code["FAC-EAST"].id, med_by_sku["MED-INSG"].id, None),
        ("Cold-Chain Excursion Detected", "Simulated reading of 11.4°C (max 8.0°C) detected for Oxytocin at Westview Community Hospital. Batch placed on HOLD.", "COLD_CHAIN", "Critical", fac_by_code["FAC-WEST"].id, med_by_sku["MED-OXIT"].id, excursion_batch[0].id if excursion_batch else None),
        ("Expired Batch Quarantined", "Batch BTH-ROTA-VALLEY-EXP01 expired 9 days ago at Valley Rural Health Post and is blocked from FEFO.", "EXPIRY", "High", expired_fac.id, expired_med.id, expired_batch.id),
        ("Demand Spike Anomaly: Azithromycin 250mg", "Recent 3-day consumption at Southgate Trauma Center is +185% above 30-day rolling baseline.", "ANOMALY", "High", fac_by_code["FAC-SOUTH"].id, med_by_sku["MED-AZIT"].id, None),
    ]
    for title, msg, cat, sev, fid, mid, bid in notifications_seed:
        db.add(
            Notification(
                title=title,
                message=msg,
                category=cat,
                severity=sev,
                facility_id=fid,
                medicine_id=mid,
                batch_id=bid,
            )
        )

    # Initial Audit Logs
    db.add(
        AuditLog(
            user_id=user_by_name["admin"].id,
            username=user_by_name["admin"].username,
            user_role=user_by_name["admin"].role,
            action="SYSTEM_SEED",
            entity_type="System",
            entity_id="seed-v1",
            description="Initialized MediSupply AI synthetic dataset (6 facilities, 20 medicines, 60-day history).",
        )
    )
    if excursion_batch:
        db.add(
            AuditLog(
                user_id=user_by_name["inventory"].id,
                username=user_by_name["inventory"].username,
                user_role=user_by_name["inventory"].role,
                action="TEMPERATURE_EXCURSION_HOLD",
                entity_type="MedicineBatch",
                entity_id=str(excursion_batch[0].id),
                facility_id=excursion_batch[1].id,
                description=f"Batch {excursion_batch[0].batch_number} placed on HOLD due to simulated cold-chain excursion (11.4°C).",
            )
        )

    db.commit()
    return True

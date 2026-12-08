from datetime import date, timedelta
from typing import List, Optional
import numpy as np
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, root_mean_squared_error
from sqlalchemy.orm import Session

from app.models.batch import BatchStatus, MedicineBatch
from app.models.consumption import DailyConsumption
from app.models.facility import Facility, FacilityConnection
from app.models.medicine import FacilityInventoryConfig, Medicine
from app.models.transfer import Transfer, TransferStatus
from app.services.inventory_service import sync_expired_batches


def compute_stockout_predictions(
    db: Session,
    facility_id: Optional[int] = None,
    medicine_id: Optional[int] = None,
    risk_level: Optional[str] = None,
) -> List[dict]:
    """
    Explainable statistical stockout forecasting using recent consumption history,
    safety stock thresholds, supplier lead time, and inbound transport buffers.
    """
    sync_expired_batches(db)
    today = date.today()

    cfg_query = db.query(FacilityInventoryConfig)
    if facility_id:
        cfg_query = cfg_query.filter(FacilityInventoryConfig.facility_id == facility_id)
    if medicine_id:
        cfg_query = cfg_query.filter(FacilityInventoryConfig.medicine_id == medicine_id)
    configs = cfg_query.all()

    facilities = {f.id: f for f in db.query(Facility).all()}
    medicines = {m.id: m for m in db.query(Medicine).all()}

    # Average illustrative inbound transit time per facility
    connections = db.query(FacilityConnection).all()
    inbound_transit: dict[int, list[float]] = {}
    for c in connections:
        inbound_transit.setdefault(c.target_facility_id, []).append(c.estimated_transit_days)

    # Preload usable batches
    batches = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.status == BatchStatus.ACTIVE.value,
            MedicineBatch.expiry_date >= today,
        )
        .all()
    )
    stock_map: dict[tuple[int, int], int] = {}
    for b in batches:
        key = (b.facility_id, b.medicine_id)
        stock_map[key] = stock_map.get(key, 0) + b.available_quantity

    # Preload incoming in-transit/approved transfers
    inbound_transfers = (
        db.query(Transfer)
        .filter(
            Transfer.status.in_(
                [TransferStatus.APPROVED.value, TransferStatus.DISPATCHED.value, TransferStatus.IN_TRANSIT.value]
            )
        )
        .all()
    )
    inbound_map: dict[tuple[int, int], int] = {}
    for t in inbound_transfers:
        key = (t.destination_facility_id, t.medicine_id)
        inbound_map[key] = inbound_map.get(key, 0) + t.quantity

    # Preload 30-day consumption history
    cutoff_30 = today - timedelta(days=30)
    cons_rows = (
        db.query(DailyConsumption)
        .filter(DailyConsumption.consumption_date >= cutoff_30)
        .order_by(DailyConsumption.consumption_date.asc())
        .all()
    )
    cons_map: dict[tuple[int, int], list[float]] = {}
    for r in cons_rows:
        cons_map.setdefault((r.facility_id, r.medicine_id), []).append(r.quantity_consumed)

    predictions = []
    for cfg in configs:
        fac = facilities.get(cfg.facility_id)
        med = medicines.get(cfg.medicine_id)
        if not fac or not med:
            continue

        key = (cfg.facility_id, cfg.medicine_id)
        usable_stock = stock_map.get(key, 0)
        inbound_qty = inbound_map.get(key, 0)
        history = cons_map.get(key, [])

        if len(history) >= 14:
            avg_30 = float(np.mean(history))
            avg_7 = float(np.mean(history[-7:]))
            # Weighted explainable consumption rate (60% recent 7d, 40% 30d baseline)
            effective_rate = round(0.6 * avg_7 + 0.4 * avg_30, 2)
        elif history:
            effective_rate = round(float(np.mean(history)), 2)
        else:
            effective_rate = round(float(cfg.daily_consumption_rate), 2)

        effective_rate = max(0.1, effective_rate)
        days_remaining = round(usable_stock / effective_rate, 1)
        expected_stockout_date = today + timedelta(days=int(max(0, round(days_remaining))))

        # Safety stock breach date
        if usable_stock <= cfg.safety_stock:
            safety_breach_date = today
            days_to_safety_breach = 0.0
        else:
            days_to_safety_breach = round((usable_stock - cfg.safety_stock) / effective_rate, 1)
            safety_breach_date = today + timedelta(days=int(round(days_to_safety_breach)))

        lead_time = cfg.reorder_lead_time_days
        avg_transport = round(float(np.mean(inbound_transit.get(cfg.facility_id, [1.5]))), 1)
        reorder_offset_days = max(0, int(round(days_to_safety_breach)) - lead_time)
        reorder_date = today + timedelta(days=reorder_offset_days)

        # Transportation impact: if stockout occurs before replenishment + transport buffer
        transport_impact_units = round(effective_rate * avg_transport, 1)
        effective_with_inbound = usable_stock + inbound_qty
        days_with_inbound = round(effective_with_inbound / effective_rate, 1)

        # Risk classification with clear rule-based explainability
        reasons = []
        if usable_stock == 0:
            risk = "Critical"
            urgency = "Immediate"
            reasons.append("Zero usable stock available (excluding expired/held batches).")
        elif days_remaining <= 3.0:
            risk = "Critical"
            urgency = "Immediate"
            reasons.append(f"Only {days_remaining} days of stock remaining (<= 3-day critical threshold).")
        elif days_remaining < lead_time and usable_stock <= cfg.safety_stock:
            risk = "Critical"
            urgency = "Immediate"
            reasons.append(
                f"Stock ({usable_stock} {med.unit}) is below safety stock ({cfg.safety_stock}) and runway ({days_remaining}d) is shorter than supplier lead time ({lead_time}d)."
            )
        elif days_remaining <= 7.0 or usable_stock <= cfg.safety_stock:
            risk = "High"
            urgency = "Urgent (Within 48h)"
            if usable_stock <= cfg.safety_stock:
                reasons.append(f"Current usable stock ({usable_stock}) has breached safety stock ({cfg.safety_stock}).")
            if days_remaining <= 7.0:
                reasons.append(f"Stock runway ({days_remaining} days) is within the 7-day high-risk window.")
        elif days_remaining <= (lead_time + avg_transport + 5):
            risk = "Medium"
            urgency = "Plan Reorder"
            reasons.append(
                f"Runway ({days_remaining}d) approaches combined supplier lead time ({lead_time}d) + illustrative transit buffer ({avg_transport}d)."
            )
        else:
            risk = "Low"
            urgency = "Monitor"
            reasons.append(
                f"Healthy stock runway ({days_remaining}d) exceeds safety stock ({cfg.safety_stock} {med.unit}) and lead time ({lead_time}d)."
            )

        if inbound_qty > 0:
            reasons.append(
                f"Mitigated partially by {inbound_qty} {med.unit} currently in inbound transfer (projected runway with inbound: {days_with_inbound}d)."
            )

        if risk_level and risk.lower() != risk_level.lower():
            continue

        predictions.append(
            {
                "facility_id": fac.id,
                "facility_code": fac.code,
                "facility_name": fac.name,
                "medicine_id": med.id,
                "medicine_sku": med.sku,
                "medicine_name": med.name,
                "unit": med.unit,
                "is_critical_medicine": med.is_critical,
                "usable_stock": usable_stock,
                "inbound_transfer_qty": inbound_qty,
                "safety_stock": cfg.safety_stock,
                "daily_consumption_rate": effective_rate,
                "lead_time_days": lead_time,
                "avg_transport_days": avg_transport,
                "transport_impact_units": transport_impact_units,
                "days_of_stock_remaining": days_remaining,
                "days_with_inbound": days_with_inbound,
                "expected_stockout_date": expected_stockout_date.isoformat(),
                "safety_stock_breach_date": safety_breach_date.isoformat(),
                "reorder_date": reorder_date.isoformat(),
                "risk_level": risk,
                "procurement_urgency": urgency,
                "explanation": " ".join(reasons),
                "methodology": "Explainable weighted consumption & safety-stock threshold forecast (rule-based)",
            }
        )

    risk_order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}
    predictions.sort(key=lambda x: (risk_order.get(x["risk_level"], 9), x["days_of_stock_remaining"]))
    return predictions


def evaluate_sklearn_trend_model(db: Session, facility_id: int, medicine_id: int) -> dict:
    """
    Actual Scikit-learn Ridge Regression trend model trained and evaluated on
    historical daily consumption (train/test split with MAE & RMSE metrics).
    """
    rows = (
        db.query(DailyConsumption)
        .filter(
            DailyConsumption.facility_id == facility_id,
            DailyConsumption.medicine_id == medicine_id,
        )
        .order_by(DailyConsumption.consumption_date.asc())
        .all()
    )
    if len(rows) < 20:
        return {
            "available": False,
            "reason": "At least 20 days of consumption history are required to train and evaluate the Ridge trend model.",
        }

    values = np.array([r.quantity_consumed for r in rows], dtype=float)
    days_idx = np.arange(len(values)).reshape(-1, 1)
    # Features: day index + 7-day cyclical sin/cos
    X = np.hstack([days_idx, np.sin(2 * np.pi * days_idx / 7.0), np.cos(2 * np.pi * days_idx / 7.0)])

    split = int(len(values) * 0.75)
    X_train, X_test = X[:split], X[split:]
    y_train, y_test = values[:split], values[split:]

    model = Ridge(alpha=1.0)
    model.fit(X_train, y_train)
    preds = model.predict(X_test)

    mae = float(mean_absolute_error(y_test, preds))
    rmse = float(root_mean_squared_error(y_test, preds))

    # Next 7 days forecast
    future_idx = np.arange(len(values), len(values) + 7).reshape(-1, 1)
    X_future = np.hstack([future_idx, np.sin(2 * np.pi * future_idx / 7.0), np.cos(2 * np.pi * future_idx / 7.0)])
    future_preds = [round(max(0.0, float(v)), 2) for v in model.predict(X_future)]

    return {
        "available": True,
        "model_type": "Scikit-learn Ridge Regression (trend + 7-day seasonality)",
        "train_samples": int(len(y_train)),
        "test_samples": int(len(y_test)),
        "mae": round(mae, 2),
        "rmse": round(rmse, 2),
        "next_7_days_forecast": future_preds,
        "average_forecast_daily": round(float(np.mean(future_preds)), 2),
    }

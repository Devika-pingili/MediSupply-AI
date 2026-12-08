from datetime import date,timedelta
from types import SimpleNamespace
from app.logic import stock_metrics,expiry_metrics
def batch(**kw):
    d=dict(quantity=20,daily_consumption=2,safety_stock=10,lead_days=5,expiry_date=date.today()+timedelta(days=20))
    d.update(kw);return SimpleNamespace(**d)
def test_stockout_math():
    m=stock_metrics(batch())
    assert m["days_remaining"]==10
    assert m["reorder_point"]==20
def test_critical_stock():
    assert stock_metrics(batch(quantity=5))["risk"]=="CRITICAL"
def test_expiry_risk():
    assert expiry_metrics(batch())["risk"]=="HIGH"
def test_expired():
    assert expiry_metrics(batch(expiry_date=date.today()-timedelta(days=1)))["risk"]=="EXPIRED"

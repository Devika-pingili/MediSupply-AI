from datetime import date,timedelta
from . import models
def seed(db):
    if db.query(models.Facility).count(): return
    facilities=[("North PHC","North",17.45,78.38),("Central Hospital","Central",17.40,78.48),("East Clinic","East",17.42,78.55),("West PHC","West",17.43,78.35),("South CHC","South",17.34,78.46)]
    fs=[]
    for x in facilities:
        f=models.Facility(name=x[0],region=x[1],latitude=x[2],longitude=x[3]);db.add(f);fs.append(f)
    meds=["Paracetamol 500mg","Amoxicillin 250mg","ORS Sachets","Cetirizine 10mg","Metformin 500mg","Salbutamol Inhaler","Insulin","Azithromycin 500mg","Iron Folic Acid","Omeprazole 20mg","Amlodipine 5mg","Ciprofloxacin 500mg","Zinc 20mg","Vitamin A","Doxycycline 100mg","Ibuprofen 200mg","Cefixime 200mg","Glucose Test Strips"]
    db.flush()
    for i,name in enumerate(meds):
        m=models.Medicine(name=name,category="Essential medicine",temperature_min=2 if name=="Insulin" else None,temperature_max=8 if name=="Insulin" else None);db.add(m)
    db.flush()
    for i,m in enumerate(db.query(models.Medicine).all()):
        for j,f in enumerate(fs):
            q=[18,145,72,38,96][(i+j)%5] if (i+j)%5 else [4,145,72,38,96][(i+j)%5]
            b=models.Batch(medicine_id=m.id,facility_id=f.id,batch_number=f"MS-{m.id:02d}-{f.id:02d}",quantity=q,safety_stock=25,daily_consumption=[4,3,2,1.5,2.5][(i+j)%5],expiry_date=date.today()+timedelta(days=[12,45,100,220,330][(i+j)%5]),supplier=["HealthBridge","MediSource","CarePlus"][i%3],lead_days=7+(i%9),temperature_sensitive=(m.name=="Insulin"),temp_min=2 if m.name=="Insulin" else None,temp_max=8 if m.name=="Insulin" else None);db.add(b)
    db.commit()
    # Initial actionable alert records are derived from the synthetic seed inventory.
    from .logic import stock_metrics, expiry_metrics
    for b in db.query(models.Batch).all():
        sm=stock_metrics(b); em=expiry_metrics(b)
        if sm["risk"] in ("CRITICAL","HIGH"):
            db.add(models.Alert(facility_id=b.facility_id,batch_id=b.id,kind="STOCKOUT",severity=sm["risk"],message=f"{b.medicine.name} at {b.facility.name}: {sm['days_remaining']} days of stock remain"))
        if em["days_to_expiry"]<=30:
            db.add(models.Alert(facility_id=b.facility_id,batch_id=b.id,kind="EXPIRY",severity=em["risk"],message=f"{b.batch_number} expires in {em['days_to_expiry']} days"))
    db.commit()

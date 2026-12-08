from sqlalchemy import Column, Integer, String, Float, Date, DateTime, ForeignKey, Boolean, Text
from sqlalchemy.orm import relationship
from datetime import datetime
from .database import Base
class Facility(Base):
    __tablename__="facilities"
    id=Column(Integer,primary_key=True); name=Column(String,unique=True); region=Column(String); latitude=Column(Float); longitude=Column(Float)
class Medicine(Base):
    __tablename__="medicines"
    id=Column(Integer,primary_key=True); name=Column(String); category=Column(String); unit=Column(String,default="units"); temperature_min=Column(Float); temperature_max=Column(Float)
class Batch(Base):
    __tablename__="batches"
    id=Column(Integer,primary_key=True); medicine_id=Column(Integer,ForeignKey("medicines.id")); facility_id=Column(Integer,ForeignKey("facilities.id"))
    batch_number=Column(String,unique=True); quantity=Column(Integer); safety_stock=Column(Integer,default=0); daily_consumption=Column(Float,default=1)
    expiry_date=Column(Date); supplier=Column(String); lead_days=Column(Integer,default=7); status=Column(String,default="AVAILABLE")
    temperature_sensitive=Column(Boolean,default=False); temp_min=Column(Float); temp_max=Column(Float)
    medicine=relationship("Medicine"); facility=relationship("Facility")
class Transfer(Base):
    __tablename__="transfers"
    id=Column(Integer,primary_key=True); medicine_id=Column(Integer,ForeignKey("medicines.id")); batch_id=Column(Integer,ForeignKey("batches.id"))
    donor_id=Column(Integer,ForeignKey("facilities.id")); recipient_id=Column(Integer,ForeignKey("facilities.id"))
    quantity=Column(Integer); status=Column(String,default="PENDING"); eta=Column(Date); notes=Column(Text,default="")
    created_at=Column(DateTime,default=datetime.utcnow); approved_at=Column(DateTime)
class TransferEvent(Base):
    __tablename__="transfer_events"
    id=Column(Integer,primary_key=True); transfer_id=Column(Integer,ForeignKey("transfers.id")); status=Column(String); note=Column(Text); created_at=Column(DateTime,default=datetime.utcnow)
class Alert(Base):
    __tablename__="alerts"
    id=Column(Integer,primary_key=True); facility_id=Column(Integer,ForeignKey("facilities.id"),nullable=True); batch_id=Column(Integer,ForeignKey("batches.id"),nullable=True)
    kind=Column(String); severity=Column(String); message=Column(Text); state=Column(String,default="UNREAD"); created_at=Column(DateTime,default=datetime.utcnow)
class AuditLog(Base):
    __tablename__="audit_logs"
    id=Column(Integer,primary_key=True); actor=Column(String); action=Column(String); entity=Column(String); entity_id=Column(Integer); detail=Column(Text); created_at=Column(DateTime,default=datetime.utcnow)
class TemperatureReading(Base):
    __tablename__="temperature_readings"
    id=Column(Integer,primary_key=True); batch_id=Column(Integer,ForeignKey("batches.id")); temperature=Column(Float); simulated=Column(Boolean,default=True); created_at=Column(DateTime,default=datetime.utcnow)
class Consumption(Base):
    __tablename__="consumption"
    id=Column(Integer,primary_key=True); batch_id=Column(Integer,ForeignKey("batches.id")); day=Column(Date); quantity=Column(Float)
class User(Base):
    __tablename__="users"
    id=Column(Integer,primary_key=True); username=Column(String,unique=True); role=Column(String); password_hash=Column(String)

class BatchScan(Base):
    __tablename__="batch_scans"
    id=Column(Integer,primary_key=True); batch_id=Column(Integer,ForeignKey("batches.id")); method=Column(String); actor=Column(String); created_at=Column(DateTime,default=datetime.utcnow)

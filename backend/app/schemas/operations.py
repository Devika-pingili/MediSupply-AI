from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, Field


class TransferCreate(BaseModel):
    source_facility_id: int
    destination_facility_id: int
    medicine_id: int
    batch_id: int
    quantity: int = Field(..., gt=0)
    decision_notes: Optional[str] = None
    recommended_by_engine: bool = False
    idempotency_key: Optional[str] = Field(default=None, max_length=100)


class TransferTransitionRequest(BaseModel):
    decision_notes: Optional[str] = None


class TransferHistoryOut(BaseModel):
    id: int
    from_status: Optional[str] = None
    to_status: str
    changed_by_username: Optional[str] = None
    notes: Optional[str] = None
    changed_at: datetime


class TransferOut(BaseModel):
    id: int
    transfer_code: str
    source_facility_id: int
    source_facility_name: str
    destination_facility_id: int
    destination_facility_name: str
    medicine_id: int
    medicine_name: str
    batch_id: int
    batch_number: str
    quantity: int
    status: str
    estimated_transit_days: float
    estimated_delivery_date: Optional[date] = None
    recommended_by_engine: bool
    decision_notes: Optional[str] = None
    tracking_disclaimer: str = "Simulated/illustrative transit schedule (no live GPS telemetry)"
    created_at: datetime
    updated_at: datetime
    history: List[TransferHistoryOut] = []


class ProcurementCreate(BaseModel):
    facility_id: int
    medicine_id: int
    supplier_id: Optional[int] = None
    quantity_ordered: int = Field(..., gt=0)
    urgency: str = "High"
    notes: Optional[str] = None


class ProcurementStatusUpdate(BaseModel):
    status: str
    batch_number: Optional[str] = None
    expiry_date: Optional[date] = None
    notes: Optional[str] = None


class ColdChainReadingCreate(BaseModel):
    batch_id: int
    temperature_c: float
    min_threshold_c: Optional[float] = None
    max_threshold_c: Optional[float] = None


class ColdChainInspectionCreate(BaseModel):
    batch_id: int
    inspection_result: str = Field(..., pattern="^(PASS|FAIL|CONDITIONAL)$")
    notes: str = Field(..., min_length=3)
    release_from_hold: bool = False


class ScanRecordRequest(BaseModel):
    code: str = Field(..., min_length=2, max_length=120)
    scan_method: str = Field(default="MANUAL", pattern="^(CAMERA|MANUAL)$")
    facility_id: Optional[int] = None
    notes: Optional[str] = None


class ScenarioSimulationRequest(BaseModel):
    facility_id: Optional[int] = None
    medicine_id: Optional[int] = None
    demand_change_pct: float = Field(default=0.0, ge=-80.0, le=300.0)
    procurement_delay_days: int = Field(default=0, ge=0, le=60)
    transport_delay_days: int = Field(default=0, ge=0, le=30)
    sudden_stock_reduction_pct: float = Field(default=0.0, ge=0.0, le=95.0)
    offline_facility_id: Optional[int] = None


class AssistantQueryRequest(BaseModel):
    message: str = Field(..., min_length=2, max_length=2000)
    facility_id: Optional[int] = None

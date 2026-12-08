from datetime import date, datetime
from typing import Optional
from pydantic import BaseModel, Field


class FacilityOut(BaseModel):
    id: int
    code: str
    name: str
    facility_type: str
    city: str
    region: str
    x_coord: float
    y_coord: float
    storage_capacity: int
    cold_storage_enabled: bool
    contact_name: Optional[str] = None
    contact_phone: Optional[str] = None

    model_config = {"from_attributes": True}


class SupplierOut(BaseModel):
    id: int
    code: str
    name: str
    contact_email: Optional[str] = None
    phone: Optional[str] = None
    default_lead_time_days: int
    reliability_score: float

    model_config = {"from_attributes": True}


class MedicineCreate(BaseModel):
    sku: str = Field(..., min_length=2, max_length=40)
    name: str = Field(..., min_length=2, max_length=140)
    generic_name: str = Field(..., min_length=2, max_length=140)
    category: str = Field(..., min_length=2, max_length=80)
    dosage_form: str = Field(..., min_length=2, max_length=60)
    unit: str = Field(default="units", max_length=40)
    requires_cold_chain: bool = False
    min_temp_c: Optional[float] = None
    max_temp_c: Optional[float] = None
    unit_cost: float = Field(default=1.0, ge=0.0)
    is_critical: bool = False
    description: Optional[str] = None


class MedicineUpdate(BaseModel):
    name: Optional[str] = None
    generic_name: Optional[str] = None
    category: Optional[str] = None
    dosage_form: Optional[str] = None
    unit: Optional[str] = None
    requires_cold_chain: Optional[bool] = None
    min_temp_c: Optional[float] = None
    max_temp_c: Optional[float] = None
    unit_cost: Optional[float] = Field(default=None, ge=0.0)
    is_critical: Optional[bool] = None
    description: Optional[str] = None


class MedicineOut(BaseModel):
    id: int
    sku: str
    name: str
    generic_name: str
    category: str
    dosage_form: str
    unit: str
    requires_cold_chain: bool
    min_temp_c: Optional[float] = None
    max_temp_c: Optional[float] = None
    unit_cost: float
    is_critical: bool
    description: Optional[str] = None

    model_config = {"from_attributes": True}


class BatchCreate(BaseModel):
    batch_number: str = Field(..., min_length=3, max_length=64)
    medicine_id: int
    facility_id: int
    supplier_id: Optional[int] = None
    quantity: int = Field(..., gt=0)
    manufacture_date: date
    expiry_date: date
    received_date: Optional[date] = None
    unit_cost: Optional[float] = Field(default=None, ge=0.0)


class BatchStockAdjust(BaseModel):
    delta: int = Field(..., description="Positive to add stock, negative to reduce stock")
    notes: Optional[str] = None


class BatchOut(BaseModel):
    id: int
    batch_number: str
    medicine_id: int
    medicine_name: Optional[str] = None
    medicine_sku: Optional[str] = None
    facility_id: int
    facility_name: Optional[str] = None
    facility_code: Optional[str] = None
    supplier_id: Optional[int] = None
    supplier_name: Optional[str] = None
    quantity: int
    reserved_quantity: int
    available_quantity: int
    initial_quantity: int
    manufacture_date: date
    expiry_date: date
    received_date: date
    unit_cost: float
    status: str
    hold_reason: Optional[str] = None
    qr_code_token: str
    barcode_value: str
    days_to_expiry: int
    fefo_rank: Optional[int] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ConfigUpdate(BaseModel):
    facility_id: int
    medicine_id: int
    safety_stock: int = Field(..., ge=0)
    daily_consumption_rate: float = Field(..., gt=0)
    reorder_lead_time_days: int = Field(..., ge=1)
    supplier_id: Optional[int] = None

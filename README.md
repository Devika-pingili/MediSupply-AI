# MediSupply AI

> **Note:** This application uses **synthetic demonstration data** (5 facilities, 18 medicines, ~91 batches) and demo role headers. It is not connected to real hospital systems, patient records, or live IoT sensors, and its outputs are operational estimates rather than clinical decisions.

## 1. Project Introduction
MediSupply AI is a healthcare supply-chain intelligence and inventory management platform designed to help multi-facility medical networks monitor stock levels, prevent stockouts, reduce expiry waste, and coordinate inter-facility medicine transfers.

## 2. Problem Statement
Healthcare networks frequently experience simultaneous **stockouts** at high-demand clinics and **expiry waste** at overstocked facilities due to fragmented visibility, manual transfer workflows, and reactive procurement.

## 3. Proposed Solution
MediSupply AI centralizes batch-level inventory tracking, deterministic risk scoring, FEFO (First-Expired-First-Out) dispatch, smart redistribution planning, 7/14/30-day inventory forecasting, and urgency-ranked procurement prioritization in a single dashboard.

## 4. Key Features
- **Overview Dashboard**: Real-time KPIs, facility stock distribution, and risk summaries.
- **Multi-Facility Inventory & Batch Management**: Track batches, safety stock, daily consumption, and expiry dates.
- **Stockout & Expiry Risk Intelligence**: Automated risk classification (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`, `EXPIRED`).
- **Transfer Lifecycle Management**: Full `PENDING -> APPROVED -> DISPATCHED -> IN_TRANSIT -> DELIVERED` workflow with single-deduction inventory consistency and rollback safety.
- **FEFO, QR & Barcode Lookup**: Batch-level QR/barcode generation and scan logging.
- **Simulated Cold-Chain Monitoring**: Synthetic temperature excursion tracking.
- **What-If Simulator, Assistant & PDF Reports**: Scenario modeling, rule-based supply assistant, and ReportLab PDF exports.
- **Alerts & Audit Trail**: Actionable alerts and immutable audit logging.

## 5. New Features Implemented
1. **Smart Redistribution Planner (`GET /api/redistribution/smart`)**:
   - Matches donor surplus with recipient need using facility and medicine names, safety stock, transport duration, and expiry safety buffers.
   - Deduplicates against active transfers and supports one-click **Convert to Transfer**.
2. **Deterministic Inventory Forecasting (`GET /api/forecast`)**:
   - Projects 7, 14, and 30-day stock levels and estimated stockout dates using current quantity and daily consumption without mutating stored inventory.
   - Visualizes top at-risk medicines with Recharts.
3. **Smart Procurement Prioritization (`GET /api/procurement/smart`)**:
   - Ranks reorder needs by urgency (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`) factoring in safety stock, daily consumption, supplier lead time, expiry, and available redistribution, with human-readable explanations.

## 6. Technology Stack
- **Frontend**: React, Vite, Recharts, Lucide React, CSS
- **Backend**: Python, FastAPI, SQLAlchemy, SQLite, ReportLab
- **Testing**: Pytest

## 7. System Architecture
- **Frontend (`frontend/src/main.jsx`)**: Single-page React application communicating with FastAPI over REST (`/api/*`) using demo role headers (`X-Demo-Role`, `X-Demo-User`).
- **Backend (`backend/app/main.py`)**: FastAPI application with SQLAlchemy ORM (`models.py`), deterministic supply-chain logic (`logic.py`), and SQLite persistence (`database/__init__.py`).

## 8. Backend Setup
```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

## 9. Frontend Setup
```powershell
cd frontend
npm install
npm run dev
```

## 10. Environment Configuration
- `DATABASE_URL` (optional): Defaults to `sqlite:///./medisupply.db`.
- No external API keys or production secrets are required for the synthetic demo.

## 11. API Overview
- `GET /api/health` — Service health check
- `GET /api/dashboard` — Overview metrics
- `GET /api/batches`, `POST /api/batches` — Batch inventory
- `GET /api/intelligence` — Stockout, expiry, redistribution, procurement
- `GET /api/redistribution/smart` — Enriched redistribution planner
- `GET /api/forecast` — 7/14/30-day deterministic stock projections
- `GET /api/procurement/smart` — Urgency-ranked procurement recommendations
- `GET /api/transfers`, `POST /api/transfers`, `POST /api/transfers/{tid}/action` — Transfer lifecycle
- `GET /api/alerts`, `GET /api/audit`, `GET /api/reports/{kind}` — Alerts, audit trail, PDF reports

## 12. Testing Instructions
```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest
```

## 13. Demo Instructions
1. Start the backend on `http://localhost:8000` and frontend on `http://localhost:5173`.
2. Use the role switcher in the UI (`ADMIN`, `FACILITY_MANAGER`, `PROCUREMENT_OFFICER`, `INVENTORY_OFFICER`) to test role-specific demo workflows.
3. Visit **Intelligence** / **Redistribution** to convert a smart recommendation into a transfer, and **Forecasting** to inspect 7/14/30-day projections.

## 14. Known Limitations
- Uses synthetic demonstration data and demo role headers (not production authentication).
- Only available, positive-quantity batches with a non-expired expiry date contribute to usable stock. Zero-stock batches remain visible as stockout and redistribution need signals; expired and undated quantities are excluded from usable inventory.
- Transfer reservation uses ordered facility-row locks on databases that support `SELECT ... FOR UPDATE` (including PostgreSQL). SQLite ignores these row locks, so SQLite tests do not establish concurrent reservation safety.
- Cold-chain readings are simulated (`simulated=True`), not live IoT sensor feeds.
- Forecasts and procurement recommendations are deterministic operational estimates, not clinical decisions.

## 15. Future Improvements
- Production JWT/OAuth2 authentication and RBAC.
- Real-time IoT cold-chain webhook integration.
- Multi-horizon seasonal demand forecasting.

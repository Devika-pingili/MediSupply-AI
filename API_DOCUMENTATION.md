# API documentation
Interactive OpenAPI is available at `/docs` when the backend is running.

All write endpoints accept demo headers `X-Demo-User` and `X-Demo-Role`. Supported roles: ADMIN, FACILITY_MANAGER, PROCUREMENT_OFFICER, INVENTORY_OFFICER. These are for local demonstration only.

See README API overview. JSON request examples:
- Create batch: `POST /api/batches` with `medicine_id`, `facility_id`, `batch_number`, `quantity`, `expiry_date` (`YYYY-MM-DD`), optional safety/consumption/supplier/lead-time fields.
- Create transfer: `POST /api/transfers` with `batch_id`, `donor_id`, `recipient_id`, `quantity`, optional `transport_days`, `expiry_buffer_days`.
- Transition: `POST /api/transfers/{id}/action` with `action` (`APPROVE`, `DISPATCH`, `IN_TRANSIT`, `DELIVER`, `REJECT`, `CANCEL`) and optional `note`.
- Simulate temperature: `POST /api/temperature` with `batch_id`, `temperature`.
- Release held batch: `POST /api/batches/{id}/release` with mandatory `inspection_note`.
\n- QR/barcode: `GET /api/batches/{id}/qr`, `GET /api/batches/{id}/barcode`; manual lookup `GET /api/scan/{batch_number}`; history `GET /api/scans`.\n- Cold-chain history: `GET /api/temperature/{batch_id}` (readings are labelled simulated).\n
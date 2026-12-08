# Architecture
React/Vite frontend calls FastAPI REST endpoints. FastAPI uses SQLAlchemy sessions against SQLite by default (PostgreSQL supported via `DATABASE_URL`). Domain calculations live in `app/logic.py`; persistence entities live in `app/models.py`; authorization demo checks live in `app/security.py`.

Core flow: batch inventory → deterministic stock/expiry metrics → redistribution candidates → transfer validation → approval-time deduction → dispatch/transit → delivery stock receipt. Audit and transfer event records capture changes. Scenario simulation is read-only. Cold-chain simulator marks out-of-range sensitive batches HOLD pending inspection.

Production hardening required: Alembic migrations, signed authentication, concurrency/row-lock strategy, idempotency keys, stronger transfer reservation/rollback policy, comprehensive integration tests, operational monitoring, backup/restore, secrets management and security review.

# Deployment preparation
Frontend: `cd frontend; npm ci; npm run build`; deploy `dist` to Vercel.
Backend: deploy `backend` as a Render Python service with `pip install -r requirements.txt` and `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
Database: provision PostgreSQL and set `DATABASE_URL`. Configure exact CORS origin, secrets, HTTPS, migrations and production authentication. This repository has not been deployed or live-verified.

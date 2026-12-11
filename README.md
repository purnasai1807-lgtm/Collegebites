# CollegeBites

CollegeBites is a campus cafeteria ordering and operations platform with a customer web app, an Expo mobile app, and a FastAPI backend. Staff and campus owners use the same API and business rules for ordering, kitchen operations, pickup, inventory, and reporting.

## Repository layout

- `backend/` — FastAPI API, SQLAlchemy models, Alembic migrations, and pytest suite.
- `frontend/` — React, TypeScript, and Vite web app.
- `mobile/` — Expo Router and React Native app for Android, iOS, and web.
- `print-agent/` — local ESC/POS printing service.
- `docs/` — architecture, operations, deployment, and readiness documentation.
- `performance-testing/` — k6 load-test scripts and stored results.

## Local development

### Backend

Requires a Python version supported by the backend dependencies, PostgreSQL, and the settings described in `backend/.env.example`.

```powershell
cd backend
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
# Configure DATABASE_URL and required local settings in .env.
alembic upgrade head
uvicorn app.main:app --reload
```

### Web app

```powershell
cd frontend
npm ci
npm run dev
```

### Mobile app

```powershell
cd mobile
npm ci
Copy-Item .env.example .env
# Set EXPO_PUBLIC_API_URL to the reachable backend URL.
npm run start
```

For detailed environment, migration, deployment, and smoke-test instructions, see [the deployment guide](docs/DEPLOYMENT_GUIDE.md). For current validation evidence and known release blockers, see [the production engineering report](docs/PRODUCTION_ENGINEERING_UPGRADE_REPORT.md).

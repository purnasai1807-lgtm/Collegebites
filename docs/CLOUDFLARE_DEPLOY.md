# Deploying CollegeBites on Cloudflare

This repository is currently configured for the **Cloudflare Workers Free plan**:
one Worker (`collegebites`) serves the latest Vite React frontend via **Workers Static Assets**
and reverse-proxies `/api/*`, `/health`, `/health/*`, `/docs*`, `/redoc*`, and `/openapi.json`
to the live FastAPI backend specified by `BACKEND_ORIGIN` (default:
`https://collegebites-smart-campus.vercel.app`).

## Deploy from your computer (Node 22+)
```powershell
cmd /c "npm ci"
# Build frontend with same-origin API calls (do NOT set VITE_API_BASE_URL)
$env:VITE_RAZORPAY_KEY_ID = "<your-razorpay-key-id>"
Push-Location frontend
node ./node_modules/typescript/bin/tsc -b
node ./node_modules/vite/bin/vite.js build
Pop-Location
# Validate & deploy
node ./node_modules/wrangler/bin/wrangler.js deploy --dry-run
node ./node_modules/wrangler/bin/wrangler.js login
node ./node_modules/wrangler/bin/wrangler.js deploy
```

## Runtime configuration
- `BACKEND_ORIGIN` (in `wrangler.jsonc` `vars` or Worker Settings > Variables):
  origin URL of the FastAPI backend (no trailing slash).
- `observability.enabled` and `observability.traces.enabled` are both enabled for logs & traces.
- Security and cache headers are served from `frontend/public/_headers`.

## Upgrading to full self-hosted FastAPI on Cloudflare Containers (Paid plan)
Running the FastAPI backend directly inside Cloudflare Containers (`backend/Dockerfile`)
requires a **Cloudflare Workers Paid plan** ($5/month + container usage).
If you upgrade later, restore the `@cloudflare/containers` class, `containers`, `durable_objects`,
`migrations`, and hourly `triggers` blocks in `wrangler.jsonc` and `cloudflare/worker.js`,
and configure all backend secrets (`DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `SECRET_KEY`,
`QR_SIGNING_SECRET`, `CRON_SECRET`, `RAZORPAY_*`, etc.) on the Worker.

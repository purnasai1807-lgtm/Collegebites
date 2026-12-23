# Deploying CollegeBites on Cloudflare

One Worker serves the React app and forwards `/api`, `/health`, `/docs`, `/redoc` and
`/openapi.json` to the FastAPI backend running in a Cloudflare Container.

**Requires:** Workers Paid plan (from $5/month, plus container usage). Your existing
PostgreSQL (Neon) and Redis (Upstash) stay as they are.

## Option A: from GitHub (no local Docker)
1. Push this project to GitHub.
2. Cloudflare dashboard > Workers & Pages > Create > import the repository.
3. Worker name: `collegebites`. Root directory: `/`.
   Build command: `npm run build`. Deploy command: `npx wrangler deploy`.
4. Under build variables, add `VITE_RAZORPAY_KEY_ID` (and any other `VITE_*` you used
   on Vercel). Do not set `VITE_API_BASE_URL`.
5. Deploy, then add the runtime variables below and redeploy.

## Option B: from your computer (Docker Desktop running, Node 22+)
    npm install
    npx wrangler login
    npm run build
    npm run deploy

## Runtime variables (Worker > Settings > Variables and Secrets)
Copy the values from Vercel. Add all of them as type **Secret**.

Required (the backend will not start in production without valid values):
- `DATABASE_URL`, `DATABASE_URL_UNPOOLED`
- `SECRET_KEY`, `QR_SIGNING_SECRET`, `CRON_SECRET` (32+ characters each)
- `RAZORPAY_KEY_ID` (must be `rzp_live_...`), `RAZORPAY_KEY_SECRET`,
  `RAZORPAY_WEBHOOK_SECRET`, `RAZORPAY_TEST_MODE=false`
- `PUBLIC_BASE_URL`, `PUBLIC_FRONTEND_URL`, `API_BASE_URL`, `CORS_ORIGINS`:
  your new address, e.g. `https://collegebites.<your-subdomain>.workers.dev`

Recommended: `REDIS_URL`, `BACKUP_ENCRYPTION_KEY`, plus your email and VAPID settings.

Keep `SECRET_KEY` and `QR_SIGNING_SECRET` identical to Vercel, otherwise users are
logged out and issued QR codes stop working. Vercel hides some "sensitive" values;
if you cannot read one, generate a new one.

For test keys, set `ENVIRONMENT=staging` to skip the production checks.

## After deploying
1. Open `/health`, then `/health/ready`.
2. Razorpay dashboard: change the webhook URL to the new domain.
3. Place a test order and check live order updates.
4. Pause the Vercel project so its hourly job does not also run.

## Behaviour to know
- The container sleeps after 15 idle minutes; the next request takes longer.
  The hourly maintenance job also wakes it.
- One `basic` instance (1/4 vCPU, 1 GiB) is configured. For more load, raise
  `instance_type` in `wrangler.jsonc`. Keep `max_instances` at 1, because live
  updates are held in process memory.
- The container disk is temporary. Do not rely on local backup files.
- Wrangler may warn about legacy container scheduling; it does not block deployment.

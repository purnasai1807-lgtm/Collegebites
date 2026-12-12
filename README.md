# CollegeBites

## Smart Campus Cafeteria Management Platform

CollegeBites is a proprietary React/Vite PWA and Expo Android application backed by FastAPI, PostgreSQL/Neon and Redis.

### Features

- Digital menu, cart and checkout
- Razorpay server-authorized payments
- Customer and kitchen QR workflows
- Counter 1 and Counter 2 kitchen operations
- Pickup, receipt and owner dashboard workflows
- Offline-safe cached browsing and synchronization
- Persistent receipt print queue and local print agents

### Technology

| Component | Technology |
|---|---|
| Web | React, TypeScript, Vite, Tailwind |
| Mobile | Expo, React Native |
| Backend | Python, FastAPI |
| Database | PostgreSQL / Neon |
| Cache | Redis / in-process fallback |
| Payments | Razorpay |
| Testing | Vitest, Pytest, k6 |

### Development

```powershell
cd frontend
npm run dev

cd ../backend
py -3.13 -m uvicorn app.main:app --reload
```

See `DEPLOYMENT_AND_ROLLBACK_GUIDE.md` and `PERFORMANCE_TESTING_GUIDE.md` for operations.

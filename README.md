# CollegeBites

## Smart Campus Cafeteria Management Platform

<<<<<<< integrate-collegebites-upload
CollegeBites is a proprietary React/Vite PWA and Expo Android application backed by FastAPI, PostgreSQL/Neon and Redis.
=======
CollegeBites is a smart digital cafeteria platform designed to modernize campus food services through seamless food ordering, secure payments, QR-based pickup, kitchen management, and intelligent analytics.

Our goal is to make campus cafeteria operations faster, smarter, and more efficient through technology.
>>>>>>> main

### Features

<<<<<<< integrate-collegebites-upload
- Digital menu, cart and checkout
- Razorpay server-authorized payments
- Customer and kitchen QR workflows
- Counter 1 and Counter 2 kitchen operations
- Pickup, receipt and owner dashboard workflows
- Offline-safe cached browsing and synchronization
- Persistent receipt print queue and local print agents
=======
- **Digital Food Ordering** — Browse menus, manage carts, and place orders.
- **Secure Payments** — Payment processing and server-side verification.
- **QR-Based Pickup** — Digital tokens and secure QR verification.
- **Kitchen Management** — Real-time order processing and status updates.
- **Counter Management** — Workload distribution across cafeteria counters.
- **Inventory Management** — Stock tracking and food availability.
- **Owner Dashboard** — Revenue, sales, operational analytics, and reports.
- **AI-Powered Analytics** — Food demand forecasting and business insights.
- **Mobile Application** — Convenient access through Android.
>>>>>>> main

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

<<<<<<< integrate-collegebites-upload
### Development

```powershell
cd frontend
npm run dev

cd ../backend
py -3.13 -m uvicorn app.main:app --reload
```

See `DEPLOYMENT_AND_ROLLBACK_GUIDE.md` and `PERFORMANCE_TESTING_GUIDE.md` for operations.
=======
## 🏗️ System Architecture

CollegeBites follows a centralized backend architecture connecting web and mobile applications to shared APIs, database services, payment processing, and cafeteria operations.

This architecture supports consistent data management and coordinated operations across customer, kitchen, pickup, and administrative interfaces.

## 🎯 Project Objectives

- Digitize traditional campus cafeteria operations.
- Reduce ordering and pickup delays.
- Improve operational efficiency.
- Maintain secure and consistent transactions.
- Deliver a fast and responsive user experience.

## 👥 Team & Contributors

### Team Lead, Project Lead & Primary Developer

**Purna Sai Avvaru**

GitHub: [@purnasai1807-lgtm](https://github.com/purnasai1807-lgtm)

Responsible for the overall project vision, team leadership, technical decisions, and major development activities.

Key responsibilities:
- Overall project architecture and technical leadership.
- Core backend development and API engineering.
- Major application features and system integrations.
- Database design and transaction management.
- Payment processing and QR-based order workflows.
- Performance optimization and scalability engineering.
- Security, reliability, and production hardening.
- Deployment, project documentation, and maintenance.

### Contributing Developers

**Srikar**

GitHub: [@srikark549-del](https://github.com/srikark549-del)

Contributions:
- Owner dashboard UI enhancements.
- Navigation and mobile menu improvements.
- Forecasting interface and progress-state enhancements.

**Chirra Harshini**

GitHub: [@chirraharshini4](https://github.com/chirraharshini4)

Contributions:
- Admin interface improvements.
- Business Intelligence dashboard enhancements.
- Owner dashboard file restoration and maintenance.

Team Structure

Member

Primary Responsibility

Purna Sai Avvaru

Team Leadership & Core Development

Srikar

Frontend & Owner Dashboard

Chirra Harshini

Admin UI & Business Intelligence Dashboard

## 📄 License & Copyright

Copyright © 2026 CollegeBites Project Contributors. All rights reserved.

CollegeBites is proprietary software. Unauthorized copying, modification, redistribution, or commercial use is prohibited.

Refer to the [LICENSE](LICENSE) file for the applicable licensing terms.

---

### CollegeBites
**Smarter Ordering. Faster Service. Better Campus Experience.**

Developed with dedication by the CollegeBites team.
>>>>>>> main

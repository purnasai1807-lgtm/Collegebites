import { Container, getContainer } from "@cloudflare/containers";
import { env as workerEnv } from "cloudflare:workers";

// Every Worker variable and secret (text values only) is handed to FastAPI.
const stringVars = Object.fromEntries(
  Object.entries(workerEnv).filter(([, value]) => typeof value === "string")
);

export class Backend extends Container {
  defaultPort = 8000;
  sleepAfter = "15m";
  envVars = {
    ENVIRONMENT: "production",
    UVICORN_WORKERS: "1", // WebSocket rooms live in process memory
    DB_POOL_SIZE: "5",
    DB_MAX_OVERFLOW: "10",
    ...stringVars,
    CLOUDFLARE: "1",
  };

  async fetch(request) {
    // Cold starts run a schema check against the database, so allow extra time.
    await this.startAndWaitForPorts({
      ports: this.defaultPort,
      cancellationOptions: { portReadyTimeoutMS: 60_000 },
    });
    return super.fetch(request);
  }
}

const isBackendPath = (path) =>
  path === "/health" ||
  path === "/openapi.json" ||
  ["/api/", "/health/", "/docs", "/redoc"].some((prefix) => path.startsWith(prefix));

export default {
  async fetch(request, env) {
    if (!isBackendPath(new URL(request.url).pathname)) {
      return env.ASSETS.fetch(request);
    }
    const headers = new Headers(request.headers);
    // Overwrite client-supplied values so rate limiting and audit logs see the real IP.
    const ip = request.headers.get("cf-connecting-ip");
    if (ip) headers.set("x-forwarded-for", ip);
    headers.set("x-forwarded-proto", "https");
    return getContainer(env.BACKEND).fetch(new Request(request, { headers }));
  },

  // Replaces the Vercel hourly schedule.
  async scheduled(_event, env) {
    const response = await getContainer(env.BACKEND).fetch(
      new Request("http://backend/api/v1/admin/maintenance/run", {
        method: "POST",
        headers: { authorization: `Bearer ${env.CRON_SECRET}` },
      })
    );
    if (!response.ok) throw new Error(`Maintenance failed: HTTP ${response.status}`);
  },
};

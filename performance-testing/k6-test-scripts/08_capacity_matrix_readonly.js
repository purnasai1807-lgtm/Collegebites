import http from "k6/http";
import { sleep } from "k6";
import { Counter, Rate, Trend } from "k6/metrics";

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8010";
const PEAK_VUS = parseInt(__ENV.PEAK_VUS || "2000", 10);
const DURATION = __ENV.DURATION || "2m";

export const httpErrors = new Counter("http_errors");
export const mixedErrorRate = new Rate("mixed_error_rate");
export const browseLatency = new Trend("browse_latency", true);
export const orderReadLatency = new Trend("order_read_latency", true);

export const options = {
  scenarios: {
    mixed_capacity: {
      executor: "ramping-arrival-rate",
      startRate: 10,
      timeUnit: "1s",
      preAllocatedVUs: Math.min(500, PEAK_VUS),
      maxVUs: PEAK_VUS,
      stages: [
        { target: Math.max(20, Math.floor(PEAK_VUS * 0.05)), duration: "15s" },
        { target: Math.max(50, Math.floor(PEAK_VUS * 0.125)), duration: "20s" },
        { target: Math.max(100, Math.floor(PEAK_VUS * 0.25)), duration: "20s" },
        { target: Math.max(200, Math.floor(PEAK_VUS * 0.5)), duration: "20s" },
        { target: PEAK_VUS, duration: DURATION },
        { target: 0, duration: "15s" },
      ],
    },
  },
  thresholds: {
    http_req_failed: ["rate<0.01"],
    http_req_duration: ["p(95)<500", "p(99)<1000"],
  },
};

export default function () {
  const roll = Math.random();
  let res;
  if (roll < 0.55) {
    res = http.get(`${BASE_URL}/api/v1/canteens`, {
      timeout: "15s",
      tags: { group: "canteens" },
    });
    browseLatency.add(res.timings.duration);
  } else if (roll < 0.75) {
    res = http.get(`${BASE_URL}/api/v1/pickup/public-board`, {
      timeout: "15s",
      tags: { group: "public_board" },
    });
    browseLatency.add(res.timings.duration);
  } else if (roll < 0.90) {
    res = http.get(`${BASE_URL}/health/ready`, {
      timeout: "15s",
      tags: { group: "health" },
    });
    browseLatency.add(res.timings.duration);
  } else {
    res = http.get(`${BASE_URL}/api/v1/canteens`, {
      timeout: "15s",
      tags: { group: "menu_read" },
    });
    orderReadLatency.add(res.timings.duration);
  }

  const failed = res.status === 0 || res.status >= 400;
  mixedErrorRate.add(failed);
  if (failed) httpErrors.add(1);
  sleep(0.2 + Math.random() * 0.5);
}

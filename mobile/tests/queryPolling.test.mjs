import assert from "node:assert/strict";
import { test } from "node:test";
import {
  getActiveOrdersPollingInterval,
  hasActiveOrder,
  MOBILE_POLLING_INTERVALS,
} from "../src/utils/queryPolling.ts";

test("active orders are polled only while online and a live order exists", () => {
  assert.equal(getActiveOrdersPollingInterval([], true), false);
  assert.equal(getActiveOrdersPollingInterval([{ status: "COMPLETED" }], true), false);
  assert.equal(getActiveOrdersPollingInterval([{ status: "PREPARING" }], true), MOBILE_POLLING_INTERVALS.activeOrders);
  assert.equal(getActiveOrdersPollingInterval([{ status: "READY" }], true), MOBILE_POLLING_INTERVALS.activeOrders);
  assert.equal(getActiveOrdersPollingInterval([{ status: "PREPARING" }], false), false);
});

test("malformed cached order data never enables polling", () => {
  assert.equal(getActiveOrdersPollingInterval(null, true), false);
  assert.equal(getActiveOrdersPollingInterval([null, {}, { status: 12 }], true), false);
  assert.equal(hasActiveOrder([{ status: "PREPARING" }]), true);
  assert.equal(hasActiveOrder([{ status: "COMPLETED" }]), false);
});

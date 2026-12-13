import test from "node:test";
import assert from "node:assert/strict";

import {
  classifyMobileConnectivity,
  isPrivateLanAddress,
  stripSensitiveMobileFields,
} from "../src/utils/connectivity.ts";

test("classifies ONLINE, LOCAL_NETWORK_ONLY, and COMPLETELY_OFFLINE accurately", () => {
  assert.equal(
    classifyMobileConnectivity({ cloudReachable: true, localLanReachable: true }),
    "ONLINE"
  );
  assert.equal(
    classifyMobileConnectivity({ cloudReachable: false, localLanReachable: true }),
    "LOCAL_NETWORK_ONLY"
  );
  assert.equal(
    classifyMobileConnectivity({ cloudReachable: false, localLanReachable: false }),
    "COMPLETELY_OFFLINE"
  );
});

test("detects campus private LAN addresses without confusing public cloud domains", () => {
  assert.equal(isPrivateLanAddress("http://192.168.1.42:8000/api/v1"), true);
  assert.equal(isPrivateLanAddress("http://10.10.2.5:8000/api/v1"), true);
  assert.equal(isPrivateLanAddress("http://127.0.0.1:8000/api/v1"), true);
  assert.equal(isPrivateLanAddress("https://collegebites.vercel.app/api/v1"), false);
});

test("strips sensitive payment and auth credentials before persisting mobile offline snapshots", () => {
  const sanitized = stripSensitiveMobileFields({
    order_number: "CB-2026-001",
    pickup_token: "A101",
    razorpay_signature: "sig_secret",
    razorpay_key_id: "rzp_live_123",
    cvv: "999",
    nested: { card_number: "4111", item_name: "Masala Dosa" },
  });
  assert.equal(sanitized.order_number, "CB-2026-001");
  assert.equal("razorpay_signature" in sanitized, false);
  assert.equal("razorpay_key_id" in sanitized, false);
  assert.equal("cvv" in sanitized, false);
  assert.equal("card_number" in sanitized.nested, false);
  assert.equal(sanitized.nested.item_name, "Masala Dosa");
});

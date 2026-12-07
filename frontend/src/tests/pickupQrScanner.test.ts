import { describe, expect, it } from "vitest";
import { formatVerificationHeadline, isLikelyOrderQrPayload } from "../pages/pickup/PickupScannerPage";

describe("Customer Pickup QR Scanner payload detection & status mapping", () => {
  it("detects CBQR, CBK, and deep-link #token= payloads regardless of active tab mode", () => {
    expect(isLikelyOrderQrPayload("CBQR.abc123_XYZ.0123456789abcdef01234567")).toBe(true);
    expect(isLikelyOrderQrPayload("https://collegebites-smart-campus.vercel.app/pickup/verify#token=CBQR.abc.def")).toBe(true);
    expect(isLikelyOrderQrPayload("/pickup/verify?token=CBQR.abc.def")).toBe(true);
    expect(isLikelyOrderQrPayload("CBK.kitchenraw.0123456789abcdef")).toBe(true);
    expect(isLikelyOrderQrPayload("A001")).toBe(false);
    expect(isLikelyOrderQrPayload("CB-20261207-000001")).toBe(false);
  });

  it("maps all canonical QR verification outcomes to clear staff headlines", () => {
    expect(formatVerificationHeadline({ verification_status: "VALID", result_code: "VALID_ORDER", can_handover: true })).toEqual({
      badgeLabel: "VALID",
      title: "Order Verified & Ready for Pickup",
      tone: "emerald",
    });
    expect(formatVerificationHeadline({ verification_status: "NOT_READY", result_code: "ORDER_NOT_READY", can_handover: false })).toEqual({
      badgeLabel: "NOT_READY",
      title: "Order Still Being Prepared — Collection Blocked",
      tone: "amber",
    });
    expect(formatVerificationHeadline({ verification_status: "EXPIRED", result_code: "EXPIRED", can_handover: false })).toEqual({
      badgeLabel: "EXPIRED",
      title: "QR 30-Minute Validity Ended",
      tone: "amber",
    });
    expect(formatVerificationHeadline({ verification_status: "ALREADY_COLLECTED", result_code: "ALREADY_COLLECTED", can_handover: false })).toEqual({
      badgeLabel: "ALREADY_COLLECTED",
      title: "Order Already Handed Over — Duplicate Blocked",
      tone: "red",
    });
    expect(formatVerificationHeadline({ verification_status: "PAYMENT_FAILED", result_code: "PAYMENT_FAILED", can_handover: false })).toEqual({
      badgeLabel: "PAYMENT_FAILED",
      title: "Payment Not Verified — Reject Pickup",
      tone: "red",
    });
    expect(formatVerificationHeadline({ verification_status: "ORDER_NOT_FOUND", result_code: "ORDER_NOT_FOUND", can_handover: false })).toEqual({
      badgeLabel: "ORDER_NOT_FOUND",
      title: "No Matching Order Found",
      tone: "red",
    });
    expect(formatVerificationHeadline({ verification_status: "INVALID", result_code: "INVALID_QR", can_handover: false })).toEqual({
      badgeLabel: "INVALID",
      title: "Invalid or Revoked QR Code",
      tone: "red",
    });
  });
});

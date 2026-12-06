import { describe, expect, it } from "vitest";
import {
  NO_DATA_LABEL,
  formatCompactINR,
  formatCount,
  formatINR,
  formatMinutes,
  formatPercent,
  formatRupees,
  isCollegeOwnerUser,
} from "../OwnerFormatters";

describe("OwnerFormatters", () => {
  it("renders 'No data available' whenever numeric values are null or undefined", () => {
    expect(formatINR(null)).toBe(NO_DATA_LABEL);
    expect(formatINR(undefined)).toBe(NO_DATA_LABEL);
    expect(formatCount(null)).toBe(NO_DATA_LABEL);
    expect(formatPercent(null)).toBe(NO_DATA_LABEL);
    expect(formatMinutes(null)).toBe(NO_DATA_LABEL);
  });

  it("formats Indian rupee amounts and compact axis ticks accurately", () => {
    expect(formatINR(125000)).toBe("₹1,25,000");
    expect(formatINR(215.5)).toBe("₹215.50");
    expect(formatCompactINR(500)).toBe("₹500");
    expect(formatCompactINR(12500)).toBe("₹13k");
    expect(formatCompactINR(150000)).toBe("₹1.5L");
    expect(formatPercent(15.4, true)).toBe("+15.4%");
    expect(formatPercent(-8.2, true)).toBe("-8.2%");
    expect(formatMinutes(10.5)).toBe("10.5 min");
  });

  it("formats whole rupees without decimals", () => {
    expect(formatRupees(215.5)).toBe("₹216");
    expect(formatRupees(125000)).toBe("₹1,25,000");
    expect(formatRupees(null)).toBe(NO_DATA_LABEL);
  });

  it("identifies COLLEGE_OWNER role accurately", () => {
    expect(isCollegeOwnerUser(null)).toBe(false);
    expect(
      isCollegeOwnerUser({
        id: "1",
        full_name: "Student",
        user_kind: "customer",
        is_active: true,
        is_verified: true,
        roles: ["customer"],
        permissions: [],
      })
    ).toBe(false);
    expect(
      isCollegeOwnerUser({
        id: "2",
        full_name: "Chairman",
        user_kind: "owner",
        is_active: true,
        is_verified: true,
        roles: ["COLLEGE_OWNER"],
        permissions: ["owner_analytics:view"],
      })
    ).toBe(true);
  });
});

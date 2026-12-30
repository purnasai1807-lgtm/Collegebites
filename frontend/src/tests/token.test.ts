import { describe, expect, it } from "vitest";
import { shortToken } from "../utils/token";

describe("shortToken display formatter", () => {
  it("strips CB-YYYYMMDD- prefix and keeps 4+ digits for tokens from 0001 to infinity", () => {
    expect(shortToken("CB-20261230-0001")).toBe("0001");
    expect(shortToken("CB-20261230-001")).toBe("0001");
    expect(shortToken("CB-20261230-0042")).toBe("0042");
    expect(shortToken("CB-20261230-9999")).toBe("9999");
    expect(shortToken("CB-20261230-10000")).toBe("10000");
    expect(shortToken("CB-20261230-1000000")).toBe("1000000");
    expect(shortToken("7")).toBe("0007");
    expect(shortToken("A001")).toBe("A001");
    expect(shortToken(null)).toBe("");
    expect(shortToken("")).toBe("");
  });
});

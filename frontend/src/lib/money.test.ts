import { describe, expect, it } from "vitest";
import { avgPriceCents, fmtBps, fmtCents, fmtMoney, parseCents, parseQty } from "./money";

describe("money formatting", () => {
  it("formats cents without floating point", () => {
    expect(fmtCents(0)).toBe("0.00");
    expect(fmtCents(5)).toBe("0.05");
    expect(fmtCents(123456789)).toBe("1,234,567.89");
    expect(fmtCents(-1999)).toBe("-19.99");
    expect(fmtCents(100, { sign: true })).toBe("+1.00");
    expect(fmtMoney(-250)).toBe("-$2.50");
    expect(fmtMoney(null)).toBe("—");
  });
  it("formats basis points", () => {
    expect(fmtBps(123)).toBe("+1.23%");
    expect(fmtBps(-5)).toBe("-0.05%");
    expect(fmtBps(0)).toBe("0.00%");
  });
});

describe("parsing user input", () => {
  it("parses prices to exact cents", () => {
    expect(parseCents("0.29")).toBe(29);
    expect(parseCents("182.4")).toBe(18240);
    expect(parseCents("1,234.56")).toBe(123456);
    expect(parseCents("7")).toBe(700);
    expect(parseCents("7.")).toBe(700);
  });
  it("rejects bad prices", () => {
    for (const bad of ["", "abc", "1.234", "-1", "1e3", "1.2.3", " . "]) expect(parseCents(bad)).toBeNull();
  });
  it("parses whole-share quantities only", () => {
    expect(parseQty("10")).toBe(10);
    expect(parseQty("1,000")).toBe(1000);
    for (const bad of ["0", "1.5", "-2", "", "abc", "12345678"]) expect(parseQty(bad)).toBeNull();
  });
  it("computes display average prices", () => {
    expect(avgPriceCents(100_000, 10)).toBe(10_000);
    expect(avgPriceCents(10_001, 2)).toBe(5_001); // 5000.5 rounds half up
    expect(avgPriceCents(0, 0)).toBeNull();
  });
});

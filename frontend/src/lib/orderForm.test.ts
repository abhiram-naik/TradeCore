import { describe, expect, it } from "vitest";
import { validateOrder } from "./orderForm";

const ctx = { cash: 1_000_000, shares: 10, bestAsk: 10_000, bestBid: 9_990 };

describe("validateOrder", () => {
  it("builds a limit order body in cents", () => {
    const v = validateOrder({ side: "BUY", type: "LIMIT", price: "99.95", qty: "10", ioc: false }, ctx);
    expect(v.ok).toBe(true);
    expect(v.body).toEqual({ side: "BUY", order_type: "LIMIT", qty: 10, price_cents: 9_995, tif: "GTC" });
    expect(v.reserve).toBe(99_950);
  });
  it("rejects bad input and insufficient balance", () => {
    expect(validateOrder({ side: "BUY", type: "LIMIT", price: "1.234", qty: "1", ioc: false }, ctx).ok).toBe(false);
    expect(validateOrder({ side: "BUY", type: "LIMIT", price: "1", qty: "0", ioc: false }, ctx).ok).toBe(false);
    expect(validateOrder({ side: "BUY", type: "LIMIT", price: "1000.01", qty: "10", ioc: false }, ctx).error).toMatch(/cash/);
    expect(validateOrder({ side: "SELL", type: "LIMIT", price: "100", qty: "11", ioc: false }, ctx).error).toMatch(/shares/);
  });
  it("reserves the protection price for market buys", () => {
    const v = validateOrder({ side: "BUY", type: "MARKET", price: "", qty: "5", ioc: false }, ctx);
    expect(v.reserve).toBe(10_500 * 5);
    expect(v.body?.tif).toBe("IOC");
    expect(validateOrder({ side: "BUY", type: "MARKET", price: "", qty: "5", ioc: false }, { ...ctx, bestAsk: null }).ok).toBe(false);
  });
});

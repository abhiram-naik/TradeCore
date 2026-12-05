// Precision-safe money helpers. The API speaks integer CENTS everywhere; the UI
// never does arithmetic on floating-point prices. Parsing user input is done on
// the string, not via parseFloat, so "0.29" can never become 28.999999 cents.

const group = (s: string) => s.replace(/\B(?=(\d{3})+(?!\d))/g, ",");

/** 1234567 -> "12,345.67"; -5 -> "-0.05" */
export function fmtCents(cents: number | null | undefined, opts: { sign?: boolean } = {}): string {
  if (cents === null || cents === undefined || Number.isNaN(cents)) return "—";
  const neg = cents < 0;
  const abs = Math.abs(Math.trunc(cents));
  const s = `${group(String(Math.floor(abs / 100)))}.${String(abs % 100).padStart(2, "0")}`;
  if (neg) return `-${s}`;
  return opts.sign && cents > 0 ? `+${s}` : s;
}

/** Same as fmtCents with a currency prefix (simulated currency, shown as $). */
export function fmtMoney(cents: number | null | undefined, opts: { sign?: boolean } = {}): string {
  if (cents === null || cents === undefined) return "—";
  const s = fmtCents(cents, opts);
  return s.startsWith("-") ? `-$${s.slice(1)}` : s.startsWith("+") ? `+$${s.slice(1)}` : `$${s}`;
}

/** Parse "123", "123.4", "123.45", "1,234.50" into integer cents. Returns null if invalid
 *  or if more than two decimal places are given (prices tick in whole cents). */
export function parseCents(input: string): number | null {
  const s = input.trim().replace(/,/g, "");
  const m = /^(\d{1,9})(?:\.(\d{0,2}))?$/.exec(s);
  if (!m) return null;
  const whole = Number(m[1]);
  const frac = Number((m[2] ?? "").padEnd(2, "0"));
  const v = whole * 100 + frac;
  return Number.isSafeInteger(v) ? v : null;
}

/** Integer quantity parser: positive whole shares only. */
export function parseQty(input: string): number | null {
  const s = input.trim().replace(/,/g, "");
  if (!/^\d{1,7}$/.test(s)) return null;
  const v = Number(s);
  return v > 0 ? v : null;
}

/** Basis points -> "+1.23%" */
export function fmtBps(bps: number | null | undefined): string {
  if (bps === null || bps === undefined) return "—";
  const sign = bps > 0 ? "+" : bps < 0 ? "-" : "";
  const abs = Math.abs(bps);
  return `${sign}${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, "0")}%`;
}

export function fmtQty(q: number | null | undefined): string {
  if (q === null || q === undefined) return "—";
  return group(String(q));
}

/** Compact large numbers for KPI captions: 1.2K, 3.4M (display only). */
export function fmtCompact(n: number): string {
  return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);
}

/** Average fill price for display: notional / qty, rounded half-up to a cent. */
export function avgPriceCents(notional: number, qty: number): number | null {
  if (!qty) return null;
  return Math.floor((2 * notional + qty) / (2 * qty));
}

export function fmtTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour12: false });
}

export function fmtDateTime(iso: string): string {
  const d = new Date(iso);
  return `${d.toLocaleDateString("en-CA")} ${d.toLocaleTimeString("en-GB", { hour12: false })}`;
}

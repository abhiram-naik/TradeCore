import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import type { Book, PublicTrade, Ticker } from "../api/types";
import { wsManager } from "../api/ws";

/** Fetch JSON once per change of `deps` (and optionally on an interval). */
export function useFetch<T>(path: string | null, deps: unknown[] = [], refreshMs?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const reload = useCallback(async () => {
    if (!path) return;
    setLoading(true);
    try {
      setData(await api<T>(path));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => {
    void reload();
    if (!refreshMs) return;
    const id = window.setInterval(() => void reload(), refreshMs);
    return () => window.clearInterval(id);
  }, [reload, refreshMs]);
  return { data, error, loading, reload, setData };
}

export function useChannel<T>(channel: string | null, onData: (data: T, type?: string) => void) {
  const ref = useRef(onData);
  ref.current = onData;
  useEffect(() => {
    if (!channel) return;
    return wsManager.subscribe(channel, (m) => ref.current(m.data as T, m.type));
  }, [channel]);
}

export function useWsStatus() {
  const [up, setUp] = useState(wsManager.connected);
  useEffect(() => {
    const off = wsManager.onStatus(setUp);
    return () => {
      off();
    };
  }, []);
  return up;
}

/** Live tickers: REST snapshot, then pushed every second over the WebSocket. */
export function useTickers() {
  const { data, setData } = useFetch<{ instruments: Ticker[] }>("/api/instruments");
  useChannel<Ticker[]>("ticker", (t) => setData({ instruments: t }));
  return data?.instruments ?? null;
}

export function useBook(symbol: string, depth = 15) {
  const { data, setData } = useFetch<Book>(`/api/instruments/${symbol}/book?depth=${depth}`, [symbol]);
  useChannel<Book>(`book:${symbol}`, (b) => setData(b));
  return data;
}

export function useMarketTrades(symbol: string, limit = 40) {
  const { data, setData } = useFetch<PublicTrade[]>(`/api/instruments/${symbol}/trades?limit=${limit}`, [symbol]);
  useChannel<PublicTrade>(`trades:${symbol}`, (t) =>
    setData((prev) => [t, ...(prev ?? [])].slice(0, limit)),
  );
  return data;
}

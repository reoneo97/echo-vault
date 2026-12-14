// One backend, many frontends: every change is an event appended to this server's log
// (reviews/phone.jsonl), which Syncthing carries to the Mac where Obsidian replays it.
// Events wait in a localStorage outbox until the server confirms them, so the app works offline.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { api } from "./api";
import { load, OUTBOX_KEY, reviewDay, save, type LogEvent } from "./events";
import type { Stats } from "./types";

export type SyncStatus = "synced" | "syncing" | "offline" | "error";

interface SyncState {
  status: SyncStatus;
  pending: number;
  lastSyncedAt: number | null;
  /** Bumps whenever server data may have changed; pages refetch on it. */
  version: number;
  stats: Stats | null;
  /** Queue events; resolves true once the server has them (false if offline — they stay queued). */
  enqueue: (...events: LogEvent[]) => Promise<boolean>;
  syncNow: () => Promise<void>;
}

const SyncContext = createContext<SyncState | null>(null);

const BATCH = 50;
const POLL_MS = 60_000;
const RETRY_MS = [3_000, 10_000, 30_000, 60_000];

export function SyncProvider({ children }: { children: ReactNode }) {
  const outbox = useRef<LogEvent[]>(load<LogEvent[]>(OUTBOX_KEY, []));
  const chain = useRef<Promise<boolean>>(Promise.resolve(false));
  const retry = useRef(0);
  const retryTimer = useRef<number | undefined>(undefined);
  const [pending, setPending] = useState(outbox.current.length);
  const [status, setStatus] = useState<SyncStatus>(navigator.onLine ? "synced" : "offline");
  const [lastSyncedAt, setLastSyncedAt] = useState<number | null>(null);
  const [version, setVersion] = useState(0);
  const [stats, setStats] = useState<Stats | null>(null);

  const persist = useCallback(() => {
    save(OUTBOX_KEY, outbox.current);
    setPending(outbox.current.length);
  }, []);

  const statsJson = useRef("");
  /** Returns true when stats differ from the last fetch (something changed on another device). */
  const refreshStats = useCallback(async () => {
    const s = await api.stats(reviewDay());
    const json = JSON.stringify(s);
    const changed = statsJson.current !== "" && json !== statsJson.current;
    statsJson.current = json;
    setStats(s);
    setLastSyncedAt(Date.now());
    return changed;
  }, []);

  const flushOnce = useCallback(async (): Promise<boolean> => {
    window.clearTimeout(retryTimer.current);
    let sent = false;
    try {
      while (outbox.current.length > 0) {
        setStatus("syncing");
        const batch = outbox.current.slice(0, BATCH);
        const res = await api.postEvents(batch);
        const settled = new Set([...res.accepted, ...res.duplicates, ...res.rejected]);
        if (res.rejected.length) console.warn("server rejected events", res.rejected);
        outbox.current = outbox.current.filter((e) => !settled.has(e.id));
        persist();
        sent = true;
        if (settled.size === 0) break; // nothing settled: don't spin
      }
      retry.current = 0;
      setStatus("synced");
      setLastSyncedAt(Date.now());
    } catch {
      setStatus(navigator.onLine ? "error" : "offline");
      const delay = RETRY_MS[Math.min(retry.current++, RETRY_MS.length - 1)];
      retryTimer.current = window.setTimeout(() => void flushRef.current(), delay);
    }
    return sent;
  }, [persist]);

  // Flushes run one after another, so events queued mid-flush go out in the next pass
  const flush = useCallback((): Promise<boolean> => {
    chain.current = chain.current.catch(() => false).then(flushOnce);
    return chain.current;
  }, [flushOnce]);
  const flushRef = useRef(flush);
  flushRef.current = flush;

  const syncNow = useCallback(async () => {
    await flush();
    try {
      await refreshStats();
      if (outbox.current.length === 0) setStatus("synced");
    } catch {
      setStatus(navigator.onLine ? "error" : "offline");
    }
    setVersion((v) => v + 1);
  }, [flush, refreshStats]);

  const enqueue = useCallback(
    (...events: LogEvent[]) => {
      outbox.current = [...outbox.current, ...events];
      persist();
      return flush().then((sent) => {
        if (sent) void refreshStats().catch(() => undefined);
        return outbox.current.length === 0;
      });
    },
    [flush, persist, refreshStats],
  );

  useEffect(() => {
    void syncNow();
    const onOnline = () => void syncNow();
    const onOffline = () => setStatus("offline");
    const onVisible = () => {
      if (document.visibilityState === "visible") void syncNow();
      else void flush(); // leaving the app: get queued events out while we still can
    };
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    document.addEventListener("visibilitychange", onVisible);
    const poll = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      void flush();
      // Poll stats; anything new from other devices (Mac/Obsidian via Syncthing) shows as a change here
      refreshStats()
        .then((changed) => changed && setVersion((v) => v + 1))
        .catch(() => setStatus(navigator.onLine ? "error" : "offline"));
    }, POLL_MS);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      document.removeEventListener("visibilitychange", onVisible);
      window.clearInterval(poll);
      window.clearTimeout(retryTimer.current);
    };
  }, [flush, refreshStats, syncNow]);

  const value = useMemo(
    () => ({ status, pending, lastSyncedAt, version, stats, enqueue, syncNow }),
    [status, pending, lastSyncedAt, version, stats, enqueue, syncNow],
  );
  return <SyncContext.Provider value={value}>{children}</SyncContext.Provider>;
}

export function useSync(): SyncState {
  const ctx = useContext(SyncContext);
  if (!ctx) throw new Error("useSync outside SyncProvider");
  return ctx;
}

/** Fetch something and refetch when sync data changes (or deps change). */
export function useResource<T>(fetcher: () => Promise<T>, deps: unknown[] = [], { live = true } = {}) {
  const { version } = useSync();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    setLoading(true);
    fetcher()
      .then((d) => {
        if (!alive) return;
        setData(d);
        setError(null);
      })
      .catch((e: unknown) => alive && setError(e instanceof Error ? e.message : String(e)))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, live ? version : 0, tick]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, setData, error, loading, reload };
}

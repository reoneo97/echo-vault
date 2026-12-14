import { RefreshCw } from "lucide-react";
import { useEffect, useState } from "react";
import { useSync, type SyncStatus as Status } from "../lib/sync";
import { ago } from "../lib/format";

const LABEL: Record<Status, string> = { synced: "Synced", syncing: "Syncing…", offline: "Offline", error: "Can't reach server" };

function useNow(ms = 15_000) {
  const [, set] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => set((x) => x + 1), ms);
    return () => window.clearInterval(t);
  }, [ms]);
}

function headline(status: Status, pending: number) {
  if (pending > 0 && status !== "syncing") return `${pending} change${pending === 1 ? "" : "s"} waiting`;
  return LABEL[status];
}

/** Sidebar panel: this device ⇄ server, and when the Mac (Obsidian) last wrote. */
export function SyncPanel() {
  const { status, pending, lastSyncedAt, stats, syncNow } = useSync();
  const [busy, setBusy] = useState(false);
  useNow();
  const mac = stats?.mac_data_updated_at ?? {};
  const macTimes = Object.values(mac).map((t) => Date.parse(t));
  const macLast = macTimes.length ? Math.max(...macTimes) : null;
  const run = async () => {
    setBusy(true);
    await syncNow();
    setBusy(false);
  };
  return (
    <div className="sync">
      <div className="sync-line">
        <span className={`sync-dot ${pending > 0 && status === "synced" ? "syncing" : status}`} />
        {headline(status, pending)}
      </div>
      <div className="sync-meta">
        Server {lastSyncedAt ? ago(lastSyncedAt) : "—"}
        <br />
        Obsidian (Mac) {macLast ? ago(macLast) : "—"}
      </div>
      <button className="btn btn-sm" style={{ width: "100%" }} onClick={run} disabled={busy}>
        <RefreshCw size={14} className={busy || status === "syncing" ? "spin" : ""} /> Sync now
      </button>
    </div>
  );
}

/** Compact version for the mobile top bar. */
export function SyncPill() {
  const { status, pending, syncNow } = useSync();
  useNow();
  return (
    <button className="sync-pill" onClick={() => void syncNow()} aria-label="Sync now">
      <span className={`sync-dot ${status}`} />
      {pending > 0 ? `${pending} waiting` : LABEL[status]}
    </button>
  );
}

// Event log client side. Format: review_app/review_app/events.py. Storage keys are shared with the
// previous vanilla phone app so events queued there are still delivered after the upgrade.
export const DEVICE = "phone"; // the server's own log (reviews/phone.jsonl); it rejects any other device
const DAY_ROLLOVER_HOURS = 4;
export const OUTBOX_KEY = "ev-outbox";
const SEQ_KEY = "ev-seq";

export const RATINGS = [
  { label: "Again", quality: 0, key: "1" },
  { label: "Hard", quality: 2, key: "2" },
  { label: "Good", quality: 4, key: "3" },
  { label: "Easy", quality: 5, key: "4" },
] as const;

// Must match REASONS in review_app/events.py and plugin core/review-events.ts
export const REASONS = ["too-easy", "duplicate", "inaccurate", "vague", "not-worth-knowing", "needs-context", "great"] as const;
export type Reason = (typeof REASONS)[number];
export const MAX_COMMENT = 2000;

export interface LogEvent {
  v: 1;
  id: string;
  type: string;
  ts: string;
  day: string;
  device: string;
  seq: number;
  [k: string]: unknown;
}

export function load<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : (JSON.parse(v) as T);
  } catch {
    return fallback;
  }
}

export function save(key: string, value: unknown): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode / quota: best effort */
  }
}

const pad = (n: number) => String(n).padStart(2, "0");

/** Reviewer's local calendar day; reviews before 4am count toward the previous day. */
export function reviewDay(now = Date.now()): string {
  const d = new Date(now - DAY_ROLLOVER_HOURS * 3600e3);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function uuid(): string {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64;
  b[8] = (b[8] & 63) | 128;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

export function makeEvent(type: string, fields: Record<string, unknown>): LogEvent {
  const seq = load(SEQ_KEY, 0) + 1;
  save(SEQ_KEY, seq);
  return { v: 1, id: uuid(), type, ts: new Date().toISOString(), day: reviewDay(), device: DEVICE, seq, ...fields };
}

/** New card ids look like the plugin's (short base36), so they're unremarkable in flashcards.json. */
export function newCardId(): string {
  return `w${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
}

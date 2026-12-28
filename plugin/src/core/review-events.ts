/**
 * Review event log + replay. Must stay identical to review_app/review_app/{events,replay}.py;
 * both are checked against fixtures/replay-cases.json.
 *
 * Each device appends to its own EchoVault/reviews/<device>.jsonl (one writer per file, so
 * Syncthing never conflicts). A card's FSRS schedule is derived by replaying every device's
 * events (FSRS, see core/fsrs.ts) — the schedule fields stored on cards are a cache, never the source of truth.
 */
import { fsrsStep, passed, ratingOf } from "./fsrs";

export const EVENT_VERSION = 1;
export const DAY_ROLLOVER_HOURS = 4;
/** Triage reason tags; must match REASONS in review_app/review_app/events.py and static/app.js. */
export const REASONS = ["too-easy", "duplicate", "inaccurate", "vague", "not-worth-knowing", "needs-context", "great"] as const;
export type Reason = typeof REASONS[number];
export const MAX_COMMENT = 2000;

const TS_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/;
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;

interface EventBase {
    id: string;
    ts: number; // epoch ms
    tsRaw: string;
    day: string;
    device: string;
    seq: number;
}
export interface ReviewEventV1 extends EventBase { type: "review"; cardId: string; quality: number }
export interface UndoEventV1 extends EventBase { type: "undo"; target: string }
/** Accept/reject of a staged card from any device; see core/staged.ts. */
export interface DecisionEventV1 extends EventBase {
    type: "accept" | "reject"; cardId: string; reasons: Reason[]; comment: string;
}
/** Card create / edit / delete from any device; applied in order by core/card-events.ts. */
export interface CardEventV1 extends EventBase {
    type: "create" | "edit" | "delete"; cardId: string; fields: Record<string, unknown> | null;
}
export type LogEvent = ReviewEventV1 | UndoEventV1 | DecisionEventV1 | CardEventV1;

export const CARD_TYPES = ["qa", "mcq", "tf"] as const;
const MAX_TEXT = 10000;
const MAX_CHOICES = 8;
// Code points, like Python's len()
const text = (v: unknown, required = false) =>
    typeof v === "string" && [...v].length <= MAX_TEXT && (!required || v.trim().length > 0);
const strList = (v: unknown, lo: number, hi: number) =>
    Array.isArray(v) && v.length >= lo && v.length <= hi && v.every((x) => text(x));

/** field -> validator; mirrors CARD_FIELDS in review_app/events.py. */
export const CARD_FIELD_CHECKS: Record<string, (v: unknown) => boolean> = {
    type: (v) => (CARD_TYPES as readonly unknown[]).includes(v),
    question: (v) => text(v, true),
    answer: (v) => text(v),
    choices: (v) => strList(v, 2, MAX_CHOICES),
    correctIndex: (v) => isInt(v) && v >= 0 && v < MAX_CHOICES,
    correctValue: (v) => typeof v === "boolean",
    explanation: (v) => text(v),
    optionRationales: (v) => strList(v, 0, MAX_CHOICES),
    sourceExcerpt: (v) => text(v),
    sourceNotePath: (v) => text(v),
    tags: (v) => strList(v, 0, 50),
};

function validFields(f: unknown): f is Record<string, unknown> {
    if (typeof f !== "object" || f === null || Array.isArray(f)) return false;
    const entries = Object.entries(f);
    return entries.length > 0 && entries.every(([k, v]) => Object.prototype.hasOwnProperty.call(CARD_FIELD_CHECKS, k) && CARD_FIELD_CHECKS[k](v));
}

export interface CardSchedule {
    repetitions: number; // passing reviews in a row
    stability: number | null; // null until the first review
    difficulty: number | null;
    interval: number;
    lastReviewDay: string | null;
    due: string;
    lastReviewedAt: string | null;
    lastDevice: string | null;
    history: { date: string; quality: number }[];
}

export interface DayStats { cardsReviewed: number; correct: number; totalRating: number }

const isInt = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v);
const isStr = (v: unknown): v is string => typeof v === "string" && v.length > 0;

function isValidDay(day: string): boolean {
    if (!DAY_RE.test(day)) return false;
    const [y, m, d] = day.split("-").map(Number);
    const t = new Date(Date.UTC(y, m - 1, d));
    return t.getUTCFullYear() === y && t.getUTCMonth() === m - 1 && t.getUTCDate() === d;
}

export function parseEvent(raw: unknown): LogEvent | null {
    if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return null;
    const r = raw as Record<string, unknown>;
    if (r.v !== EVENT_VERSION) return null;
    if (!isStr(r.id) || !isStr(r.device) || !isStr(r.day) || !isValidDay(r.day) || !isInt(r.seq)) return null;
    if (typeof r.ts !== "string" || !TS_RE.test(r.ts)) return null;
    const ts = Date.parse(r.ts);
    if (Number.isNaN(ts)) return null;
    const base = { id: r.id, ts, tsRaw: r.ts, day: r.day, device: r.device, seq: r.seq };
    if (r.type === "review") {
        if (!isInt(r.quality) || r.quality < 0 || r.quality > 5 || !isStr(r.card_id)) return null;
        return { ...base, type: "review", cardId: r.card_id, quality: r.quality };
    }
    if (r.type === "undo") {
        if (!isStr(r.target)) return null;
        return { ...base, type: "undo", target: r.target };
    }
    if (r.type === "accept" || r.type === "reject") {
        if (!isStr(r.card_id)) return null;
        const reasons = r.reasons ?? [];
        const comment = r.comment ?? "";
        if (!Array.isArray(reasons) || !reasons.every((x) => (REASONS as readonly unknown[]).includes(x))) return null;
        if (typeof comment !== "string" || comment.length > MAX_COMMENT) return null;
        return { ...base, type: r.type, cardId: r.card_id, reasons: reasons as Reason[], comment };
    }
    if (r.type === "create" || r.type === "edit" || r.type === "delete") {
        if (!isStr(r.card_id)) return null;
        let fields: Record<string, unknown> | null = null;
        if (r.type === "create") {
            if (!validFields(r.card) || !("type" in r.card) || !("question" in r.card)) return null;
            fields = { ...r.card };
        } else if (r.type === "edit") {
            if (!validFields(r.fields)) return null;
            fields = { ...r.fields };
        }
        return { ...base, type: r.type, cardId: r.card_id, fields };
    }
    return null;
}

/** Parse JSONL, skipping blank, torn or invalid lines (a partial last line is normal mid-sync). */
export function parseLines(lines: string[]): LogEvent[] {
    const events: LogEvent[] = [];
    for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        let raw: unknown;
        try { raw = JSON.parse(trimmed); } catch { continue; }
        const event = parseEvent(raw);
        if (event) events.push(event);
    }
    return events;
}

export function addDays(day: string, n: number): string {
    const [y, m, d] = day.split("-").map(Number);
    return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

/** Whole days from day a to day b (YYYY-MM-DD). */
export function daysBetween(a: string, b: string): number {
    const t = (d: string) => { const [y, m, dd] = d.split("-").map(Number); return Date.UTC(y, m - 1, dd); };
    return Math.round((t(b) - t(a)) / 86400e3);
}

/** Reviewer's local calendar day; reviews before 4am count toward the previous day. */
export function reviewDay(now: Date = new Date()): string {
    const d = new Date(now.getTime() - DAY_ROLLOVER_HOURS * 3600e3);
    const pad = (x: number) => String(x).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function survivingReviews(events: LogEvent[]): ReviewEventV1[] {
    const unique = new Map<string, LogEvent>();
    for (const e of events) if (!unique.has(e.id)) unique.set(e.id, e);
    const reviews = new Map<string, ReviewEventV1>();
    for (const e of unique.values()) if (e.type === "review") reviews.set(e.id, e);
    for (const e of unique.values()) {
        if (e.type !== "undo") continue;
        const target = reviews.get(e.target);
        if (target && target.device === e.device) reviews.delete(e.target);
    }
    const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
    return [...reviews.values()].sort((a, b) =>
        a.ts - b.ts || cmp(a.device, b.device) || a.seq - b.seq || cmp(a.id, b.id));
}

/** cardCreatedDays maps card id -> creation day (YYYY-MM-DD). See replay.py for the rules. */
export function replay(
    cardCreatedDays: Record<string, string>,
    events: LogEvent[]
): { schedules: Record<string, CardSchedule>; stats: Record<string, DayStats> } {
    const schedules: Record<string, CardSchedule> = {};
    for (const [id, day] of Object.entries(cardCreatedDays)) {
        schedules[id] = {
            repetitions: 0, stability: null, difficulty: null, interval: 0, due: day,
            lastReviewDay: null, lastReviewedAt: null, lastDevice: null, history: [],
        };
    }
    const stats: Record<string, DayStats> = {};

    for (const r of survivingReviews(events)) {
        const s = (stats[r.day] ??= { cardsReviewed: 0, correct: 0, totalRating: 0 });
        s.cardsReviewed += 1;
        if (passed(r.quality)) s.correct += 1;
        s.totalRating += r.quality;

        const card = schedules[r.cardId];
        if (!card) continue;
        const pass = passed(r.quality);
        if (pass && r.day < card.due && card.lastDevice !== null && r.device !== card.lastDevice) continue;

        const memory = card.stability === null || card.difficulty === null
            ? null : { stability: card.stability, difficulty: card.difficulty };
        const elapsed = card.lastReviewDay === null ? 0 : daysBetween(card.lastReviewDay, r.day);
        const next = fsrsStep(memory, ratingOf(r.quality), elapsed);
        card.stability = next.memory.stability;
        card.difficulty = next.memory.difficulty;
        card.interval = next.interval;
        card.repetitions = pass ? card.repetitions + 1 : 0;
        card.due = addDays(r.day, next.interval);
        card.lastReviewDay = r.day;
        card.lastReviewedAt = r.tsRaw;
        card.lastDevice = r.device;
        card.history.push({ date: r.tsRaw, quality: r.quality });
    }
    return { schedules, stats };
}

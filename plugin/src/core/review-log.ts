import { Vault } from "obsidian";
import { EchoVaultSettings } from "./types";
import type { FlashcardStore } from "./store";
import {
    DayStats, LogEvent, MAX_COMMENT, Reason, addDays, parseLines, replay, reviewDay,
} from "./review-events";

export interface ReviewEntry {
    date: string;
    cardsReviewed: number;
    correct: number;
    totalRating: number;
}

/**
 * Reads every device's EchoVault/reviews/*.jsonl and appends this device's reviews to
 * reviews/<deviceName>.jsonl. Card schedules and daily stats are derived by replay.
 */
export class ReviewLog {
    private events: LogEvent[] = [];
    private stats: Record<string, DayStats> = {};
    private seq = 0;

    constructor(
        private vault: Vault,
        private settings: EchoVaultSettings
    ) {}

    private get dir(): string {
        return `${this.settings.flashcardFolderPath}/reviews`;
    }

    private get ownLog(): string {
        return `${this.dir}/${this.settings.deviceName}.jsonl`;
    }

    async load(): Promise<void> {
        const adapter = this.vault.adapter;
        this.events = [];
        if (await adapter.exists(this.dir)) {
            const { files } = await adapter.list(this.dir);
            // Includes Syncthing *.sync-conflict-* copies; dedup by event id handles overlap
            for (const path of files.filter((f) => f.endsWith(".jsonl")).sort()) {
                try {
                    this.events.push(...parseLines((await adapter.read(path)).split("\n")));
                } catch { /* unreadable mid-sync; picked up on the next load */ }
            }
        }
        const own = this.events.filter((e) => e.device === this.settings.deviceName);
        this.seq = own.reduce((max, e) => Math.max(max, e.seq), 0);
    }

    /** Recompute every card's schedule from the logs and write it onto the store's cards. */
    applyTo(store: FlashcardStore): void {
        const created: Record<string, string> = {};
        for (const card of store.getAllCards()) created[card.id] = (card.createdAt || "1970-01-01").slice(0, 10);
        const { schedules, stats } = replay(created, this.events);
        this.stats = stats;
        store.applySchedules(schedules);
    }

    /** Every parsed event from every device's log (reviews, undos, staged decisions). */
    getEvents(): LogEvent[] {
        return this.events;
    }

    private async append(fields: Record<string, unknown>, type: LogEvent["type"]): Promise<string> {
        const adapter = this.vault.adapter;
        if (!(await adapter.exists(this.dir))) await adapter.mkdir(this.dir);
        this.seq += 1;
        const raw = {
            v: 1, id: crypto.randomUUID(), type, ...fields,
            ts: new Date().toISOString(), day: reviewDay(), device: this.settings.deviceName, seq: this.seq,
        };
        const line = JSON.stringify(raw) + "\n";
        if (await adapter.exists(this.ownLog)) await adapter.append(this.ownLog, line);
        else await adapter.write(this.ownLog, line);
        this.events.push(...parseLines([line]));
        return raw.id;
    }

    /** Returns the event id, needed to undo it. */
    recordReview(cardId: string, quality: number): Promise<string> {
        return this.append({ card_id: cardId, quality }, "review");
    }

    async undoReview(eventId: string): Promise<void> {
        await this.append({ target: eventId }, "undo");
    }

    /** Accept or reject a staged card. Call plugin.foldStaged() afterwards to apply it. */
    async recordDecision(
        cardId: string, decision: "accept" | "reject", note: { reasons?: Reason[]; comment?: string } = {}
    ): Promise<void> {
        const comment = (note.comment ?? "").trim().slice(0, MAX_COMMENT);
        await this.append({
            card_id: cardId,
            ...(note.reasons?.length ? { reasons: note.reasons } : {}),
            ...(comment ? { comment } : {}),
        }, decision);
    }

    /** Deleting a card is an event too, so a card created on another device isn't resurrected by the next fold. */
    async recordDelete(cardId: string): Promise<void> {
        await this.append({ card_id: cardId }, "delete");
    }

    getStreak(): number {
        let day = reviewDay();
        if (!this.stats[day]) day = addDays(day, -1); // not reviewed yet today doesn't break it
        let streak = 0;
        while (this.stats[day]) {
            streak++;
            day = addDays(day, -1);
        }
        return streak;
    }

    getTodayStats(): { reviewed: number; correct: number; avgRating: number } {
        const entry = this.stats[reviewDay()];
        if (!entry || entry.cardsReviewed === 0) return { reviewed: 0, correct: 0, avgRating: 0 };
        return {
            reviewed: entry.cardsReviewed,
            correct: entry.correct,
            avgRating: Math.round((entry.totalRating / entry.cardsReviewed) * 10) / 10,
        };
    }

    getRecentSessions(days: number): ReviewEntry[] {
        const cutoff = addDays(reviewDay(), -days);
        return Object.entries(this.stats)
            .filter(([date]) => date >= cutoff)
            .map(([date, s]) => ({ date, ...s }))
            .sort((a, b) => a.date.localeCompare(b.date));
    }
}

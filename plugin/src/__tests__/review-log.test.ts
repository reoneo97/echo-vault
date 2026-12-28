import { describe, it, expect, beforeEach } from "vitest";
import { Vault } from "obsidian";
import { ReviewLog } from "../core/review-log";
import { FlashcardStore } from "../core/store";
import { addDays, reviewDay } from "../core/review-events";
import { DEFAULT_SETTINGS, Flashcard } from "../core/types";

function memoryVault(files: Record<string, string>): Vault {
    const adapter = {
        exists: async (p: string) => p in files || Object.keys(files).some((f) => f.startsWith(p + "/")),
        mkdir: async () => {},
        read: async (p: string) => files[p],
        write: async (p: string, d: string) => { files[p] = d; },
        append: async (p: string, d: string) => { files[p] = (files[p] ?? "") + d; },
        list: async (dir: string) => ({
            files: Object.keys(files).filter((f) => f.startsWith(dir + "/") && !f.slice(dir.length + 1).includes("/")),
            folders: [],
        }),
    };
    return { adapter } as unknown as Vault;
}

const card = (id: string): Flashcard => ({
    id, type: "qa", question: "Q", answer: "A", sourceNotePath: "n.md", commitHash: null,
    createdAt: "2026-11-01T10:00:00.000Z", lastReviewedAt: null, repetitions: 0, easinessFactor: 2.5,
    interval: 0, nextReviewDate: "2026-11-01", reviewHistory: [], tags: [],
});

const settings = { ...DEFAULT_SETTINGS, flashcardFolderPath: "EchoVault", deviceName: "mac" };

async function setup(files: Record<string, string>) {
    files["EchoVault/flashcards.json"] = JSON.stringify({
        version: 1, cards: [card("c1"), card("c2")], processedFiles: {}, importQueue: [],
    });
    const vault = memoryVault(files);
    const store = new FlashcardStore(vault, settings);
    await store.load();
    const log = new ReviewLog(vault, settings);
    await log.load();
    log.applyTo(store);
    return { store, log };
}

describe("ReviewLog", () => {
    let files: Record<string, string>;
    beforeEach(() => { files = {}; });

    it("appends a v1 review event to this device's log and reschedules the card", async () => {
        const { store, log } = await setup(files);
        await log.recordReview("c1", 4);
        log.applyTo(store);

        const lines = files["EchoVault/reviews/mac.jsonl"].trim().split("\n").map((l) => JSON.parse(l));
        expect(lines).toHaveLength(1);
        expect(lines[0]).toMatchObject({ v: 1, type: "review", card_id: "c1", quality: 4, device: "mac", seq: 1, day: reviewDay() });

        const c1 = store.getAllCards().find((c) => c.id === "c1")!;
        expect(c1.repetitions).toBe(1);
        expect(c1.nextReviewDate).toBe(addDays(reviewDay(), 2)); // FSRS: first Good -> 2 days
        expect(c1.stability).toBeCloseTo(2.3065, 6);
        expect(store.getDueCards().map((c) => c.id)).toEqual(["c2"]);
        expect(log.getTodayStats()).toEqual({ reviewed: 1, correct: 1, avgRating: 4 });
    });

    it("undo appends an undo event and restores the schedule and stats", async () => {
        const { store, log } = await setup(files);
        const id = await log.recordReview("c1", 5);
        await log.undoReview(id);
        log.applyTo(store);
        expect(files["EchoVault/reviews/mac.jsonl"].trim().split("\n")).toHaveLength(2);
        expect(store.getDueCards().map((c) => c.id)).toEqual(["c1", "c2"]);
        expect(log.getTodayStats().reviewed).toBe(0);
    });

    it("applies reviews from the phone's log", async () => {
        const today = reviewDay();
        files["EchoVault/reviews/phone.jsonl"] = JSON.stringify({
            v: 1, id: "p1", type: "review", card_id: "c2", quality: 4,
            ts: new Date().toISOString(), day: today, device: "phone", seq: 1,
        }) + "\n";
        const { store, log } = await setup(files);
        expect(store.getDueCards().map((c) => c.id)).toEqual(["c1"]);
        expect(log.getStreak()).toBe(1);
    });

    it("continues this device's seq after a restart", async () => {
        const first = await setup(files);
        await first.log.recordReview("c1", 4);
        await first.log.recordReview("c2", 4);
        const second = await setup(files);
        await second.log.recordReview("c1", 5);
        const seqs = files["EchoVault/reviews/mac.jsonl"].trim().split("\n").map((l) => JSON.parse(l).seq);
        expect(seqs).toEqual([1, 2, 3]);
    });

    it("streak counts consecutive days and survives an unreviewed today", async () => {
        const today = reviewDay();
        const ev = (id: string, day: string) => JSON.stringify({
            v: 1, id, type: "review", card_id: "c1", quality: 4, ts: `${day}T12:00:00.000Z`, day, device: "phone", seq: 1,
        });
        files["EchoVault/reviews/phone.jsonl"] = [ev("a", addDays(today, -3)), ev("b", addDays(today, -2)), ev("c", addDays(today, -1))].join("\n") + "\n";
        const { log } = await setup(files);
        expect(log.getStreak()).toBe(3);
        expect(log.getRecentSessions(7).map((s) => s.date)).toEqual([addDays(today, -3), addDays(today, -2), addDays(today, -1)]);
    });
});

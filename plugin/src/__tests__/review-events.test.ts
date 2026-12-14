import { readFileSync } from "fs";
import { describe, it, expect } from "vitest";
import { addDays, parseLines, replay, reviewDay } from "../core/review-events";

interface Case {
    name: string;
    cards: Record<string, string>;
    events: string[];
    expected: {
        schedules: Record<string, { repetitions: number; easinessFactor: number; interval: number; due: string; lastReviewedAt: string | null }>;
        stats: Record<string, { cardsReviewed: number; correct: number; totalRating: number }>;
    };
}

const { cases } = JSON.parse(
    readFileSync(new URL("../../../fixtures/replay-cases.json", import.meta.url), "utf-8")
) as { cases: Case[] };

describe("replay shared cases (must match review_app/review_app/replay.py)", () => {
    for (const c of cases) {
        it(c.name, () => {
            const { schedules, stats } = replay(c.cards, parseLines(c.events));
            const got = Object.fromEntries(Object.entries(schedules).map(([id, s]) => [id, {
                repetitions: s.repetitions, easinessFactor: s.easinessFactor, interval: s.interval,
                due: s.due, lastReviewedAt: s.lastReviewedAt,
            }]));
            expect(got).toEqual(c.expected.schedules);
            expect(stats).toEqual(c.expected.stats);
        });
    }
});

describe("day helpers", () => {
    it("addDays crosses month and year boundaries", () => {
        expect(addDays("2026-11-22", 15)).toBe("2026-12-07");
        expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
        expect(addDays("2026-03-01", -1)).toBe("2026-02-28");
    });

    it("reviewDay rolls over at 4am local time", () => {
        expect(reviewDay(new Date(2026, 10, 15, 3, 59))).toBe("2026-11-14");
        expect(reviewDay(new Date(2026, 10, 15, 4, 0))).toBe("2026-11-15");
        expect(reviewDay(new Date(2026, 10, 15, 23, 30))).toBe("2026-11-15");
    });
});

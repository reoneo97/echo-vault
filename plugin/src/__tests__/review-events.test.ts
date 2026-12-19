import { readFileSync } from "fs";
import { describe, it, expect } from "vitest";
import { addDays, daysBetween, parseLines, replay, reviewDay } from "../core/review-events";
import { fsrsStep, passed, ratingOf, retrievability } from "../core/fsrs";

interface Case {
    name: string;
    cards: Record<string, string>;
    events: string[];
    expected: {
        schedules: Record<string, { repetitions: number; stability: number | null; difficulty: number | null; interval: number; due: string; lastReviewedAt: string | null }>;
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
            const round6 = (x: number | null) => (x === null ? null : Math.round(x * 1e6) / 1e6);
            const got = Object.fromEntries(Object.entries(schedules).map(([id, s]) => [id, {
                repetitions: s.repetitions, stability: round6(s.stability), difficulty: round6(s.difficulty),
                interval: s.interval, due: s.due, lastReviewedAt: s.lastReviewedAt,
            }]));
            expect(got).toEqual(c.expected.schedules);
            expect(stats).toEqual(c.expected.stats);
        });
    }
});

interface Vector { steps: { gap: number; rating: number; stability: number; difficulty: number; interval: number }[] }
const { vectors } = JSON.parse(
    readFileSync(new URL("../../../fixtures/fsrs-vectors.json", import.meta.url), "utf-8")
) as { vectors: Vector[] };

describe("FSRS matches the reference vectors (fixtures/make_fsrs_vectors.py, same as review_app/fsrs.py)", () => {
    it("reproduces every step", () => {
        const bad: unknown[] = [];
        for (const v of vectors) {
            let memory = null;
            for (const st of v.steps) {
                const out = fsrsStep(memory, st.rating, st.gap);
                memory = out.memory;
                const ok = out.interval === st.interval
                    && Math.abs(memory.stability - st.stability) <= 1e-9 * st.stability
                    && Math.abs(memory.difficulty - st.difficulty) <= 1e-9 * st.difficulty;
                if (!ok) bad.push({ st, out });
            }
        }
        expect(bad.slice(0, 3)).toEqual([]);
    });

    it("maps quality to ratings; Hard is a pass", () => {
        expect([0, 1, 2, 3, 4, 5].map(ratingOf)).toEqual([1, 1, 2, 2, 3, 4]);
        expect([0, 1, 2, 3, 4, 5].map(passed)).toEqual([false, false, true, true, true, true]);
        expect(retrievability(10, 10)).toBeCloseTo(0.9, 9);
    });
});

describe("day helpers", () => {
    it("daysBetween counts calendar days", () => {
        expect(daysBetween("2026-11-15", "2026-11-17")).toBe(2);
        expect(daysBetween("2026-12-31", "2027-01-01")).toBe(1);
        expect(daysBetween("2026-03-29", "2026-03-30")).toBe(1);
    });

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

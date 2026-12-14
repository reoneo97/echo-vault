import { describe, it, expect } from "vitest";
import { readFileSync } from "fs";
import { applyCardEvents } from "../core/card-events";
import { foldCardEvents } from "../core/staged";
import { parseEvent, LogEvent } from "../core/review-events";
import { Flashcard } from "../core/types";
import { FlashcardStore } from "../core/store";

const FIX = JSON.parse(
    readFileSync(new URL("../../../fixtures/card-event-cases.json", import.meta.url), "utf-8")
) as {
    cases: { name: string; cards: Flashcard[]; events: unknown[]; expect: Flashcard[] }[];
    valid_events: { id: string }[];
    invalid_events: { id: string }[];
};

describe("card events (shared fixtures)", () => {
    for (const c of FIX.cases) {
        it(c.name, () => {
            const events = c.events.map(parseEvent);
            expect(events.every(Boolean)).toBe(true);
            const before = JSON.stringify(c.cards);
            const out = applyCardEvents(c.cards, events as LogEvent[]);
            expect(out).toEqual(c.expect);
            expect(applyCardEvents(out, events as LogEvent[])).toEqual(out);
            expect(JSON.stringify(c.cards)).toBe(before);
        });
    }
    for (const raw of FIX.valid_events) {
        it(`parses ${raw.id}`, () => expect(parseEvent(raw)?.type).toMatch(/create|edit|delete/));
    }
    for (const raw of FIX.invalid_events) {
        it(`rejects ${raw.id}`, () => expect(parseEvent(raw)).toBeNull());
    }
});

describe("foldCardEvents", () => {
    it("writes changes once and is a no-op afterwards", async () => {
        const c = FIX.cases.find((x) => x.name.startsWith("delete removes"))!;
        const events = c.events.map(parseEvent) as LogEvent[];
        let cards = [...c.cards];
        let writes = 0;
        const store = {
            getAllCards: () => [...cards],
            replaceCards: async (next: Flashcard[]) => { cards = next; writes++; },
        } as unknown as FlashcardStore;
        expect(await foldCardEvents(store, events)).toBe(true);
        expect(cards).toEqual(c.expect);
        expect(await foldCardEvents(store, events)).toBe(false);
        expect(writes).toBe(1);
    });
});

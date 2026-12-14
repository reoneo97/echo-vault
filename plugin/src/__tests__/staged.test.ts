import { readFileSync } from "fs";
import { describe, it, expect } from "vitest";
import { Vault } from "obsidian";
import { parseEvent, LogEvent, parseLines } from "../core/review-events";
import { buildDeck, foldStagedDecisions } from "../core/staged";
import { FlashcardStore } from "../core/store";
import { DEFAULT_SETTINGS, Flashcard, StagedQueueItem } from "../core/types";

interface Case {
    name: string;
    cards: Flashcard[];
    staged: StagedQueueItem[];
    events: unknown[];
    deck: string[];
    pending: string[];
    deck_cards?: Record<string, Record<string, unknown>>;
}

const { cases, valid_decisions, invalid_decisions } = JSON.parse(
    readFileSync(new URL("../../../fixtures/staged-cases.json", import.meta.url), "utf-8")
) as { cases: Case[]; valid_decisions: unknown[]; invalid_decisions: unknown[] };

it("decision parsing matches the shared spec", () => {
    expect(valid_decisions.every((e) => parseEvent(e) !== null)).toBe(true);
    expect(invalid_decisions.every((e) => parseEvent(e) === null)).toBe(true);
});

describe("staged triage (shared fixtures)", () => {
    for (const c of cases) {
        it(c.name, () => {
            const events = c.events.map((e) => parseEvent(e)) as LogEvent[];
            expect(events.every(Boolean)).toBe(true);
            const [deck, pending] = buildDeck(c.cards, c.staged, events);
            expect(deck.map((d) => d.id).sort()).toEqual([...c.deck].sort());
            expect(pending.map((p) => p.id)).toEqual(c.pending);
            const byId = Object.fromEntries(deck.map((d) => [d.id, d as unknown as Record<string, unknown>]));
            for (const [id, fields] of Object.entries(c.deck_cards ?? {})) {
                for (const [k, v] of Object.entries(fields)) {
                    if (v === null) expect(k in byId[id], `${id}.${k} should be absent`).toBe(false);
                    else expect(byId[id][k]).toEqual(v);
                }
            }
        });
    }
});

describe("foldStagedDecisions", () => {
    it("copies accepted cards into flashcards.json and never writes the queue or archive (server-owned)", async () => {
        const files: Record<string, string> = {
            "EchoVault/flashcards.json": JSON.stringify({ version: 1, cards: [], processedFiles: {}, importQueue: [] }),
            "EchoVault/staged_queue.json": JSON.stringify({ version: 1, pending: [
                { id: "s1", type: "standard", question: "Q1", answer: "A1", source_note: "n.md" },
                { id: "s2", type: "standard", question: "Q2", answer: "A2", source_note: "n.md" },
                { id: "s3", type: "standard", question: "Q3", answer: "A3", source_note: "n.md" },
            ] }),
        };
        const vault = { adapter: {
            exists: async (p: string) => p in files,
            mkdir: async () => {},
            read: async (p: string) => files[p],
            write: async (p: string, d: string) => { files[p] = d; },
            append: async (p: string, d: string) => { files[p] = (files[p] ?? "") + d; },
        } } as unknown as Vault;
        const store = new FlashcardStore(vault, { ...DEFAULT_SETTINGS, flashcardFolderPath: "EchoVault" });
        await store.load();
        const ev = (id: string, card: string, type: string) => JSON.stringify({
            v: 1, id, type, card_id: card, ts: "2026-11-16T10:00:00.000Z", day: "2026-11-16", device: "phone", seq: 1,
        });
        const events = parseLines([ev("e1", "s1", "accept"),
            ev("e2", "s2", "reject").replace("}", ',"reasons":["too-easy"],"comment":"trivial"}')]);

        const queueBefore = files["EchoVault/staged_queue.json"];
        expect(await foldStagedDecisions(vault, "EchoVault", store, events)).toBe(1);
        expect(store.getAllCards().map((c) => [c.id, c.createdAt])).toEqual([["s1", "2026-11-16T10:00:00.000Z"]]);
        expect(JSON.parse(files["EchoVault/flashcards.json"]).cards).toHaveLength(1);
        // The server owns staged_queue.json and staged_archive.jsonl: untouched here
        expect(files["EchoVault/staged_queue.json"]).toBe(queueBefore);
        expect("EchoVault/staged_archive.jsonl" in files).toBe(false);
        // Idempotent: a second fold changes nothing (s1 is already in the deck)
        expect(await foldStagedDecisions(vault, "EchoVault", store, events)).toBe(0);
        expect(store.getAllCards()).toHaveLength(1);
    });
});

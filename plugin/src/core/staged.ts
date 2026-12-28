/**
 * Staged-card triage from any device. Must stay identical to review_app/review_app/decisions.py;
 * both are checked against fixtures/staged-cases.json.
 *
 * staged_queue.json is written only on the homelab server (generation jobs append; its compaction
 * removes decided cards and appends them to staged_archive.jsonl — backend/app/staged_compact.py).
 * This plugin only READS the queue. Every device, including this one, records accept/reject as
 * events in its own review log. Per card the earliest decision (ts, device, seq, id) wins. An
 * accepted card keeps its staged id and is created at the decision time, so phone reviews done
 * before it reaches flashcards.json still replay onto it. The plugin is the only writer of
 * flashcards.json: foldStagedDecisions() copies accepted cards in; the server then drops them
 * from the queue once flashcards.json syncs to it.
 */
import { Vault } from "obsidian";
import type { FlashcardStore } from "./store";
import { DecisionEventV1, LogEvent } from "./review-events";
import { Flashcard, StagedQueueItem } from "./types";
import { applyCardEvents } from "./card-events";

export function winningDecisions(events: LogEvent[]): Map<string, DecisionEventV1> {
    const unique = new Map<string, DecisionEventV1>();
    for (const e of events) {
        if ((e.type === "accept" || e.type === "reject") && !unique.has(e.id)) unique.set(e.id, e);
    }
    const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
    const sorted = [...unique.values()].sort((a, b) =>
        a.ts - b.ts || cmp(a.device, b.device) || a.seq - b.seq || cmp(a.id, b.id));
    const winners = new Map<string, DecisionEventV1>();
    for (const e of sorted) if (!winners.has(e.cardId)) winners.set(e.cardId, e);
    return winners;
}

export function stagedToCard(item: StagedQueueItem, acceptedAt: string): Flashcard {
    const base = {
        id: item.id, question: item.question ?? "", answer: item.answer ?? "",
        sourceNotePath: item.source_note ?? "", commitHash: null, createdAt: acceptedAt,
        lastReviewedAt: null, repetitions: 0, easinessFactor: 2.5, interval: 0,
        // A paper's key-insight card starts starred (the reserved "important" tag)
        nextReviewDate: acceptedAt.slice(0, 10), reviewHistory: [], tags: item.insight ? ["important"] : [],
        // Context rides along only when present, so pre-context cards keep their exact shape
        ...(item.explanation ? { explanation: item.explanation } : {}),
        ...(item.source_excerpt ? { sourceExcerpt: item.source_excerpt } : {}),
    };
    if (item.type === "multiple_choice") {
        const choices = item.options ?? [];
        const correctIndex = choices.indexOf(item.correct_answer ?? "");
        const rationales = item.option_rationales?.length === choices.length ? { optionRationales: item.option_rationales } : {};
        return { ...base, ...rationales, type: "mcq", choices, correctIndex: correctIndex < 0 ? 0 : correctIndex };
    }
    if (item.type === "true_false") {
        return { ...base, type: "tf", correctValue: (item.correct_answer || item.answer || "").toLowerCase().includes("true") };
    }
    return { ...base, type: "qa" };
}

/** flashcards.json + accepted staged cards, before card create/edit/delete events. */
function stagedDeck(
    cards: Flashcard[], staged: StagedQueueItem[], events: LogEvent[]
): [Flashcard[], StagedQueueItem[]] {
    const winners = winningDecisions(events);
    const inDeck = new Set(cards.map((c) => c.id));
    const deck = [...cards];
    const pending: StagedQueueItem[] = [];
    for (const item of staged) {
        if (inDeck.has(item.id)) continue;
        const d = winners.get(item.id);
        if (!d) pending.push(item);
        else if (d.type === "accept") deck.push(stagedToCard(item, d.tsRaw));
    }
    return [deck, pending];
}

/** Returns [deck, still-pending staged items]; the deck has card events applied. */
export function buildDeck(
    cards: Flashcard[], staged: StagedQueueItem[], events: LogEvent[]
): [Flashcard[], StagedQueueItem[]] {
    const [deck, pending] = stagedDeck(cards, staged, events);
    return [applyCardEvents(deck, events), pending];
}

export function stagedQueuePath(folder: string): string {
    return `${folder}/staged_queue.json`;
}

export async function readStagedQueue(vault: Vault, folder: string): Promise<StagedQueueItem[]> {
    const path = stagedQueuePath(folder);
    try {
        if (!(await vault.adapter.exists(path))) return [];
        const data = JSON.parse(await vault.adapter.read(path));
        return Array.isArray(data?.pending) ? data.pending : [];
    } catch {
        return []; // mid-write or corrupt; retried on the next fold
    }
}

/**
 * Copy accepted staged cards into flashcards.json. Never writes staged_queue.json or the archive —
 * the server owns both and removes the cards once it sees them in flashcards.json.
 * Returns the number of cards added to the store.
 */
export async function foldStagedDecisions(
    vault: Vault, folder: string, store: FlashcardStore, events: LogEvent[]
): Promise<number> {
    const staged = await readStagedQueue(vault, folder);
    if (staged.length === 0) return 0;
    const cards = store.getAllCards();
    const [deck] = stagedDeck(cards, staged, events);
    const added = deck.slice(cards.length);
    if (added.length > 0) await store.addCards(added);
    return added.length;
}

/** Write create/edit/delete events from any device into flashcards.json. Idempotent (see card-events.ts). */
export async function foldCardEvents(store: FlashcardStore, events: LogEvent[]): Promise<boolean> {
    const cards = store.getAllCards();
    const next = applyCardEvents(cards, events);
    if (JSON.stringify(next) === JSON.stringify(cards)) return false;
    await store.replaceCards(next);
    return true;
}

/** Card create / edit / delete events applied on top of the deck. Mirrors review_app/review_app/cards.py;
 *  spec: fixtures/card-event-cases.json. See cards.py for the rules. */
import { Flashcard } from "./types";
import { CardEventV1, LogEvent } from "./review-events";

type CardRecord = Record<string, unknown>;

const ANSWER_FIELDS = ["type", "answer", "choices", "correctIndex", "correctValue"];
const TYPE_FIELDS: Record<string, string[]> = { mcq: ["choices", "correctIndex", "optionRationales"], tf: ["correctValue"] };

function normalise(card: CardRecord): CardRecord | null {
    const kind = card.type;
    for (const [other, keys] of Object.entries(TYPE_FIELDS)) {
        if (other !== kind) for (const k of keys) delete card[k];
    }
    if (typeof card.question !== "string" || !card.question.trim()) return null;
    if (kind === "mcq") {
        const choices = card.choices;
        const idx = (card.correctIndex ?? 0) as number;
        if (!Array.isArray(choices) || choices.length < 2 || !(idx >= 0 && idx < choices.length)) return null;
        card.correctIndex = idx;
        const r = card.optionRationales;
        if (Array.isArray(r) && r.length > 0 && r.length !== choices.length) card.optionRationales = [];
    } else if (kind === "tf") {
        if (typeof card.correctValue !== "boolean") return null;
    } else if (kind !== "qa") {
        return null;
    }
    return card;
}

export function newCard(cardId: string, fields: CardRecord, createdAt: string): Flashcard | null {
    return normalise({
        id: cardId, answer: "", sourceNotePath: "manual", commitHash: null, createdAt, lastReviewedAt: null,
        repetitions: 0, easinessFactor: 2.5, interval: 0, nextReviewDate: createdAt.slice(0, 10),
        reviewHistory: [], tags: [], ...fields,
    }) as Flashcard | null;
}

export function editedCard(card: Flashcard, fields: CardRecord): Flashcard | null {
    const out: CardRecord = { ...(card as unknown as CardRecord), ...fields };
    if (ANSWER_FIELDS.some((k) => k in fields) && !("explanation" in fields)) {
        out.explanation = "";
        out.optionRationales = [];
    }
    return normalise(out) as Flashcard | null;
}

export function cardEvents(events: LogEvent[]): CardEventV1[] {
    const unique = new Map<string, CardEventV1>();
    for (const e of events) {
        if ((e.type === "create" || e.type === "edit" || e.type === "delete") && !unique.has(e.id)) unique.set(e.id, e);
    }
    return [...unique.values()].sort((a, b) =>
        a.ts - b.ts || (a.device < b.device ? -1 : a.device > b.device ? 1 : 0) || a.seq - b.seq || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
}

/** The deck with every card event applied (input not mutated). */
export function applyCardEvents(deck: Flashcard[], events: LogEvent[]): Flashcard[] {
    const byId = new Map(deck.map((c) => [c.id, c]));
    const order = deck.map((c) => c.id);
    const deleted = new Set<string>();
    for (const e of cardEvents(events)) {
        if (e.type === "create") {
            if (byId.has(e.cardId) || deleted.has(e.cardId)) continue;
            const card = newCard(e.cardId, e.fields ?? {}, e.tsRaw);
            if (card) { byId.set(e.cardId, card); order.push(e.cardId); }
        } else if (e.type === "edit") {
            const current = byId.get(e.cardId);
            if (current) {
                const card = editedCard(current, e.fields ?? {});
                if (card) byId.set(e.cardId, card);
            }
        } else {
            deleted.add(e.cardId);
            byId.delete(e.cardId);
        }
    }
    return order.filter((id) => byId.has(id)).map((id) => byId.get(id)!);
}

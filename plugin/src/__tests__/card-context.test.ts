import { describe, it, expect } from "vitest";
import { Vault } from "obsidian";
import { contextAfterEdits, contextForCard, contextForStaged, loadCardContext } from "../core/card-context";
import { Flashcard, StagedCard, StagedQueueItem } from "../core/types";

function vaultWith(files: Record<string, string>): Vault {
    return { adapter: { exists: async (p: string) => p in files, read: async (p: string) => files[p] } } as unknown as Vault;
}

const base = {
    question: "Q", answer: "A", sourceNotePath: "n.md", commitHash: null, createdAt: "2026-11-01T00:00:00.000Z",
    lastReviewedAt: null, repetitions: 0, easinessFactor: 2.5, interval: 0, nextReviewDate: "2026-11-01",
    reviewHistory: [], tags: [],
};
const mcq: Flashcard = { ...base, id: "m1", type: "mcq", choices: ["A", "B"], correctIndex: 0 };
const tf: Flashcard = { ...base, id: "t1", type: "tf", correctValue: true };

describe("card context", () => {
    it("loads the sidecar and maps snake_case to camelCase", async () => {
        const side = await loadCardContext(vaultWith({
            "EchoVault/card_context.json": JSON.stringify({ version: 1, cards: {
                m1: { explanation: "why", option_rationales: ["yes", "no"], source_excerpt: "quote" },
            } }),
        }), "EchoVault");
        expect(contextForCard(mcq, side)).toEqual({ explanation: "why", optionRationales: ["yes", "no"], sourceExcerpt: "quote" });
    });

    it("missing or corrupt sidecar yields no context, never throws", async () => {
        expect((await loadCardContext(vaultWith({}), "EchoVault")).size).toBe(0);
        expect((await loadCardContext(vaultWith({ "EchoVault/card_context.json": "{" }), "EchoVault")).size).toBe(0);
    });

    it("inline fields win over the sidecar; rationales need MCQ and matching length", async () => {
        const side = new Map([["m1", { explanation: "old", optionRationales: ["x", "y"] }], ["t1", { optionRationales: ["x", "y"] }]]);
        expect(contextForCard({ ...mcq, explanation: "new" }, side)).toEqual({ explanation: "new", optionRationales: ["x", "y"] });
        expect(contextForCard({ ...mcq, optionRationales: ["only one"] }, new Map())).toEqual({});
        expect(contextForCard(tf, side)).toEqual({});
    });

    it("staged items use the same rules", () => {
        const item: StagedQueueItem = {
            id: "s1", type: "multiple_choice", question: "Q", answer: "B", options: ["A", "B"], correct_answer: "B",
            source_note: "n.md", generated_at: "", generated_by: "background",
            explanation: "because", option_rationales: ["no", "yes"], source_excerpt: "",
        };
        expect(contextForStaged(item, new Map([["s1", { sourceExcerpt: "from sidecar" }]])))
            .toEqual({ explanation: "because", optionRationales: ["no", "yes"], sourceExcerpt: "from sidecar" });
    });

    it("answer-changing edits on the Mac drop the explanation but keep the excerpt", () => {
        const staged = {
            tempId: "t", question: "Q", answer: "A", sourceNotePath: "n.md", commitHash: "h", decision: "accepted",
            tags: [], cardType: "mcq", choices: ["A", "B"], correctIndex: 0,
            explanation: "why A", optionRationales: ["yes", "no"], sourceExcerpt: "quote",
        } as unknown as StagedCard;
        expect(contextAfterEdits(staged)).toEqual({ explanation: "why A", optionRationales: ["yes", "no"], sourceExcerpt: "quote" });
        expect(contextAfterEdits({ ...staged, editedQuestion: "Q2" })).toEqual(contextAfterEdits(staged));
        expect(contextAfterEdits({ ...staged, editedCorrectIndex: 1 })).toEqual({ sourceExcerpt: "quote" });
        expect(contextAfterEdits({ ...staged, editedAnswer: "B" })).toEqual({ sourceExcerpt: "quote" });
    });
});

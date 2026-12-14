import { Vault } from "obsidian";
import { Flashcard, StagedCard, StagedQueueItem } from "./types";

/** What the review / triage UIs show after an answer. */
export interface CardContext {
    explanation?: string;
    optionRationales?: string[];
    sourceExcerpt?: string;
}

/** Backfilled context, keyed by card id. Written only by the Mac CLI (`backend.cli backfill-context`);
 *  cards generated after it existed carry the same fields inline, which take precedence. */
export type ContextSidecar = Map<string, CardContext>;

interface SidecarEntry { explanation?: string; option_rationales?: string[] | null; source_excerpt?: string }

export function cardContextPath(folder: string): string {
    return `${folder}/card_context.json`;
}

export async function loadCardContext(vault: Vault, folder: string): Promise<ContextSidecar> {
    const out: ContextSidecar = new Map();
    try {
        const path = cardContextPath(folder);
        if (!(await vault.adapter.exists(path))) return out;
        const data = JSON.parse(await vault.adapter.read(path));
        for (const [id, e] of Object.entries((data?.cards ?? {}) as Record<string, SidecarEntry>)) {
            out.set(id, {
                explanation: e.explanation || undefined,
                optionRationales: e.option_rationales ?? undefined,
                sourceExcerpt: e.source_excerpt || undefined,
            });
        }
    } catch {
        // mid-sync or corrupt: context is optional, show cards without it
    }
    return out;
}

function clean(ctx: CardContext, nChoices: number): CardContext {
    const out: CardContext = {};
    if (ctx.explanation) out.explanation = ctx.explanation;
    if (ctx.optionRationales && nChoices > 0 && ctx.optionRationales.length === nChoices) out.optionRationales = ctx.optionRationales;
    if (ctx.sourceExcerpt) out.sourceExcerpt = ctx.sourceExcerpt;
    return out;
}

export function contextForCard(card: Flashcard, sidecar: ContextSidecar): CardContext {
    const side = sidecar.get(card.id) ?? {};
    return clean({
        explanation: card.explanation ?? side.explanation,
        optionRationales: card.optionRationales ?? side.optionRationales,
        sourceExcerpt: card.sourceExcerpt ?? side.sourceExcerpt,
    }, card.type === "mcq" ? card.choices.length : 0);
}

export function contextForStaged(item: StagedQueueItem, sidecar: ContextSidecar): CardContext {
    const side = sidecar.get(item.id) ?? {};
    return clean({
        explanation: item.explanation || side.explanation,
        optionRationales: item.option_rationales ?? side.optionRationales,
        sourceExcerpt: item.source_excerpt || side.sourceExcerpt,
    }, item.type === "multiple_choice" ? (item.options ?? []).length : 0);
}

/** Context to keep when a commit-staged card is accepted with edits: an explanation written for a
 *  different answer would teach the wrong thing, so answer-changing edits drop it (the excerpt stays). */
export function contextAfterEdits(c: StagedCard): CardContext {
    const answerChanged =
        (c.editedCardType !== undefined && c.editedCardType !== c.cardType) ||
        c.editedChoices !== undefined || c.editedCorrectIndex !== undefined || c.editedCorrectValue !== undefined ||
        c.editedAnswer !== undefined;
    const ctx: CardContext = answerChanged ? { sourceExcerpt: c.sourceExcerpt } : {
        explanation: c.explanation, optionRationales: c.optionRationales, sourceExcerpt: c.sourceExcerpt,
    };
    return clean(ctx, (c.editedChoices ?? c.choices ?? []).length);
}

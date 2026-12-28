export type CardType = "qa" | "mcq" | "tf";

export interface ReviewHistoryEntry {
    date: string;   // ISO timestamp
    quality: number; // 0-5 (0 Again, 2 Hard, 4 Good, 5 Easy)
}

export interface BaseFlashcard {
    id: string;
    type: CardType;
    question: string;
    answer: string;
    sourceNotePath: string;
    commitHash: string | null;
    createdAt: string;
    lastReviewedAt: string | null;
    repetitions: number;
    easinessFactor: number; // legacy SM-2 field, kept so older flashcards.json files load; unused
    stability?: number; // FSRS memory, replayed from the review logs (cache)
    difficulty?: number;
    interval: number;
    nextReviewDate: string;
    reviewHistory: ReviewHistoryEntry[];
    tags: string[];
    /** Why the correct answer is correct (LLM-written, shown after answering). */
    explanation?: string;
    /** MCQ only: one rationale per choice, same order as `choices`. */
    optionRationales?: string[];
    /** Verbatim passage from the source note supporting the answer. */
    sourceExcerpt?: string;
}

/** Context fields as the backend / staged queue spell them. */
export interface CardContextFields {
    explanation?: string;
    option_rationales?: string[] | null;
    source_excerpt?: string;
}

export interface QAFlashcard extends BaseFlashcard {
    type: "qa";
}

export interface MCQFlashcard extends BaseFlashcard {
    type: "mcq";
    choices: string[];
    correctIndex: number;
}

export interface TFFlashcard extends BaseFlashcard {
    type: "tf";
    correctValue: boolean;
}

export type Flashcard = QAFlashcard | MCQFlashcard | TFFlashcard;

export interface FlashcardData {
    version: number;
    cards: Flashcard[];
    /** filePath → contentHash of last processed diff, for deduplication. */
    processedFiles: Record<string, string>;
    /** Paths of notes not yet imported, populated on first EchoVault use. */
    importQueue: string[];
}

export interface EchoVaultSettings {
    backendUrl: string;
    flashcardFolderPath: string;
    dataFileName: string;
    maxCardsPerGeneration: number;
    hasSeenTutorial: boolean;
    /** Comma-separated folder prefixes to process, e.g. "knowledge,courses".
     *  Empty string = process entire vault. */
    scopedFolders: string;
    /** Comma-separated filename prefixes to skip, e.g. "_,README".
     *  Matches against the basename only. Default "_" skips auto-generated
     *  index files (_index.md, _templates, etc.). */
    excludeFilePrefixes: string;
    /** Names this machine's review log (reviews/<deviceName>.jsonl). Must be unique per
     *  device — two machines sharing a name would both write the same synced file. */
    deviceName: string;
}

export const DEFAULT_SETTINGS: EchoVaultSettings = {
    backendUrl: "https://echovault.reoneo.dev/backend", // homelab server: all LLM work runs there
    flashcardFolderPath: "EchoVault",
    dataFileName: "flashcards.json",
    maxCardsPerGeneration: 10,
    hasSeenTutorial: false,
    scopedFolders: "",
    excludeFilePrefixes: "_",
    deviceName: "mac",
};

export interface ImageAttachment {
    filename: string;
    data: string; // base64
    media_type: string;
}

export interface GenerateResponse {
    cards: { question: string; answer: string }[];
}

export interface FileDiffPayload {
    path: string;
    diff_content: string;
    images?: ImageAttachment[];
    max_cards?: number;
    tags?: string[];
    vault_path?: string;
}

export interface FileResult {
    source_note: string;
    cards: ({
        type?: "standard" | "true_false" | "multiple_choice";
        question: string;
        answer: string;
        options?: string[];
        correct_answer?: string;
    } & CardContextFields)[];
    error?: string;
}

export interface BatchGenerateResponse {
    file_results: FileResult[];
}

// Staging types
export type StagingDecision = "accepted" | "rejected" | "edited";

export interface StagedCard {
    tempId: string;
    question: string;
    answer: string;
    sourceNotePath: string;
    commitHash: string;
    decision: StagingDecision | null;
    editedQuestion?: string;
    editedAnswer?: string;
    editedCardType?: CardType;
    editedChoices?: string[];
    editedCorrectIndex?: number;
    editedCorrectValue?: boolean;
    /** Set if this card's question is similar to an existing card. */
    duplicateOf?: string;
    tags: string[];
    // Card type fields carried from backend response
    cardType: CardType;
    choices?: string[];       // MCQ only
    correctIndex?: number;    // MCQ only
    correctValue?: boolean;   // T/F only
    explanation?: string;
    optionRationales?: string[];
    sourceExcerpt?: string;
}

export interface StagedFileGroup {
    sourceNote: string;
    cards: StagedCard[];
}

export interface GenerationResult {
    commitHash: string;
    fileGroups: StagedFileGroup[];
    totalCards: number;
    processedFiles: { path: string; contentHash: string }[];
}

// Feedback types
export interface CardFeedbackEntry {
    card_id: string;
    question: string;
    answer: string;
    source_note: string;
    commit_hash: string;
    decision: StagingDecision;
    original_type: CardType;
    edited_question?: string;
    edited_answer?: string;
    edited_type?: CardType;
}

export interface ReviewEvent {
    card_id: string;
    source_note: string;
    card_type: CardType;
    quality: number;
    reviewed_at: string;
    interval_days: number;
    repetition_number: number;
}

/** A card sitting in the backend staged queue (from CLI/MCP generation). */
export interface StagedQueueItem extends CardContextFields {
    id: string;
    type: "standard" | "true_false" | "multiple_choice";
    question: string;
    answer: string;
    options?: string[];
    correct_answer?: string;
    source_note: string;
    generated_at: string;
    generated_by: string;
    /** A paper's key-insight card: accepted with the "important" tag */
    insight?: boolean;
}

export interface StagedQueueResponse {
    pending: StagedQueueItem[];
    count: number;
}

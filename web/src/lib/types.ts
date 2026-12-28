export type CardType = "qa" | "mcq" | "tf";

export interface CardContextHtml {
  explanation_html?: string;
  rationales_html?: string[];
  excerpt_html?: string;
}

export interface QueueCard extends CardContextHtml {
  id: string;
  type: CardType;
  question_html: string;
  answer_html: string;
  source_note: string;
  due: string;
  repetitions: number;
  choices?: string[];
  correct_index?: number;
  correct_value?: boolean;
  tags: string[];
  /** Starred: has the reserved "important" tag */
  important: boolean;
}

export interface ReviewRecord { id: string; ts: string; day: string; quality: number; device: string }

export interface DeckCard extends QueueCard {
  question: string;
  answer: string;
  tags: string[];
  created_at: string | null;
  interval: number;
  /** FSRS memory: days until recall chance falls to 90% (null = never reviewed) */
  stability: number | null;
  /** 1 (easy) – 10 (hard) */
  difficulty: number | null;
  /** Predicted chance of recalling it today */
  retrievability: number | null;
  last_reviewed_at: string | null;
  is_due: boolean;
  history: ReviewRecord[];
  lapses: number;
  explanation: string;
  option_rationales: string[];
  source_excerpt: string;
  /** Set locally after an edit that hasn't round-tripped through the server yet. */
  pending?: boolean;
}

export interface StagedCard extends CardContextHtml {
  id: string;
  type: CardType;
  question_html: string;
  answer_html: string;
  source_note: string;
  generated_at: string | null;
  choices?: string[];
  correct_answer?: string;
  correct_value?: boolean;
  // Raw text, for editing before accepting
  question: string;
  answer: string;
  explanation: string;
  option_rationales: string[];
  source_excerpt: string;
  // Cards from a chat recap: which question they came from and how it was resolved
  origin?: RecapOrigin;
  // The key-insight card of a paper note (problem + core idea)
  insight?: boolean;
}

export interface RecapOrigin {
  kind: "chat-recap";
  topic: string;
  question: string;
  verdict: "corrected" | "refined" | "confirmed" | "answered" | "info" | "unstated";
  chat_url: string;
  related_notes: string[];
}

export interface Stats {
  today: { cards_reviewed: number; correct: number; total_rating: number };
  due_count: number;
  total_cards: number;
  staged_count: number;
  streak: number;
  mac_data_updated_at: Record<string, string>;
}

export interface Activity {
  history: { day: string; reviewed: number; correct: number }[];
  forecast: { day: string; due: number }[];
}

/** Editable card fields — the same names the event log uses (see review_app/events.py CARD_FIELDS). */
export interface CardFields {
  type: CardType;
  question: string;
  answer: string;
  choices?: string[];
  correctIndex?: number;
  correctValue?: boolean;
  explanation?: string;
  /** Multiple choice: one "why right/wrong" per option, same order as choices */
  optionRationales?: string[];
  sourceNotePath?: string;
  tags?: string[];
}

/** /api/insights — see review_app/review_app/insights.py for the definitions. */
export interface Insights {
  summary: {
    cards: number;
    reviewed: number;
    due_today: number;
    due_week: number;
    predicted_retention: number | null;
    actual_retention: number | null;
    retention_reviews: number;
    reviews_30d: number;
    target_retention: number;
  };
  maturity: { new: number; learning: number; mature: number };
  /** cards per difficulty bin [1,2) … [9,10] */
  difficulty: number[];
  recall: { label: string; cards: number }[];
  topics: {
    topic: string;
    cards: number;
    reviewed: number;
    due: number;
    retention: number | null;
    pass_rate: number | null;
    avg_difficulty: number | null;
    lapses: number;
  }[];
  leeches: { id: string; question: string; source_note: string; lapses: number; difficulty: number | null; last_forgotten: string }[];
}

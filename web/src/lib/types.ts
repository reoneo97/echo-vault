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
}

export interface ReviewRecord { id: string; ts: string; day: string; quality: number; device: string }

export interface DeckCard extends QueueCard {
  question: string;
  answer: string;
  tags: string[];
  created_at: string | null;
  interval: number;
  easiness_factor: number;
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
  sourceNotePath?: string;
  tags?: string[];
}

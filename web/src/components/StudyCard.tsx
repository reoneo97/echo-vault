import { Check, FileText, Lightbulb, X } from "lucide-react";
import { Html, MathText } from "./Html";
import { TypeBadge } from "./ui";
import { noteTitle } from "../lib/format";
import type { CardContextHtml, CardType, QueueCard, StagedCard } from "../lib/types";

/** What both review and triage need to show a card. */
export interface StudyItem extends CardContextHtml {
  id: string;
  type: CardType;
  question_html: string;
  answer_html: string;
  source_note: string;
  choices: string[];
  correct: number | boolean | null; // mcq index, tf value, null for qa
}

export function fromQueue(c: QueueCard): StudyItem {
  return {
    ...c,
    choices: c.type === "mcq" ? c.choices ?? [] : [],
    correct: c.type === "mcq" ? c.correct_index ?? 0 : c.type === "tf" ? !!c.correct_value : null,
  };
}

export function fromStaged(c: StagedCard): StudyItem {
  const choices = c.type === "mcq" ? c.choices ?? [] : [];
  return {
    ...c,
    choices,
    correct: c.type === "mcq" ? Math.max(0, choices.indexOf(c.correct_answer ?? "")) : c.type === "tf" ? !!c.correct_value : null,
  };
}

const LETTERS = "ABCDEFGH";

interface Props {
  item: StudyItem;
  revealed: boolean;
  selected?: number | boolean | null;
  onSelect?: (v: number | boolean) => void;
  /** Triage shows the answer key up front rather than asking. */
  showKey?: boolean;
}

export function StudyCard({ item, revealed, selected = null, onSelect, showKey = false }: Props) {
  const interactive = !revealed && !showKey && !!onSelect;
  const answered = revealed || showKey;
  const isChoice = item.type !== "qa";
  const ok = isChoice && selected !== null ? selected === item.correct : null;

  const choiceClass = (value: number | boolean) => {
    if (!answered) return "choice";
    if (value === item.correct) return "choice correct";
    if (value === selected) return "choice wrong";
    return "choice dim";
  };

  return (
    <div className="panel study">
      <div className="study-meta">
        <TypeBadge type={item.type} />
        <span className="faint small truncate">{noteTitle(item.source_note)}</span>
      </div>
      <Html html={item.question_html} className="prose question" />

      {item.type === "mcq" && (
        <div className="choices">
          {item.choices.map((c, i) => (
            <button key={i} className={choiceClass(i)} disabled={!interactive} onClick={() => onSelect?.(i)}>
              <span className="key">
                {answered && i === item.correct ? <Check size={14} /> : answered && i === selected ? <X size={14} /> : LETTERS[i]}
              </span>
              <span className="body">
                <MathText text={c} />
                {answered && item.rationales_html?.[i] && <Html html={item.rationales_html[i]} className="why" inline />}
              </span>
            </button>
          ))}
        </div>
      )}

      {item.type === "tf" && (
        <div className="tf-row">
          {([true, false] as const).map((v) => (
            <button key={String(v)} className={choiceClass(v)} disabled={!interactive} onClick={() => onSelect?.(v)}>
              {v ? "True" : "False"}
            </button>
          ))}
        </div>
      )}

      {answered && (
        <div className="answer">
          {ok !== null && !showKey && (
            <div className={`verdict ${ok ? "ok" : "no"}`}>
              {ok ? <Check size={16} /> : <X size={16} />} {ok ? "Correct" : "Not quite"}
            </div>
          )}
          <Html html={item.answer_html} />
          <ContextBlock item={item} />
        </div>
      )}
    </div>
  );
}

export function ContextBlock({ item }: { item: CardContextHtml & { source_note: string } }) {
  if (!item.explanation_html && !item.excerpt_html && !item.source_note) return null;
  return (
    <div className="context">
      {item.explanation_html && (
        <div className="why-box">
          <div className="label"><Lightbulb size={13} /> Why</div>
          <Html html={item.explanation_html} />
        </div>
      )}
      {item.excerpt_html && <Html html={item.excerpt_html} className="prose excerpt" />}
      {item.source_note && item.source_note !== "manual" && (
        <span className="source"><FileText size={13} /> {item.source_note}</span>
      )}
    </div>
  );
}

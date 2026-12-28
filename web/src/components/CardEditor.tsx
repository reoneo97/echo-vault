import { useMemo, useState } from "react";
import { Check, Plus, Trash2, X } from "lucide-react";
import type { CardFields, CardType, DeckCard } from "../lib/types";

/** What the editor needs from a card: a deck card, or a staged card being edited in triage. */
export type EditableCard = Pick<DeckCard, "type" | "question" | "answer" | "choices" | "correct_index" | "correct_value" | "explanation" | "tags">
  & { option_rationales?: string[] };

interface Props {
  card?: EditableCard; // undefined = new card
  onCancel: () => void;
  onSave: (fields: Partial<CardFields>, full: CardFields) => void;
  title?: string;
  saveLabel?: string;
}

function initial(card?: EditableCard): CardFields {
  if (!card) return { type: "mcq", question: "", answer: "", choices: ["", "", "", ""], correctIndex: 0, correctValue: true, explanation: "", tags: [] };
  const choices = card.type === "mcq" ? [...(card.choices ?? [])] : ["", "", "", ""];
  const rats = card.option_rationales ?? [];
  return {
    type: card.type, question: card.question, answer: card.answer,
    choices,
    // Per-option notes travel with their option (removed/added together), so editing options keeps them
    optionRationales: card.type === "mcq" && rats.length === choices.length ? [...rats] : [],
    correctIndex: card.correct_index ?? 0,
    correctValue: card.type === "tf" ? !!card.correct_value : true,
    explanation: card.explanation, tags: card.tags ?? [],
  };
}

/** The event payload: only fields valid for the chosen type (matches review_app/events.py CARD_FIELDS). */
function payload(f: CardFields): CardFields {
  const choices = (f.choices ?? []).map((c) => c.trim());
  const base: CardFields = { type: f.type, question: f.question.trim(), answer: f.answer.trim(), explanation: (f.explanation ?? "").trim(), tags: f.tags ?? [] };
  if (f.type === "mcq") {
    const kept = choices.map((c, i) => [c, i] as const).filter(([c]) => c);
    const correctIndex = Math.max(0, kept.findIndex(([, i]) => i === f.correctIndex));
    const rats = f.optionRationales ?? [];
    return {
      ...base, choices: kept.map(([c]) => c), correctIndex, answer: base.answer || kept[correctIndex]?.[0] || "",
      ...(rats.some(Boolean) ? { optionRationales: kept.map(([, i]) => rats[i] ?? "") } : {}),
    };
  }
  if (f.type === "tf") return { ...base, correctValue: !!f.correctValue, answer: base.answer || (f.correctValue ? "True" : "False") };
  return base;
}

function validate(p: CardFields): string | null {
  if (!p.question) return "Write a question.";
  if (p.type === "mcq") {
    if ((p.choices ?? []).length < 2) return "Multiple choice needs at least two options.";
    if (!(p.choices ?? [])[p.correctIndex ?? -1]) return "Mark the correct option.";
  }
  if (p.type === "qa" && !p.answer) return "Write an answer.";
  return null;
}

export function diffFields(before: CardFields, after: CardFields): Partial<CardFields> {
  const out: Partial<CardFields> = {};
  for (const k of Object.keys(after) as (keyof CardFields)[]) {
    if (JSON.stringify(before[k]) !== JSON.stringify(after[k])) (out as Record<string, unknown>)[k] = after[k];
  }
  // Type-specific fields must travel with a type change so the result is a valid card
  if (out.type === "mcq") { out.choices = after.choices; out.correctIndex = after.correctIndex; }
  if (out.type === "tf") out.correctValue = after.correctValue;
  return out;
}

export function CardEditor({ card, onCancel, onSave, title, saveLabel }: Props) {
  const [f, setF] = useState<CardFields>(() => initial(card));
  const [tagText, setTagText] = useState((card?.tags ?? []).join(", "));
  const [touched, setTouched] = useState(false);
  const set = (patch: Partial<CardFields>) => setF((x) => ({ ...x, ...patch }));
  const p = useMemo(() => payload({ ...f, tags: tagText.split(",").map((t) => t.trim()).filter(Boolean) }), [f, tagText]);
  const error = validate(p);
  const original = useMemo(() => (card ? payload(initial(card)) : null), [card]);
  const changes = original ? diffFields(original, p) : p;
  const answerChanged = !!card && ["answer", "choices", "correctIndex", "correctValue"].some((k) => k in changes) && !("explanation" in changes);

  const submit = () => {
    setTouched(true);
    if (error || Object.keys(changes).length === 0) return;
    onSave(changes, p);
  };

  const choices = f.choices ?? [];
  return (
    <>
      <div className="overlay" onClick={onCancel} />
      <div className="modal" role="dialog" aria-label={title ?? (card ? "Edit card" : "New card")}
        onKeyDown={(e) => { if (e.key === "Escape") onCancel(); if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) submit(); }}>
        <div className="drawer-head">
          <b style={{ fontSize: 16 }}>{title ?? (card ? "Edit card" : "New card")}</b>
          <span className="spacer" />
          <button className="btn btn-ghost btn-icon" onClick={onCancel} aria-label="Close"><X size={18} /></button>
        </div>
        <div className="drawer-body">
          <div className="segmented" role="tablist" style={{ alignSelf: "flex-start" }}>
            {(["mcq", "tf", "qa"] as CardType[]).map((t) => (
              <button key={t} className={f.type === t ? "on" : ""} onClick={() => set({ type: t })}>
                {t === "mcq" ? "Multiple choice" : t === "tf" ? "True / False" : "Q & A"}
              </button>
            ))}
          </div>
          <div className="field">
            <label htmlFor="q">{f.type === "tf" ? "Statement" : "Question"}</label>
            <textarea id="q" className="textarea" rows={3} autoFocus value={f.question} onChange={(e) => set({ question: e.target.value })}
              placeholder="Markdown and $math$ supported" />
          </div>

          {f.type === "mcq" && (
            <div className="field">
              <label>Options <span className="faint" style={{ fontWeight: 400 }}>— tick the correct one</span></label>
              <div className="stack" style={{ gap: 8 }}>
                {choices.map((c, i) => (
                  <div className="editor-choice" key={i}>
                    <button className={`radio${f.correctIndex === i ? " on" : ""}`} onClick={() => set({ correctIndex: i })} aria-label={`Mark option ${i + 1} correct`}><Check size={16} /></button>
                    <input className="input" value={c} placeholder={`Option ${i + 1}`}
                      onChange={(e) => set({ choices: choices.map((x, j) => (j === i ? e.target.value : x)) })} />
                    <button className="btn btn-ghost btn-icon" disabled={choices.length <= 2} aria-label="Remove option"
                      onClick={() => set({ choices: choices.filter((_, j) => j !== i),
                        optionRationales: (f.optionRationales ?? []).filter((_, j) => j !== i), correctIndex: (f.correctIndex ?? 0) > i ? (f.correctIndex ?? 0) - 1 : f.correctIndex === i ? 0 : f.correctIndex })}>
                      <Trash2 size={15} />
                    </button>
                  </div>
                ))}
                {choices.length < 8 && (
                  <button className="btn btn-sm btn-ghost" style={{ alignSelf: "flex-start" }} onClick={() => set({ choices: [...choices, ""], optionRationales: (f.optionRationales ?? []).length ? [...(f.optionRationales ?? []), ""] : [] })}><Plus size={14} /> Add option</button>
                )}
              </div>
            </div>
          )}

          {f.type === "tf" && (
            <div className="field">
              <label>The statement is</label>
              <div className="segmented" style={{ alignSelf: "flex-start" }}>
                <button className={f.correctValue ? "on" : ""} onClick={() => set({ correctValue: true })}>True</button>
                <button className={!f.correctValue ? "on" : ""} onClick={() => set({ correctValue: false })}>False</button>
              </div>
            </div>
          )}

          <div className="field">
            <label htmlFor="a">{f.type === "qa" ? "Answer" : "Answer text"} {f.type !== "qa" && <span className="faint" style={{ fontWeight: 400 }}>— optional, defaults to the correct option</span>}</label>
            <textarea id="a" className="textarea" rows={f.type === "qa" ? 4 : 2} value={f.answer} onChange={(e) => set({ answer: e.target.value })} />
          </div>
          <div className="field">
            <label htmlFor="w">Why <span className="faint" style={{ fontWeight: 400 }}>— shown after answering</span></label>
            <textarea id="w" className="textarea" rows={2} value={f.explanation} onChange={(e) => set({ explanation: e.target.value })}
              placeholder="Why the answer is right" />
            {answerChanged && card?.explanation && (
              <span className="small faint">The explanation is kept as it is. Update it if your change makes it wrong.</span>
            )}
          </div>
          <div className="field">
            <label htmlFor="t">Tags</label>
            <input id="t" className="input" value={tagText} onChange={(e) => setTagText(e.target.value)} placeholder="comma, separated" />
          </div>
        </div>
        <div className="drawer-foot">
          {touched && error ? <span className="small" style={{ color: "var(--bad)", alignSelf: "center" }}>{error}</span> : <span className="faint small" style={{ alignSelf: "center" }}><kbd>⌘</kbd> <kbd>↵</kbd> to save</span>}
          <span className="spacer" />
          <button className="btn" onClick={onCancel}>Cancel</button>
          <button className="btn btn-primary" onClick={submit} disabled={!!card && Object.keys(changes).length === 0}>{saveLabel ?? (card ? "Save changes" : "Create card")}</button>
        </div>
      </div>
    </>
  );
}

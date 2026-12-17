import { useState } from "react";
import { Pencil, Trash2, X } from "lucide-react";
import { StudyCard, type StudyItem } from "./StudyCard";
import { dueLabel, shortDate } from "../lib/format";
import type { DeckCard } from "../lib/types";

export function toStudy(c: DeckCard): StudyItem {
  return {
    ...c,
    choices: c.type === "mcq" ? c.choices ?? [] : [],
    correct: c.type === "mcq" ? c.correct_index ?? 0 : c.type === "tf" ? !!c.correct_value : null,
  };
}

const RATING = ["Again", "Again", "Hard", "Good", "Good", "Easy"];

export function CardDrawer({ card, today, onClose, onEdit, onDelete }: {
  card: DeckCard; today: string; onClose: () => void; onEdit: () => void; onDelete: () => void;
}) {
  const [confirm, setConfirm] = useState(false);
  return (
    <>
      <div className="overlay" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label="Card details" onKeyDown={(e) => e.key === "Escape" && onClose()}>
        <div className="drawer-head">
          <b style={{ fontSize: 15 }}>Card</b>
          {card.pending && <span className="badge">Saving…</span>}
          <span className="spacer" />
          <button className="btn btn-sm" onClick={onEdit}><Pencil size={14} /> Edit</button>
          <button className="btn btn-ghost btn-icon" onClick={onClose} aria-label="Close" autoFocus><X size={18} /></button>
        </div>
        <div className="drawer-body">
          <StudyCard item={toStudy(card)} revealed showKey />
          <div className="kv">
            <div><span>Due</span><b>{dueLabel(card.due, today)}</b></div>
            <div><span>Interval</span><b>{card.interval}d</b></div>
            <div title="Predicted chance you'd recall it today (FSRS)"><span>Recall today</span><b>{card.retrievability === null ? "—" : `${Math.round(card.retrievability * 100)}%`}</b></div>
            <div title="1 = easy, 10 = hard (FSRS)"><span>Difficulty</span><b>{card.difficulty === null ? "—" : card.difficulty.toFixed(1)}</b></div>
            <div><span>Lapses</span><b>{card.lapses}</b></div>
          </div>
          <div className="stack" style={{ gap: 8 }}>
            <div className="section-title">History <span className="faint" style={{ fontWeight: 400 }}>· {card.history.length} review{card.history.length === 1 ? "" : "s"}</span></div>
            {card.history.length === 0 ? (
              <span className="muted small">Not reviewed yet.</span>
            ) : (
              <div className="timeline">
                {card.history.map((h) => (
                  <i key={h.id} className={`q${h.quality}`} title={`${shortDate(h.day)} · ${RATING[h.quality]} · ${h.device}`}>{h.quality}</i>
                ))}
              </div>
            )}
          </div>
          <div className="small faint">
            Created {card.created_at ? shortDate(card.created_at.slice(0, 10)) : "—"}
            {card.tags.length > 0 && <> · {card.tags.map((t) => <span key={t} className="badge" style={{ marginLeft: 4 }}>{t}</span>)}</>}
            <br />
            <span className="mono">{card.id}</span>
          </div>
        </div>
        <div className="drawer-foot">
          {confirm ? (
            <>
              <span className="small" style={{ alignSelf: "center" }}>Delete on every device? This can't be undone.</span>
              <span className="spacer" />
              <button className="btn" onClick={() => setConfirm(false)}>Keep</button>
              <button className="btn btn-bad" onClick={onDelete}><Trash2 size={15} /> Delete</button>
            </>
          ) : (
            <button className="btn btn-danger" onClick={() => setConfirm(true)}><Trash2 size={15} /> Delete card</button>
          )}
        </div>
      </aside>
    </>
  );
}

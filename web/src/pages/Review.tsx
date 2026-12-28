import { useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Eye, X, PartyPopper, RotateCcw, Star, Undo2 } from "lucide-react";
import { api } from "../lib/api";
import { makeEvent, RATINGS, reviewDay } from "../lib/events";
import { useResource, useSync } from "../lib/sync";
import { useFocusMode, useKeys } from "../lib/useFocusMode";
import { fromQueue, StudyCard } from "../components/StudyCard";
import { Empty, ErrorBox, Skeleton } from "../components/ui";
import { StarButton } from "../components/StarButton";
import { isImportant, toggleImportant } from "../lib/important";

interface Result { cardId: string; eventId: string; quality: number }

export default function Review() {
  const [params] = useSearchParams();
  const all = params.get("all") === "1";
  const starred = params.get("important") === "1"; // "Review starred": only cards with the important tag
  const today = reviewDay();
  const queue = useResource(() => api.queue(today, all, starred), [today, all, starred], { live: false });
  const { enqueue } = useSync();
  const navigate = useNavigate();

  const cards = useMemo(() => (queue.data?.cards ?? []).map(fromQueue), [queue.data]);
  const [index, setIndex] = useState(0);
  const [selected, setSelected] = useState<number | boolean | null>(null);
  const [revealed, setRevealed] = useState(false);
  const [results, setResults] = useState<Result[]>([]);
  const done = cards.length > 0 && index >= cards.length;
  useFocusMode(!done && cards.length > 0);

  const card = cards[index];
  // Tags as edited this session (star toggles), over what the queue loaded
  const [tagEdits, setTagEdits] = useState<Record<string, string[]>>({});
  const tagsOf = (id: string) => tagEdits[id] ?? queue.data?.cards.find((c) => c.id === id)?.tags ?? [];
  const toggleStar = () => {
    if (!card) return;
    const tags = toggleImportant(tagsOf(card.id));
    setTagEdits((t) => ({ ...t, [card.id]: tags }));
    void enqueue(makeEvent("edit", { card_id: card.id, fields: { tags } }));
  };

  const pick = (v: number | boolean) => {
    if (revealed) return;
    setSelected(v);
    setRevealed(true);
  };

  const rate = (quality: number) => {
    if (!card || !revealed) return;
    const ev = makeEvent("review", { card_id: card.id, quality });
    void enqueue(ev);
    setResults((r) => [...r, { cardId: card.id, eventId: ev.id, quality }]);
    setIndex((i) => i + 1);
    setSelected(null);
    setRevealed(false);
    window.scrollTo({ top: 0 });
  };

  const undo = () => {
    const last = results[results.length - 1];
    if (!last) return;
    void enqueue(makeEvent("undo", { target: last.eventId }));
    setResults((r) => r.slice(0, -1));
    setIndex((i) => i - 1);
    setSelected(null);
    setRevealed(false);
  };

  useKeys((e) => {
    if (done || !card) return;
    const k = e.key.toLowerCase();
    if ((k === "z" && e.ctrlKey) || k === "backspace") { e.preventDefault(); undo(); return; }
    if (k === "s" && !e.ctrlKey && !e.metaKey) { e.preventDefault(); toggleStar(); return; }
    if (!revealed) {
      if (card.type === "mcq") {
        const i = "12345678".indexOf(k) >= 0 ? "12345678".indexOf(k) : "abcdefgh".indexOf(k);
        if (i >= 0 && i < card.choices.length) pick(i);
      } else if (card.type === "tf") {
        if (k === "t" || k === "1") pick(true);
        if (k === "f" || k === "2") pick(false);
      } else if (k === " " || k === "enter") {
        e.preventDefault();
        setRevealed(true);
      }
      return;
    }
    const r = RATINGS.find((x) => x.key === k);
    if (r) rate(r.quality);
    else if (k === " " || k === "enter") { e.preventDefault(); rate(card.type === "qa" || selected === card.correct ? 4 : 0); }
  }, [card, revealed, selected, done, results, tagEdits]);

  if (queue.error) return <div className="page page-narrow"><ErrorBox message={queue.error} onRetry={queue.reload} /></div>;
  if (queue.loading && !queue.data) {
    return <div className="page page-narrow"><Skeleton h={6} style={{ marginBottom: 18 }} /><Skeleton h={320} /></div>;
  }
  if (cards.length === 0) {
    return (
      <div className="page page-narrow">
        <Empty icon={starred ? <Star size={24} /> : <PartyPopper size={24} />} title={starred ? (all ? "No starred cards yet" : "No starred cards due") : "Nothing due"}>
          <p style={{ margin: 0 }}>{starred
            ? all ? "Star a card (S) in Review, Triage or Cards to add it here." : "Want to go through every starred card anyway?"
            : "You're all caught up. Want to go through everything anyway?"}</p>
          <div className="row" style={{ marginTop: 8 }}>
            <Link to="/" className="btn">Dashboard</Link>
            {!all && <Link to={starred ? "/review?important=1&all=1" : "/review?all=1"} className="btn btn-primary">{starred ? "Review all starred" : "Review all cards"}</Link>}
          </div>
        </Empty>
      </div>
    );
  }

  if (done) {
    const correct = results.filter((r) => r.quality >= 2).length; // Hard counts as recalled (FSRS)
    const pct = results.length ? Math.round((correct / results.length) * 100) : 0;
    return (
      <div className="page page-narrow">
        <div className="panel summary">
          <div className="faint small" style={{ fontWeight: 600, textTransform: "uppercase", letterSpacing: ".05em" }}>Session complete</div>
          <div className="big">{pct}%</div>
          <div className="muted">{correct} of {results.length} remembered</div>
          <div className="dist">
            {RATINGS.map((r) => (
              <div key={r.quality}>
                <b className={`rate-${r.quality}`}>{results.filter((x) => x.quality === r.quality).length}</b>
                <span className="small muted">{r.label}</span>
              </div>
            ))}
          </div>
          <div className="row" style={{ justifyContent: "center" }}>
            <button className="btn" onClick={undo}><Undo2 size={16} /> Undo last</button>
            <button className="btn btn-primary" onClick={() => navigate("/")}>Done</button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="page page-narrow">
      <div className="session-top">
        <Link to="/" className="btn btn-sm session-exit" aria-label="End session" title="End session — your ratings are already saved"><X size={15} /> End</Link>
        <div className="progress"><span style={{ width: `${(index / cards.length) * 100}%` }} /></div>
        <span className="counter">{starred && <Star size={12} fill="currentColor" style={{ marginRight: 4 }} />}{index + 1} / {cards.length}</span>
        <StarButton on={isImportant(tagsOf(card.id))} onToggle={toggleStar} kbd="S" />
        <button className="btn btn-ghost btn-icon" onClick={undo} disabled={!results.length} aria-label="Undo" title="Undo (Backspace)">
          <RotateCcw size={17} />
        </button>
      </div>

      <StudyCard key={card.id} item={card} revealed={revealed} selected={selected} onSelect={pick} />

      <div className="dock">
        {revealed ? (
          <div className="ratings">
            {RATINGS.map((r) => (
              <button key={r.quality} className={`btn rate rate-${r.quality}`} onClick={() => rate(r.quality)}>
                {r.label}
                <small><kbd>{r.key}</kbd></small>
              </button>
            ))}
          </div>
        ) : card.type === "qa" ? (
          <button className="btn btn-primary btn-lg" style={{ width: "100%" }} onClick={() => setRevealed(true)}>
            <Eye size={18} /> Show answer <kbd>space</kbd>
          </button>
        ) : (
          <div className="faint small" style={{ textAlign: "center" }}>
            Pick an answer {card.type === "mcq" ? <>· <kbd>1</kbd>–<kbd>{card.choices.length}</kbd></> : <>· <kbd>T</kbd> / <kbd>F</kbd></>}
          </div>
        )}
      </div>
    </div>
  );
}

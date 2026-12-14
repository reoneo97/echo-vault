import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Check, CheckCheck, ChevronLeft, ChevronRight, Inbox, Undo2, X } from "lucide-react";
import { api } from "../lib/api";
import { load, makeEvent, MAX_COMMENT, REASONS, save, type LogEvent, type Reason } from "../lib/events";
import { useResource, useSync } from "../lib/sync";
import { useFocusMode, useKeys } from "../lib/useFocusMode";
import { noteTitle } from "../lib/format";
import { fromStaged, StudyCard } from "../components/StudyCard";
import { Empty, ErrorBox, Skeleton, useToast } from "../components/ui";

// Decisions wait here (persisted) until saved, so they can be undone: once sent, the earliest decision wins.
const DRAFTS_KEY = "triage-drafts";
interface Note { reasons: Reason[]; comment: string }
type Drafts = Record<string, LogEvent>;

export default function Triage() {
  const staged = useResource(() => api.staged(), [], { live: false });
  const { enqueue } = useSync();
  const toast = useToast();
  const items = useMemo(() => (staged.data?.cards ?? []).map(fromStaged), [staged.data]);
  const [drafts, setDrafts] = useState<Drafts>(() => load<Drafts>(DRAFTS_KEY, {}));
  const [notes, setNotes] = useState<Record<string, Note>>({});
  const [index, setIndex] = useState(0);
  const commentRef = useRef<HTMLTextAreaElement>(null);
  useFocusMode(items.length > 0);

  useEffect(() => save(DRAFTS_KEY, drafts), [drafts]);

  // Group by note, keep that order for keyboard navigation
  const groups = useMemo(() => {
    const m = new Map<string, typeof items>();
    for (const it of items) m.set(it.source_note, [...(m.get(it.source_note) ?? []), it]);
    return [...m.entries()];
  }, [items]);
  const flat = useMemo(() => groups.flatMap(([, g]) => g), [groups]);
  const card = flat[index];
  const draftFor = (id: string) => drafts[id];
  const decidedCount = flat.filter((c) => drafts[c.id]).length;
  const note = (card && notes[card.id]) ?? { reasons: [], comment: "" };

  const commit = useCallback(() => {
    const events = Object.values(load<Drafts>(DRAFTS_KEY, {}));
    if (events.length === 0) return 0;
    void enqueue(...events);
    setDrafts({});
    save(DRAFTS_KEY, {});
    return events.length;
  }, [enqueue]);

  // Leaving the page or the app saves pending decisions
  useEffect(() => {
    const onHide = () => document.visibilityState === "hidden" && commit();
    document.addEventListener("visibilitychange", onHide);
    return () => {
      document.removeEventListener("visibilitychange", onHide);
      commit();
    };
  }, [commit]);

  const nextUndecided = (from: number, d: Drafts) => {
    for (let k = 1; k <= flat.length; k++) {
      const j = (from + k) % flat.length;
      if (!d[flat[j].id]) return j;
    }
    return from;
  };

  const decide = (kind: "accept" | "reject") => {
    if (!card) return;
    const n = notes[card.id];
    const comment = (n?.comment ?? "").trim().slice(0, MAX_COMMENT);
    const ev = makeEvent(kind, {
      card_id: card.id,
      ...(n?.reasons.length ? { reasons: n.reasons } : {}),
      ...(comment ? { comment } : {}),
    });
    const next = { ...drafts, [card.id]: ev };
    setDrafts(next);
    if (Object.keys(next).length >= flat.length || flat.every((c) => next[c.id])) {
      const saved = commit();
      toast({ text: `All done — saved ${saved} decision${saved === 1 ? "" : "s"}` });
    } else {
      setIndex(nextUndecided(index, next));
    }
  };

  const undoLast = () => {
    const entries = Object.entries(drafts).sort((a, b) => b[1].ts.localeCompare(a[1].ts));
    if (!entries.length) return;
    const [id] = entries[0];
    const { [id]: _, ...rest } = drafts;
    setDrafts(rest);
    const i = flat.findIndex((c) => c.id === id);
    if (i >= 0) setIndex(i);
  };

  const undoCard = (id: string) => {
    const { [id]: _, ...rest } = drafts;
    setDrafts(rest);
  };

  const setNote = (patch: Partial<Note>) => card && setNotes((ns) => ({ ...ns, [card.id]: { ...note, ...patch } }));
  const toggleReason = (r: Reason) =>
    setNote({ reasons: note.reasons.includes(r) ? note.reasons.filter((x) => x !== r) : [...note.reasons, r] });

  useKeys((e) => {
    if (!card) return;
    const k = e.key.toLowerCase();
    if (k === "a") decide("accept");
    else if (k === "r" || k === "x") decide("reject");
    else if (k === "j" || k === "arrowdown" || k === "arrowright") setIndex((i) => Math.min(flat.length - 1, i + 1));
    else if (k === "k" || k === "arrowup" || k === "arrowleft") setIndex((i) => Math.max(0, i - 1));
    else if (k === "u" || k === "backspace") { e.preventDefault(); undoLast(); }
    else if (k === "c") { e.preventDefault(); commentRef.current?.focus(); }
  }, [card, notes, drafts, flat, index]);

  if (staged.error) return <div className="page"><ErrorBox message={staged.error} onRetry={staged.reload} /></div>;
  if (staged.loading && !staged.data) return <div className="page"><Skeleton h={360} /></div>;
  if (flat.length === 0) {
    return (
      <div className="page page-narrow">
        <Empty icon={<Inbox size={24} />} title="Inbox zero">
          <p style={{ margin: 0 }}>No new cards waiting. Generate some from your notes and they'll show up here.</p>
          <div className="row" style={{ marginTop: 8 }}>
            <Link to="/generate" className="btn btn-primary">Generate cards</Link>
            <Link to="/" className="btn">Dashboard</Link>
          </div>
        </Empty>
      </div>
    );
  }

  const draft = card ? draftFor(card.id) : undefined;
  const pendingCount = Object.keys(drafts).length;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Triage</h1>
          <div className="sub">{flat.length - decidedCount} of {flat.length} new cards left · keep what's worth remembering</div>
        </div>
      </div>

      {pendingCount > 0 && (
        <div className="save-banner">
          <span><b>{pendingCount}</b> decision{pendingCount === 1 ? "" : "s"} not saved yet</span>
          <span className="spacer" />
          <button className="btn btn-sm btn-ghost" onClick={undoLast}><Undo2 size={14} /> Undo <kbd>U</kbd></button>
          <button className="btn btn-sm btn-primary" onClick={() => { const n = commit(); toast({ text: `Saved ${n} decision${n === 1 ? "" : "s"}` }); }}>
            <CheckCheck size={14} /> Save now
          </button>
        </div>
      )}

      <div className="triage">
        <div className="panel triage-list" aria-label="New cards">
          {groups.map(([path, g]) => (
            <div key={path}>
              <div className="tl-group truncate" title={path}>{noteTitle(path)}</div>
              {g.map((it) => {
                const d = drafts[it.id];
                const i = flat.indexOf(it);
                return (
                  <button key={it.id} className={`tl-item${i === index ? " active" : ""}${d ? " decided" : ""}`} onClick={() => setIndex(i)}>
                    <span className={`tl-mark${d ? ` ${d.type}` : ""}`}>{d?.type === "accept" ? <Check size={11} /> : d ? <X size={11} /> : null}</span>
                    <span className="q">{it.question_html.replace(/<[^>]+>/g, "")}</span>
                  </button>
                );
              })}
            </div>
          ))}
        </div>

        <div className="stack" style={{ gap: 14 }}>
          <div className="row">
            <button className="btn btn-ghost btn-icon" onClick={() => setIndex((i) => Math.max(0, i - 1))} disabled={index === 0} aria-label="Previous"><ChevronLeft size={18} /></button>
            <span className="counter">{index + 1} / {flat.length}</span>
            <button className="btn btn-ghost btn-icon" onClick={() => setIndex((i) => Math.min(flat.length - 1, i + 1))} disabled={index >= flat.length - 1} aria-label="Next"><ChevronRight size={18} /></button>
            <span className="spacer" />
            {draft && (
              <span className={`badge ${draft.type === "accept" ? "badge-new" : "badge-due"}`}>
                {draft.type === "accept" ? "Accepted" : "Rejected"}
                <button className="btn-ghost" style={{ border: 0, background: "none", cursor: "pointer", padding: 0, color: "inherit" }} onClick={() => undoCard(card.id)} aria-label="Undo decision"><Undo2 size={12} /></button>
              </span>
            )}
          </div>

          <StudyCard key={card.id} item={card} revealed showKey />

          <div className="panel panel-pad stack" style={{ gap: 12 }}>
            <div className="label">Why keep or reject? <span className="faint" style={{ fontWeight: 400 }}>— optional, saved with the decision</span></div>
            <div className="row row-wrap" style={{ gap: 8 }}>
              {REASONS.map((r) => (
                <button key={r} className={`chip${note.reasons.includes(r) ? " on" : ""}`} onClick={() => toggleReason(r)} disabled={!!draft}>
                  {r.replace(/-/g, " ")}
                </button>
              ))}
            </div>
            <textarea ref={commentRef} className="textarea" rows={2} maxLength={MAX_COMMENT} disabled={!!draft}
              placeholder={draft ? "Undo the decision to change the note" : "Comment (C)…"}
              value={draft ? String(draft.comment ?? "") : note.comment}
              onChange={(e) => setNote({ comment: e.target.value })}
              onKeyDown={(e) => { if (e.key === "Escape") (e.target as HTMLTextAreaElement).blur(); }} />
          </div>

          <div className="dock">
            <div className="decide-bar">
              <button className="btn btn-bad" onClick={() => decide("reject")}><X size={18} /> Reject <kbd>R</kbd></button>
              <button className="btn btn-good" onClick={() => decide("accept")}><Check size={18} /> Accept <kbd>A</kbd></button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowDownToLine, ArrowUpToLine, Check, CheckCheck, ChevronLeft, ChevronRight, FileX, Inbox, Pencil, Undo2, X } from "lucide-react";
import { api } from "../lib/api";
import { load, makeEvent, MAX_COMMENT, REASONS, save, type LogEvent, type Reason } from "../lib/events";
import { IMPORTANT, isImportant } from "../lib/important";
import { StarButton } from "../components/StarButton";
import { useResource, useSync } from "../lib/sync";
import { useFocusMode, useKeys } from "../lib/useFocusMode";
import { noteTitle } from "../lib/format";
import { fromStaged, StudyCard, type StudyItem } from "../components/StudyCard";
import { CardEditor, type EditableCard } from "../components/CardEditor";
import { renderMarkdown } from "../lib/markdown";
import type { CardFields, RecapOrigin, StagedCard } from "../lib/types";
import { Empty, ErrorBox, Skeleton, useToast } from "../components/ui";

// Decisions wait here (persisted) until saved, so they can be undone: once sent, the earliest decision wins.
const DRAFTS_KEY = "triage-drafts";
// Edits made before accepting. Sent as an "edit" event right after the accept, so the card enters the
// deck already corrected (review_app/cards.py applies edits on top of accepted staged cards).
const EDITS_KEY = "triage-edits";
// Notes (group keys) moved to the bottom of the list for now, with when: later ones sit lower.
// Per device; a key drops out once its note has no pending cards left.
const LATER_KEY = "triage-later";
type Later = Record<string, string>;
interface Note { reasons: Reason[]; comment: string }
type Drafts = Record<string, LogEvent>;
type Edits = Record<string, Partial<CardFields>>;


/** The staged card with any pending edits, in the shape the editor takes. */
function editable(c: StagedCard, e: Partial<CardFields> = {}): EditableCard {
  const choices = c.type === "mcq" ? c.choices ?? [] : [];
  return {
    type: e.type ?? c.type,
    question: e.question ?? c.question,
    answer: e.answer ?? c.answer,
    choices: e.choices ?? choices,
    correct_index: e.correctIndex ?? Math.max(0, choices.indexOf(c.correct_answer ?? "")),
    correct_value: e.correctValue ?? !!c.correct_value,
    explanation: e.explanation ?? c.explanation,
    option_rationales: e.optionRationales ?? c.option_rationales,
    tags: e.tags ?? [],
  };
}

/** What the card will look like once accepted with these edits. Mirrors the server's rule: the "why"
 * (explanation, per-option notes) changes only when the edit sets it. */
function preview(c: StagedCard, e?: Partial<CardFields>): StudyItem {
  const base = fromStaged(c);
  if (!e || Object.keys(e).length === 0) return base;
  const f = editable(c, e);
  const choices = f.type === "mcq" ? f.choices ?? [] : [];
  const explanation_html = "explanation" in e ? (f.explanation ? renderMarkdown(f.explanation) : undefined) : base.explanation_html;
  const rationales_html = f.type !== "mcq" ? undefined
    : e.optionRationales ? (e.optionRationales.length === choices.length ? e.optionRationales.map((r) => renderMarkdown(r)) : undefined)
    : base.rationales_html?.length === choices.length ? base.rationales_html : undefined;
  return {
    ...base,
    type: f.type,
    question_html: renderMarkdown(f.question),
    answer_html: renderMarkdown(f.answer),
    choices,
    correct: f.type === "mcq" ? f.correct_index ?? 0 : f.type === "tf" ? !!f.correct_value : null,
    explanation_html,
    rationales_html,
  };
}

// A chat recap's cards are grouped (and rejected) per topic; other cards per note.
const SEP = "\u0000";
function groupKey(c: StagedCard): string {
  return c.origin ? `${c.source_note}${SEP}${c.origin.topic}` : c.source_note;
}
function groupLabel(key: string): string {
  const [path, topic] = key.split(SEP);
  return topic ? `Chat · ${topic}` : noteTitle(path);
}

/** Notes saved for later go to the bottom, the most recently deferred last; the rest keep their order. */
function orderGroups<T>(groups: [string, T][], later: Later): [string, T][] {
  const now = groups.filter(([k]) => !later[k]);
  const deferred = groups.filter(([k]) => later[k]).sort((a, b) => later[a[0]].localeCompare(later[b[0]]));
  return [...now, ...deferred];
}

const VERDICT_LABEL: Record<RecapOrigin["verdict"], string> = {
  corrected: "You were corrected", refined: "Your take was refined", confirmed: "You had it right",
  answered: "Answered", info: "Explained", unstated: "Unclear in the source",
};

function RecapOriginLine({ origin }: { origin: RecapOrigin }) {
  return (
    <div className="recap-origin">
      <span className={`badge recap-${origin.verdict}`}>{VERDICT_LABEL[origin.verdict] ?? origin.verdict}</span>
      <span className="truncate" title={origin.question}>From a chat: {origin.question}</span>
      {origin.chat_url && <a href={origin.chat_url} target="_blank" rel="noreferrer">Open chat</a>}
      {origin.related_notes.length > 0 && (
        <span className="faint truncate" title={origin.related_notes.join(", ")}>· related: {origin.related_notes.map(noteTitle).join(", ")}</span>
      )}
    </div>
  );
}

export default function Triage() {
  const staged = useResource(() => api.staged(), [], { live: false });
  const { enqueue } = useSync();
  const toast = useToast();
  const items = useMemo(() => staged.data?.cards ?? [], [staged.data]);
  const [drafts, setDraftsState] = useState<Drafts>(() => load<Drafts>(DRAFTS_KEY, {}));
  const [edits, setEditsState] = useState<Edits>(() => load<Edits>(EDITS_KEY, {}));
  const [editing, setEditing] = useState(false);
  // Write through to storage at once: commit() reads storage, and may run in the same tick as a change.
  const setDrafts = (d: Drafts) => { save(DRAFTS_KEY, d); setDraftsState(d); };
  const setEdits = (e: Edits) => { save(EDITS_KEY, e); setEditsState(e); };
  const [later, setLaterState] = useState<Later>(() => load<Later>(LATER_KEY, {}));
  const setLater = (l: Later) => { save(LATER_KEY, l); setLaterState(l); };
  const [notes, setNotes] = useState<Record<string, Note>>({});
  const [index, setIndex] = useState(0);
  // Cards rejected together by "Reject note", so one undo brings them all back
  const [bulk, setBulk] = useState<string[]>([]);
  const commentRef = useRef<HTMLTextAreaElement>(null);
  useFocusMode(items.length > 0);


  // Group by note (a chat recap by topic), keep that order for keyboard navigation
  const groups = useMemo(() => {
    const m = new Map<string, typeof items>();
    for (const it of items) m.set(groupKey(it), [...(m.get(groupKey(it)) ?? []), it]);
    return orderGroups([...m.entries()], later);
  }, [items, later]);
  const firstLater = groups.findIndex(([k]) => later[k]);

  // Forget notes that have left the queue, so a note that comes back later starts at its usual place
  useEffect(() => {
    if (!staged.data) return;
    const live = new Set(items.map(groupKey));
    const kept = Object.fromEntries(Object.entries(later).filter(([k]) => live.has(k)));
    if (Object.keys(kept).length !== Object.keys(later).length) setLater(kept);
  }, [staged.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const flat = useMemo(() => groups.flatMap(([, g]) => g), [groups]);
  const card = flat[index];
  const draftFor = (id: string) => drafts[id];
  const decidedCount = flat.filter((c) => drafts[c.id]).length;
  const note = (card && notes[card.id]) ?? { reasons: [], comment: "" };

  const commit = useCallback(() => {
    const decisions = Object.values(load<Drafts>(DRAFTS_KEY, {}));
    if (decisions.length === 0) return 0;
    const pendingEdits = load<Edits>(EDITS_KEY, {});
    const events: LogEvent[] = [];
    for (const raw of decisions) {
      const { comment, ...rest } = raw;
      const text = typeof comment === "string" ? comment.trim() : "";
      const d = (text ? { ...rest, comment: text } : rest) as LogEvent;
      events.push(d);
      const id = String(d.card_id);
      const fields = pendingEdits[id];
      if (d.type === "accept" && fields && Object.keys(fields).length) events.push(makeEvent("edit", { card_id: id, fields }));
      delete pendingEdits[id]; // a rejected card's edits are dropped with it
    }
    void enqueue(...events);
    save(DRAFTS_KEY, {});
    save(EDITS_KEY, pendingEdits);
    setDraftsState({});
    setEditsState(pendingEdits);
    return decisions.length;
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

  /** Reject every undecided card from one note (or one recap topic). Already-decided cards keep their decision. */
  const rejectNote = (key: string) => {
    const ids = flat.filter((c) => groupKey(c) === key && !drafts[c.id]).map((c) => c.id);
    if (!ids.length) return;
    const next = { ...drafts };
    for (const id of ids) {
      next[id] = makeEvent("reject", { card_id: id, reasons: ["not-worth-knowing"], comment: "Rejected the whole note" });
    }
    setDrafts(next);
    setBulk(ids);
    if (!flat.every((c) => next[c.id])) setIndex(nextUndecided(index, next));
    toast({ text: `Rejected ${ids.length} card${ids.length === 1 ? "" : "s"} from ${groupLabel(key)} — U to undo` });
  };

  /** Move a note's cards to the bottom of the list (or bring them back) and go on to the next note. */
  const toggleLater = (key: string) => {
    const next = { ...later };
    if (next[key]) delete next[key];
    else next[key] = new Date().toISOString();
    setLater(next);
    const order = orderGroups(groups, next).flatMap(([, g]) => g);
    if (next[key]) {
      const j = order.findIndex((c) => groupKey(c) !== key && !drafts[c.id]);
      setIndex(j >= 0 ? j : order.findIndex((c) => groupKey(c) === key));
      toast({ text: `Moved ${groupLabel(key)} to the bottom` });
    } else {
      setIndex(Math.max(0, order.findIndex((c) => groupKey(c) === key)));
    }
  };

  const undoLast = () => {
    const entries = Object.entries(drafts).sort((a, b) => b[1].ts.localeCompare(a[1].ts));
    if (!entries.length) return;
    const [id] = entries[0];
    if (bulk.includes(id)) {
      const rest = { ...drafts };
      for (const b of bulk) delete rest[b];
      setDrafts(rest);
      setBulk([]);
      const i = flat.findIndex((c) => c.id === bulk[0]);
      if (i >= 0) setIndex(i);
      return;
    }
    const { [id]: _, ...rest } = drafts;
    setDrafts(rest);
    const i = flat.findIndex((c) => c.id === id);
    if (i >= 0) setIndex(i);
  };

  const undoCard = (id: string) => {
    const { [id]: _, ...rest } = drafts;
    setDrafts(rest);
  };

  // While a decision is unsaved its reasons and comment stay editable: changes go to the note and,
  // if the card is already decided, into the pending decision event too.
  const currentDraft = card ? drafts[card.id] : undefined;
  const shown: Note = currentDraft
    ? { reasons: (currentDraft.reasons as Reason[] | undefined) ?? [], comment: String(currentDraft.comment ?? "") }
    : note;
  const setNote = (patch: Partial<Note>) => {
    if (!card) return;
    const merged = { ...shown, ...patch };
    setNotes((ns) => ({ ...ns, [card.id]: merged }));
    if (currentDraft) {
      const { reasons: _r, comment: _c, ...rest } = currentDraft;
      const comment = merged.comment.slice(0, MAX_COMMENT); // trimmed when saved
      setDrafts({ ...drafts, [card.id]: { ...rest, ...(merged.reasons.length ? { reasons: merged.reasons } : {}), ...(comment.trim() ? { comment } : {}) } as LogEvent });
    }
  };
  const toggleReason = (r: Reason) =>
    setNote({ reasons: shown.reasons.includes(r) ? shown.reasons.filter((x) => x !== r) : [...shown.reasons, r] });

  const saveEdit = (changes: Partial<CardFields>) => {
    if (!card) return;
    setEdits({ ...edits, [card.id]: { ...edits[card.id], ...changes } });
    setEditing(false);
    decide("accept");
  };

  // Star = the "important" tag, sent as an edit with the accept. Key-insight cards start starred.
  const starredOf = (c: StagedCard) => {
    const t = edits[c.id]?.tags;
    return t ? isImportant(t) : !!c.insight;
  };
  const toggleStar = () => {
    if (!card) return;
    const on = !starredOf(card);
    const { tags: _, ...rest } = edits[card.id] ?? {};
    const next = on === !!card.insight ? rest : { ...rest, tags: on ? [IMPORTANT] : [] };
    if (Object.keys(next).length) setEdits({ ...edits, [card.id]: next });
    else { const { [card.id]: __, ...others } = edits; setEdits(others); }
  };

  const discardEdits = (id: string) => {
    const { [id]: _, ...rest } = edits;
    setEdits(rest);
  };

  useKeys((e) => {
    if (!card || editing) return;
    const k = e.key.toLowerCase();
    if (k === "e") { e.preventDefault(); setEditing(true); }
    else if (k === "a") decide("accept");
    else if (k === "r" || k === "x") decide("reject");
    else if (k === "j" || k === "arrowdown" || k === "arrowright") setIndex((i) => Math.min(flat.length - 1, i + 1));
    else if (k === "k" || k === "arrowup" || k === "arrowleft") setIndex((i) => Math.max(0, i - 1));
    else if (k === "u" || k === "backspace") { e.preventDefault(); undoLast(); }
    else if (k === "c") { e.preventDefault(); commentRef.current?.focus(); }
    else if (k === "n") rejectNote(groupKey(card));
    else if (k === "s") { e.preventDefault(); toggleStar(); }
    else if (k === "l") toggleLater(groupKey(card));
  }, [card, notes, drafts, edits, editing, flat, index, bulk, later, groups]);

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
          <div className="sub">
            {flat.length - decidedCount} of {flat.length} new cards left
            {firstLater >= 0 ? ` · ${groups.length - firstLater} note${groups.length - firstLater === 1 ? "" : "s"} saved for later` : " · keep what's worth remembering"}
          </div>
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
          {groups.map(([path, g], gi) => (
            <div key={path}>
              {gi === firstLater && <div className="tl-later">Later</div>}
              <div className="tl-group">
                <span className="truncate" title={path}>{groupLabel(path)}</span>
                <button className="tl-group-x tl-group-later" onClick={() => toggleLater(path)}
                  title={later[path] ? "Bring this note back to its place" : "Move this note to the bottom for now"}
                  aria-label={later[path] ? `Bring ${groupLabel(path)} back` : `Move ${groupLabel(path)} to the bottom`}>
                  {later[path] ? <ArrowUpToLine size={13} /> : <ArrowDownToLine size={13} />}
                </button>
                {g.some((it) => !drafts[it.id]) && (
                  <button className="tl-group-x" onClick={() => rejectNote(path)} title="Reject all cards from this group" aria-label={`Reject all cards from ${groupLabel(path)}`}><FileX size={13} /></button>
                )}
              </div>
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
            <Link to="/" className="btn btn-sm session-exit mobile-only" aria-label="Done — save and leave" title="Save decisions and leave"><X size={15} /> Done</Link>
            <button className="btn btn-ghost btn-icon" onClick={() => setIndex((i) => Math.max(0, i - 1))} disabled={index === 0} aria-label="Previous"><ChevronLeft size={18} /></button>
            <span className="counter">{index + 1} / {flat.length}</span>
            <button className="btn btn-ghost btn-icon" onClick={() => setIndex((i) => Math.min(flat.length - 1, i + 1))} disabled={index >= flat.length - 1} aria-label="Next"><ChevronRight size={18} /></button>
            <span className="spacer" />
            <StarButton on={starredOf(card)} onToggle={toggleStar} kbd="S" />
            <button className="btn btn-sm btn-ghost" onClick={() => toggleLater(groupKey(card))}
              title={later[groupKey(card)] ? "Bring this note back to its place" : "Move this note's cards to the bottom of the list for now"}>
              {later[groupKey(card)] ? <><ArrowUpToLine size={14} /> Bring back</> : <><ArrowDownToLine size={14} /> Later</>} <kbd>L</kbd>
            </button>
            {flat.some((c) => groupKey(c) === groupKey(card) && !drafts[c.id]) && (
              <button className="btn btn-sm btn-ghost" onClick={() => rejectNote(groupKey(card))} title={card.origin ? "Reject every undecided card from this recap topic" : "Reject every undecided card from this note"}>
                <FileX size={14} /> {card.origin ? "Reject topic" : "Reject note"} <kbd>N</kbd>
              </button>
            )}
            {edits[card.id] && Object.keys(edits[card.id]).some((k) => k !== "tags") && (
              <span className="badge">
                Edited
                <button style={{ border: 0, background: "none", cursor: "pointer", padding: 0, color: "inherit" }} onClick={() => discardEdits(card.id)} aria-label="Discard edits" title="Discard edits"><X size={12} /></button>
              </span>
            )}
            {draft && (
              <span className={`badge ${draft.type === "accept" ? "badge-new" : "badge-due"}`}>
                {draft.type === "accept" ? "Accepted" : "Rejected"}
                <button className="btn-ghost" style={{ border: 0, background: "none", cursor: "pointer", padding: 0, color: "inherit" }} onClick={() => undoCard(card.id)} aria-label="Undo decision"><Undo2 size={12} /></button>
              </span>
            )}
          </div>

          {card.origin && <RecapOriginLine origin={card.origin} />}
          {card.insight && <div className="recap-origin"><span className="badge insight-badge">Key insight</span><span>The paper's core idea</span></div>}
          <StudyCard key={card.id} item={preview(card, edits[card.id])} revealed showKey />

          <div className="panel panel-pad stack" style={{ gap: 12 }}>
            <div className="label">Why keep or reject? <span className="faint" style={{ fontWeight: 400 }}>— optional, editable until saved</span></div>
            <div className="row row-wrap" style={{ gap: 8 }}>
              {REASONS.map((r) => (
                <button key={r} className={`chip${shown.reasons.includes(r) ? " on" : ""}`} onClick={() => toggleReason(r)}>
                  {r.replace(/-/g, " ")}
                </button>
              ))}
            </div>
            <textarea ref={commentRef} className="textarea" rows={2} maxLength={MAX_COMMENT}
              placeholder="Comment (C)…"
              value={shown.comment}
              onChange={(e) => setNote({ comment: e.target.value })}
              onKeyDown={(e) => { if (e.key === "Escape") (e.target as HTMLTextAreaElement).blur(); }} />
          </div>

          <div className="dock">
            <div className="decide-bar">
              <button className="btn btn-bad" onClick={() => decide("reject")}><X size={18} /> Reject <kbd>R</kbd></button>
              <button className="btn decide-edit" onClick={() => setEditing(true)} aria-label="Edit, then accept"><Pencil size={17} /> <span className="decide-edit-label">Edit</span> <kbd>E</kbd></button>
              <button className="btn btn-good" onClick={() => decide("accept")}><Check size={18} /> Accept <kbd>A</kbd></button>
            </div>
          </div>
        </div>
      </div>
      {editing && card && (
        <CardEditor key={card.id} card={editable(card, edits[card.id])} title="Edit before accepting" saveLabel="Save & accept"
          onCancel={() => setEditing(false)} onSave={(changes) => saveEdit(changes)} />
      )}
    </div>
  );
}

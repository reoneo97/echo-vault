import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Check, ChevronLeft, ChevronRight, Eye, Loader2, Scale, ThumbsUp } from "lucide-react";
import {
  backend, type CompareCard, type CompareNote, type CompareRun, type CompareVote, type Comparison as Comp, type Side,
} from "../lib/backend";
import { renderMarkdown } from "../lib/markdown";
import { noteTitle } from "../lib/format";
import { Html, MathText } from "../components/Html";
import { ErrorBox, Skeleton, useToast } from "../components/ui";
import { MLFLOW, num, pct, shortModel } from "./Experiments";

const SIDES: Side[] = ["1", "2"];
const TYPE = { multiple_choice: ["mcq", "MCQ"], true_false: ["tf", "True / False"], standard: ["qa", "Q&A"] } as const;

function CardView({ card, kept, onKeep, locked }: { card: CompareCard; kept: boolean; onKeep: () => void; locked: boolean }) {
  const [cls, label] = TYPE[card.type] ?? TYPE.standard;
  return (
    <article className={`cmp-card${kept ? " kept" : ""}`}>
      <div className="row" style={{ gap: 8 }}>
        <span className={`badge badge-${cls}`}>{label}</span>
        <span className="spacer" />
        <button className={`keep-btn${kept ? " on" : ""}`} onClick={onKeep} disabled={locked} aria-pressed={kept}
          title="Would you accept this card in Triage?">
          <ThumbsUp size={13} /> {kept ? "Keep" : "Keep?"}
        </button>
      </div>
      <Html html={renderMarkdown(card.question)} className="prose cmp-q" />
      {card.type === "multiple_choice" && card.options ? (
        <ul className="cmp-options">
          {card.options.map((o, i) => (
            <li key={i} className={o === card.correct_answer ? "correct" : ""}>
              <MathText text={o} />
              {card.option_rationales?.[i] && <div className="why"><MathText text={card.option_rationales[i]} /></div>}
            </li>
          ))}
        </ul>
      ) : (
        <div className="cmp-answer"><Html html={renderMarkdown(card.answer)} className="prose" /></div>
      )}
      {card.explanation && (
        <details className="cmp-why">
          <summary>Why</summary>
          <Html html={renderMarkdown(card.explanation)} className="prose" />
        </details>
      )}
    </article>
  );
}

function RunColumn({ side, run, keep, onKeep, locked, winner }: {
  side: Side; run: CompareRun | null; keep: boolean[]; onKeep: (i: number) => void; locked: boolean; winner: boolean;
}) {
  return (
    <div className={`cmp-col${winner ? " winner" : ""}`}>
      <div className="cmp-col-head">
        <span className="arm-tag">Run {side}</span>
        {run?.arm && <span className="small">Arm {run.arm} · {shortModel(run.model_used || "")}</span>}
        <span className="spacer" />
        {run && <span className="faint small">{run.cards.length} card{run.cards.length === 1 ? "" : "s"}</span>}
      </div>
      {run?.arm && (
        <div className="faint small">
          {num(run.seconds)}s · {run.input_tokens ?? 0} in / {run.output_tokens ?? 0} out tokens
          {run.generated != null && ` · critic kept ${run.approved}/${run.generated}`}
        </div>
      )}
      {!run ? <div className="cmp-pending"><Loader2 size={16} className="spin" /> Generating…</div>
        : run.error ? <div className="cmp-pending bad">This run failed{run.error_text ? `: ${run.error_text}` : ""}.</div>
        : run.cards.length === 0 ? <div className="cmp-pending">No cards — the critic rejected everything.</div>
        : run.cards.map((c, i) => <CardView key={i} card={c} kept={!!keep[i]} onKeep={() => onKeep(i)} locked={locked} />)}
    </div>
  );
}

type Draft = { keep: Record<Side, boolean[]>; comment: string };
const emptyDraft = (n: CompareNote): Draft => ({
  keep: { "1": n.vote?.keep?.["1"] ?? [], "2": n.vote?.keep?.["2"] ?? [] }, comment: n.vote?.comment ?? "",
});

function NotePane({ comp, index, onSaved, onNext }: { comp: Comp; index: number; onSaved: (c: Comp) => void; onNext?: () => void }) {
  const toast = useToast();
  const note = comp.notes[index];
  const [draft, setDraft] = useState<Draft>(() => emptyDraft(note));
  const [showNote, setShowNote] = useState(false);
  const [saving, setSaving] = useState(false);
  const locked = !!comp.revealed_at;
  useEffect(() => { setDraft(emptyDraft(note)); setShowNote(false); }, [comp.id, index]); // eslint-disable-line react-hooks/exhaustive-deps
  const ready = note.status === "done" && SIDES.every((s) => note.runs[s]);

  const save = useCallback(async (winner: CompareVote["winner"], d: Draft = draft) => {
    setSaving(true);
    try {
      onSaved(await backend.vote(comp.id, index, { winner, keep: d.keep, comment: d.comment }));
    } catch (e) {
      toast({ text: `Couldn't save: ${e instanceof Error ? e.message : String(e)}` });
    } finally { setSaving(false); }
  }, [comp.id, index, draft, onSaved, toast]);

  const toggleKeep = (side: Side, i: number) => {
    const arr = [...draft.keep[side]];
    const n = note.runs[side]?.cards.length ?? 0;
    while (arr.length < n) arr.push(false);
    arr[i] = !arr[i];
    const next = { ...draft, keep: { ...draft.keep, [side]: arr } };
    setDraft(next);
    if (note.vote) void save(note.vote.winner, next); // already voted: keep the saved vote in step
  };

  // Keyboard: 1 / 2 / T vote
  useEffect(() => {
    if (locked || !ready) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLElement && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "1" || e.key === "2") void save(e.key as Side);
      else if (e.key.toLowerCase() === "t") void save("tie");
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [locked, ready, save]);

  const humanWinner = note.vote?.winner;
  return (
    <section className="stack" style={{ gap: 14 }}>
      <div className="panel panel-pad stack" style={{ gap: 8 }}>
        <div className="row">
          <h2 className="section-title truncate">{noteTitle(note.path)}</h2>
          <span className="faint small truncate">{note.path}</span>
          <span className="spacer" />
          <button className="btn btn-sm btn-ghost" onClick={() => setShowNote((v) => !v)} disabled={!note.content}>
            <Eye size={14} /> {showNote ? "Hide note" : "Show note"}
          </button>
        </div>
        {showNote && <div className="cmp-note"><Html html={renderMarkdown(note.content)} className="prose" /></div>}
      </div>

      {note.status === "failed" || note.status === "cancelled" ? (
        <div className="panel panel-pad muted">This note {note.status === "failed" ? "failed in both runs" : "was cancelled"}.</div>
      ) : (
        <div className="cmp-cols">
          {SIDES.map((s) => (
            <RunColumn key={s} side={s} run={note.runs[s]} keep={draft.keep[s]} onKeep={(i) => toggleKeep(s, i)} locked={locked}
              winner={humanWinner === s} />
          ))}
        </div>
      )}

      {ready && (
        <div className={`panel panel-pad stack cmp-vote${locked ? "" : " sticky"}`} style={{ gap: 10 }}>
          <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
            <span className="label" style={{ marginRight: 4 }}>Which set would you rather study?</span>
            {(["1", "tie", "2"] as const).map((w) => (
              <button key={w} className={`btn btn-sm${humanWinner === w ? " btn-primary" : ""}`} disabled={locked || saving}
                onClick={() => void save(w)}>
                {humanWinner === w && <Check size={14} />} {w === "tie" ? "Tie (T)" : `Run ${w} (${w})`}
              </button>
            ))}
            {saving && <Loader2 size={15} className="spin faint" />}
            <span className="spacer" />
            {note.vote && onNext && <button className="btn btn-sm btn-ghost" onClick={onNext}>Next note <ChevronRight size={14} /></button>}
          </div>
          <textarea className="input" rows={2} placeholder="Why? (optional — saved with your vote)" value={draft.comment} disabled={locked}
            onChange={(e) => setDraft({ ...draft, comment: e.target.value })}
            onBlur={() => { if (note.vote && draft.comment !== note.vote.comment) void save(note.vote.winner); }} />
          {locked && note.judge && (
            <div className="small">
              <Scale size={14} className="muted" style={{ verticalAlign: -2 }} /> <b>AI judge:</b>{" "}
              {note.judge.winner === "error" ? "failed" : note.judge.winner === "tie" ? "tie" : `Run ${note.judge.winner}`}
              {note.judge.winner !== "error" && humanWinner && (
                <span className={note.judge.winner === humanWinner ? "good" : "bad"}> ({note.judge.winner === humanWinner ? "agrees" : "disagrees"} with you)</span>
              )}
              <span className="muted"> — {note.judge.reason}</span>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function Summary({ comp }: { comp: Comp }) {
  const s = comp.summary!;
  const arms = comp.arms!;
  const rows: [string, (a: "A" | "B") => string][] = [
    ["Prompt", (a) => `${arms[a].prompt.replace(/^echovault-flashcard-generator/, "")} → v${arms[a].prompt_version}`.replace(/^\/\d+ → /, "")],
    ["Model", (a) => arms[a].model],
    ["Your picks", (a) => `${s.arms[a].human_wins}`],
    ["Cards you'd keep", (a) => `${pct(s.arms[a].keep_rate)} (${s.arms[a].kept}/${s.arms[a].shown})`],
    ["Cards per note", (a) => num(s.arms[a].cards_per_note)],
    ["AI judge picks", (a) => `${s.arms[a].judge_wins}`],
    ["Seconds per note", (a) => num(s.arms[a].seconds_per_note)],
    ["Tokens in / out", (a) => `${s.arms[a].input_tokens} / ${s.arms[a].output_tokens}`],
  ];
  const run = comp.mlflow_runs?.A;
  return (
    <section className="panel panel-pad stack" style={{ gap: 10 }}>
      <h2 className="section-title">Results</h2>
      <div className="cmp-table-wrap">
        <table className="cmp-table">
          <thead><tr><th /><th>Arm A</th><th>Arm B</th></tr></thead>
          <tbody>
            {rows.map(([label, f]) => <tr key={label}><th>{label}</th><td>{f("A")}</td><td>{f("B")}</td></tr>)}
          </tbody>
        </table>
      </div>
      <p className="small muted" style={{ margin: 0 }}>
        {s.voted} note{s.voted === 1 ? "" : "s"} voted, {s.human_ties} tie{s.human_ties === 1 ? "" : "s"}.{" "}
        {s.judge_agreement != null
          ? <>The AI judge agreed with you on {pct(s.judge_agreement)} of {s.judge_agreement_n} notes — {s.judge_agreement >= 0.8 ? "trustworthy enough for offline screening." : "not yet a stand-in for your judgment."}</>
          : "No judge verdicts to compare with."}
        {run && <> · <a href={`${MLFLOW}/#/experiments/${run.experiment_id}`} target="_blank" rel="noreferrer">MLflow runs</a></>}
      </p>
    </section>
  );
}

export default function Comparison() {
  const { id = "" } = useParams();
  const toast = useToast();
  const [comp, setComp] = useState<Comp | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [index, setIndex] = useState(0);
  const [revealing, setRevealing] = useState(false);

  const load = useCallback(async () => {
    try { setComp(await backend.comparison(id)); setError(null); }
    catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }, [id]);
  useEffect(() => { void load(); }, [load]);
  const active = comp && (comp.status === "queued" || comp.status === "running");
  useEffect(() => {
    if (!active) return;
    const t = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(t);
  }, [active, load]);

  // ← / → move between notes
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLElement && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
      if (e.key === "ArrowLeft") setIndex((j) => Math.max(0, j - 1));
      else if (e.key === "ArrowRight") setIndex((j) => Math.min((comp?.notes.length ?? 1) - 1, j + 1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [comp?.notes.length]);

  const voted = useMemo(() => comp?.notes.filter((n) => n.vote).length ?? 0, [comp]);
  const total = comp?.notes.length ?? 0;
  const reveal = async () => {
    if (!comp) return;
    const left = comp.notes.filter((n) => n.status === "done" && !n.vote).length;
    if (!window.confirm(left ? `${left} note${left === 1 ? "" : "s"} not voted yet. Reveal anyway? Voting closes after the reveal.`
      : "Reveal which arm was which? Voting closes and the results are logged to MLflow.")) return;
    setRevealing(true);
    try { setComp(await backend.reveal(comp.id)); }
    catch (e) { toast({ text: `Couldn't reveal: ${e instanceof Error ? e.message : String(e)}` }); }
    finally { setRevealing(false); }
  };

  if (error) return <div className="page"><ErrorBox message={error} onRetry={() => void load()} /></div>;
  if (!comp) return <div className="page"><Skeleton h={360} /></div>;
  const i = Math.min(index, total - 1);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <Link to="/experiments" className="faint small back-link"><ArrowLeft size={14} /> Experiments</Link>
          <h1>{comp.name}</h1>
          <div className="sub">
            {comp.revealed_at ? "Revealed — voting is closed." : "Run 1 and Run 2 are shuffled for every note. Mark the cards you'd keep, then pick the better set."}
            {active && " Generating…"}
            {comp.status === "interrupted" && " Interrupted (the server restarted) — finished notes can still be voted."}
          </div>
        </div>
        <div className="row">
          <span className="small muted">{voted}/{total} voted</span>
          {!comp.revealed_at && (
            <button className="btn btn-sm" onClick={() => void reveal()} disabled={revealing || active || voted === 0}>
              <Eye size={14} /> Reveal
            </button>
          )}
        </div>
      </div>

      {comp.revealed_at && comp.summary && <div style={{ marginBottom: 16 }}><Summary comp={comp} /></div>}

      <nav className="cmp-steps" aria-label="Notes">
        <button className="icon-btn" onClick={() => setIndex(Math.max(0, i - 1))} disabled={i === 0} aria-label="Previous note"><ChevronLeft size={18} /></button>
        {comp.notes.map((n, j) => (
          <button key={n.path} className={`cmp-step${j === i ? " on" : ""}${n.vote ? " done" : ""}`} onClick={() => setIndex(j)} title={n.path}>
            {n.vote ? <Check size={13} /> : n.status === "running" || n.status === "queued" ? <Loader2 size={13} className="spin" /> : null}
            <span className="truncate">{noteTitle(n.path)}</span>
          </button>
        ))}
        <button className="icon-btn" onClick={() => setIndex(Math.min(total - 1, i + 1))} disabled={i >= total - 1} aria-label="Next note"><ChevronRight size={18} /></button>
      </nav>

      <NotePane comp={comp} index={i} onSaved={setComp} onNext={i < total - 1 ? () => setIndex(i + 1) : undefined} />
    </div>
  );
}

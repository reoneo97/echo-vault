import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertCircle, Check, CheckCircle2, Circle, CloudDownload, FileText, Loader2, Lightbulb, MinusCircle,
  Search, Sparkles, Square, Wand2, XCircle,
} from "lucide-react";
import { ACTIVE, backend, type Job, type JobNote, type NoteInfo, type Schedule } from "../lib/backend";
import { useResource, useSync } from "../lib/sync";
import { ago, noteTitle } from "../lib/format";
import { Empty, ErrorBox, Skeleton, useToast } from "../components/ui";

const MAX_NOTES = 50;
const CARD_OPTIONS = [3, 5, 8, 10];
type Filter = "pending" | "all";

const NOTE_ICON: Record<JobNote["status"], React.ReactNode> = {
  queued: <Circle size={15} className="faint" />,
  waiting: <CloudDownload size={15} className="spin-slow" />,
  running: <Loader2 size={15} className="spin" />,
  done: <CheckCircle2 size={15} className="good" />,
  skipped: <MinusCircle size={15} className="faint" />,
  failed: <XCircle size={15} className="bad" />,
  cancelled: <MinusCircle size={15} className="faint" />,
};
const NOTE_LABEL: Record<JobNote["status"], string> = {
  queued: "Queued", waiting: "Waiting for sync", running: "Generating", done: "Done",
  skipped: "Nothing new", failed: "Failed", cancelled: "Cancelled",
};

function folderOf(path: string) {
  const parts = path.replace(/^knowledge\//, "").split("/");
  return parts.slice(0, -1).join(" / ");
}

/** Poll a job while it runs. */
function useJob(id: string | null, onFinish: (job: Job) => void) {
  const [job, setJob] = useState<Job | null>(null);
  const finished = useRef<string | null>(null);
  useEffect(() => {
    if (!id) return;
    let alive = true;
    let timer = 0;
    const tick = async () => {
      try {
        const j = await backend.job(id);
        if (!alive) return;
        setJob(j);
        if (ACTIVE.includes(j.status)) timer = window.setTimeout(tick, 1500);
        else if (finished.current !== j.id) {
          finished.current = j.id;
          onFinish(j);
        }
      } catch {
        if (alive) timer = window.setTimeout(tick, 4000);
      }
    };
    void tick();
    return () => { alive = false; window.clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  return job;
}

function JobPanel({ job, onCancel, onDismiss }: { job: Job; onCancel: () => void; onDismiss: () => void }) {
  const total = job.notes.length;
  const finished = (job.counts.done ?? 0) + (job.counts.skipped ?? 0) + (job.counts.failed ?? 0) + (job.counts.cancelled ?? 0);
  const active = ACTIVE.includes(job.status);
  const pct = total ? Math.round((finished / total) * 100) : active ? 4 : 100;
  const backfill = job.kind === "backfill-context";
  return (
    <section className={`panel job-panel ${job.status}`}>
      <div className="job-head">
        <div className={`job-icon ${job.status}`}>
          {active ? <Loader2 size={20} className="spin" /> : job.status === "done" ? <Check size={20} /> : <AlertCircle size={20} />}
        </div>
        <div className="job-text">
          <div className="job-title">
            {active
              ? backfill ? "Writing explanations…" : job.status === "queued" ? "Waiting to start…" : "Generating cards…"
              : job.status === "done"
                ? backfill ? `Added context to ${job.total_cards} card${job.total_cards === 1 ? "" : "s"}` : job.total_cards ? `${job.total_cards} new card${job.total_cards === 1 ? "" : "s"} ready` : "No new cards"
                : job.status === "cancelled" ? "Cancelled" : "Generation failed"}
          </div>
          <div className="muted small">
            {total ? `${finished} of ${total} note${total === 1 ? "" : "s"}` : active ? "Finding notes…" : "No notes to process"}
            {job.counts.failed ? ` · ${job.counts.failed} failed` : ""}
            {job.error && !active ? ` · ${job.error}` : ""}
          </div>
        </div>
        {active ? (
          <div className="job-actions"><button className="btn btn-sm" onClick={onCancel}><Square size={13} /> Stop</button></div>
        ) : (
          <div className="job-actions">
            {job.total_cards > 0 && !backfill && (
              <Link to="/triage" className="btn btn-primary btn-sm"><Sparkles size={14} /> Triage now</Link>
            )}
            <button className="btn btn-ghost btn-sm" onClick={onDismiss}>Dismiss</button>
          </div>
        )}
      </div>
      <div className="progress job-progress"><span style={{ width: `${pct}%` }} /></div>
      {total > 0 && (
        <ul className="job-notes">
          {job.notes.map((n) => (
            <li key={n.path} className={n.status}>
              <span className="jn-icon" title={NOTE_LABEL[n.status]}>{NOTE_ICON[n.status]}</span>
              <span className="jn-name truncate">{noteTitle(n.path)}</span>
              <span className="jn-meta">
                {n.status === "done" ? (backfill ? n.detail : `${n.cards} card${n.cards === 1 ? "" : "s"}`)
                  : n.status === "failed" || n.status === "skipped" ? <span title={n.detail}>{n.status === "failed" ? n.detail : NOTE_LABEL[n.status]}</span>
                  : NOTE_LABEL[n.status]}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function scheduleText(s?: Schedule): string | null {
  if (!s || s.every_days <= 0 || !s.next_run) return null;
  const next = new Date(s.next_run);
  const when = next.getTime() - Date.now() < 60_000 ? "starting soon"
    : next.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" });
  return `Automatic every ${s.every_days} day${s.every_days === 1 ? "" : "s"} · next ${when}`;
}

function RecentJobs({ jobs, schedule, onOpen }: { jobs: Job[]; schedule?: Schedule; onOpen: (id: string) => void }) {
  const auto = scheduleText(schedule);
  if (jobs.length === 0 && !auto) return null;
  return (
    <section className="panel">
      <div className="panel-head"><h2>Recent runs</h2><span className="hint">{auto ?? "all devices"}</span></div>
      <div className="recent-jobs">
        {jobs.slice(0, 8).map((j) => (
          <button key={j.id} className="recent-job" onClick={() => onOpen(j.id)}>
            <span className={`status-dot ${j.status}`} />
            <span className="rj-main">
              <span>{j.kind === "backfill-context" ? "Explanations" : `${j.total_cards} card${j.total_cards === 1 ? "" : "s"}`}</span>
              <span className="faint small"> · {j.source}</span>
            </span>
            <span className="faint small">{ago(j.created_at)}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

export default function Generate() {
  const toast = useToast();
  const { syncNow } = useSync();
  const notesRes = useResource(() => backend.notes(), [], { live: false });
  // Comparison jobs live on the Experiments page
  const jobsRes = useResource(() => backend.jobs().then((r) => ({ ...r, jobs: r.jobs.filter((j) => j.kind !== "compare") })), [], { live: false });
  const [filter, setFilter] = useState<Filter>("pending");
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [maxCards, setMaxCards] = useState(5);
  const [force, setForce] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  // Pick up a job already running (started from another device or before a reload)
  useEffect(() => {
    if (jobId) return;
    const running = jobsRes.data?.jobs.find((j) => ACTIVE.includes(j.status));
    if (running) setJobId(running.id);
  }, [jobsRes.data, jobId]);

  const onFinish = useCallback((j: Job) => {
    notesRes.reload();
    jobsRes.reload();
    setPicked(new Set());
    void syncNow(); // new staged cards change the triage count
    if (j.status === "done" && j.kind === "generate") {
      toast({ text: j.total_cards ? `${j.total_cards} new cards ready to triage` : "No new cards — nothing new in those notes" });
    }
  }, [notesRes, jobsRes, syncNow, toast]);
  const job = useJob(jobId, onFinish);
  const running = !!job && ACTIVE.includes(job.status);

  const notes = notesRes.data?.notes ?? [];
  const pendingCount = notes.filter((n) => n.status !== "processed").length;
  const visible = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return notes.filter((n) => (filter === "all" || n.status !== "processed")
      && words.every((w) => n.path.toLowerCase().includes(w)));
  }, [notes, filter, query]);

  const toggle = (path: string) => setPicked((s) => {
    const next = new Set(s);
    if (next.has(path)) next.delete(path);
    else if (next.size < MAX_NOTES) next.add(path);
    else toast({ text: `Up to ${MAX_NOTES} notes per run` });
    return next;
  });
  const allVisiblePicked = visible.length > 0 && visible.slice(0, MAX_NOTES).every((n) => picked.has(n.path));
  const toggleAll = () => setPicked(allVisiblePicked ? new Set() : new Set(visible.slice(0, MAX_NOTES).map((n) => n.path)));

  const start = async (paths: string[]) => {
    setStarting(true);
    try {
      const j = await backend.startJob({ paths, max_cards: maxCards, force });
      setJobId(j.id);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (e) {
      toast({ text: `Couldn't start: ${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setStarting(false);
    }
  };
  const backfill = async () => {
    try {
      const j = await backend.startJob({ kind: "backfill-context", limit: 50 });
      setJobId(j.id);
    } catch (e) {
      toast({ text: `Couldn't start: ${e instanceof Error ? e.message : String(e)}` });
    }
  };

  const pickedList = [...picked];
  const forceNote = force ? "the whole note" : "only what's new since cards were last made";

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Generate</h1>
          <div className="sub">Turn notes into cards. Runs on the server — new cards land in Triage.</div>
        </div>
      </div>

      {job && (
        <div style={{ marginBottom: 20 }}>
          <JobPanel job={job} onCancel={() => void backend.cancelJob(job.id).then(() => jobsRes.reload())}
            onDismiss={() => setJobId(null)} />
        </div>
      )}

      <div className="gen-grid">
        <section className="panel gen-notes">
          <div className="gen-toolbar">
            <div className="segmented" role="tablist">
              <button className={filter === "pending" ? "on" : ""} onClick={() => setFilter("pending")}>
                New &amp; changed{notesRes.data ? ` · ${pendingCount}` : ""}
              </button>
              <button className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>All notes</button>
            </div>
            <div className="search" style={{ flex: 1, minWidth: 180 }}>
              <Search size={16} />
              <input className="input" placeholder="Filter notes…" value={query} onChange={(e) => setQuery(e.target.value)} />
            </div>
          </div>

          {notesRes.error ? (
            <div style={{ padding: 16 }}><ErrorBox message={notesRes.error} onRetry={notesRes.reload} /></div>
          ) : notesRes.loading && !notesRes.data ? (
            <div className="stack" style={{ padding: 16 }}>{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} h={44} />)}</div>
          ) : visible.length === 0 ? (
            <Empty icon={<FileText size={24} />} title={filter === "pending" && !query ? "Every note has cards" : "No matching notes"}>
              <p style={{ margin: 0 }}>
                {filter === "pending" && !query
                  ? "Write or edit a note in knowledge/ and it shows up here once it syncs."
                  : "Try a different filter."}
              </p>
            </Empty>
          ) : (
            <>
              <div className="note-row note-head">
                <label className="check">
                  <input type="checkbox" checked={allVisiblePicked} onChange={toggleAll} aria-label="Select all" />
                  <span />
                </label>
                <span className="faint small">{visible.length} note{visible.length === 1 ? "" : "s"}{visible.length > MAX_NOTES ? ` · first ${MAX_NOTES} selectable at once` : ""}</span>
              </div>
              <ul className="note-list">
                {visible.map((n: NoteInfo) => (
                  <li key={n.path}>
                    <label className={`note-row${picked.has(n.path) ? " on" : ""}`}>
                      <span className="check">
                        <input type="checkbox" checked={picked.has(n.path)} onChange={() => toggle(n.path)} />
                        <span />
                      </span>
                      <span className="note-main">
                        <span className="note-name truncate">{noteTitle(n.path)}</span>
                        <span className="note-folder truncate">{folderOf(n.path)}</span>
                      </span>
                      <span className={`badge note-badge ${n.status}`}>
                        {n.status === "new" ? "New" : n.status === "changed" ? "Changed" : "Has cards"}
                      </span>
                      <span className="note-when faint small">{ago(n.modified * 1000)}</span>
                    </label>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>

        <aside className="gen-side">
          <section className="panel panel-pad stack" style={{ gap: 14 }}>
            <h2 className="section-title">Options</h2>
            <div className="field">
              <span className="label">Cards per note (max)</span>
              <div className="segmented" style={{ alignSelf: "flex-start" }}>
                {CARD_OPTIONS.map((n) => (
                  <button key={n} className={maxCards === n ? "on" : ""} onClick={() => setMaxCards(n)}>{n}</button>
                ))}
              </div>
            </div>
            <label className="toggle-row">
              <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
              <span className="switch" />
              <span>
                <span style={{ fontWeight: 560 }}>Use the whole note</span>
                <span className="faint small" style={{ display: "block" }}>Off: only content added since cards were last made</span>
              </span>
            </label>
            <button className="btn btn-primary btn-lg" disabled={picked.size === 0 || running || starting}
              onClick={() => void start(pickedList)}>
              <Wand2 size={18} /> {picked.size ? `Generate from ${picked.size} note${picked.size === 1 ? "" : "s"}` : "Select notes"}
            </button>
            <p className="faint small" style={{ margin: 0 }}>
              Uses {forceNote}. Cards go to Triage for you to accept or reject.
            </p>
          </section>

          <section className="panel panel-pad stack" style={{ gap: 10 }}>
            <div className="row"><Lightbulb size={16} className="muted" /><h2 className="section-title">Explanations</h2></div>
            <p className="muted small" style={{ margin: 0 }}>
              Fill in the "why" and source excerpt for any card that's missing them.
            </p>
            <button className="btn btn-sm" style={{ alignSelf: "flex-start" }} onClick={() => void backfill()} disabled={running}>
              Fill missing explanations
            </button>
          </section>

          <RecentJobs jobs={jobsRes.data?.jobs ?? []} schedule={jobsRes.data?.schedule} onOpen={(id) => setJobId(id)} />
        </aside>
      </div>

      {picked.size > 0 && (
        <div className="gen-dock">
          <span className="muted small">{picked.size} selected</span>
          <span className="spacer" />
          <button className="btn btn-ghost btn-sm" onClick={() => setPicked(new Set())}>Clear</button>
          <button className="btn btn-primary" disabled={running || starting} onClick={() => void start(pickedList)}>
            <Wand2 size={16} /> Generate
          </button>
        </div>
      )}
    </div>
  );
}

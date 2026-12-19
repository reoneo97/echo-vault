import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Columns2, FlaskConical, Search, Square, Play } from "lucide-react";
import {
  backend, type ArmSpec, type ExperimentOptions, type LiveArmMetrics, type LiveExperiment, type NoteInfo,
} from "../lib/backend";
import { useResource } from "../lib/sync";
import { ago, noteTitle } from "../lib/format";
import { Empty, ErrorBox, Skeleton, useToast } from "../components/ui";

export const MLFLOW = "https://mlflow.reoneo.dev";
const MAX_COMPARE = 10;
const SUGGESTED_NOTES = 5;
const CARD_OPTIONS = [3, 5, 8];
const MODEL_SUGGESTIONS = ["anthropic/claude-haiku-5.5", "anthropic/claude-sonnet-5.5", "qwen/qwen3-32b", "deepseek/deepseek-v4-flash"];

export const pct = (x: number | null | undefined, digits = 0) => (x == null ? "—" : `${(x * 100).toFixed(digits)}%`);
export const num = (x: number | null | undefined, digits = 1) => (x == null ? "—" : x.toFixed(digits));
export const shortModel = (m: string) => m.split("/").pop() ?? m;

/** Prompt choices: aliases first (what they point at today), then every version. */
function promptChoices(o: ExperimentOptions) {
  const aliases = o.versions.flatMap((v) => v.aliases.map((a) => ({ value: `${o.prompt_name}@${a}`, label: `@${a} (now v${v.version})`, title: v.description })));
  const versions = o.versions.map((v) => ({ value: `${o.prompt_name}/${v.version}`, label: `v${v.version}`, title: v.description }));
  return [...aliases, ...versions];
}

function defaultArms(o: ExperimentOptions): ArmSpec[] {
  const has = (a: string) => o.versions.some((v) => v.aliases.includes(a));
  const newest = o.versions[0]?.version;
  const a = has(o.live_alias) ? `${o.prompt_name}@${o.live_alias}` : `${o.prompt_name}/${o.versions[o.versions.length - 1]?.version ?? 1}`;
  const b = has("candidate") ? `${o.prompt_name}@candidate` : `${o.prompt_name}/${newest ?? 1}`;
  return [{ prompt: a, model: o.live_model }, { prompt: b, model: o.live_model }];
}

function ArmPicker({ label, arm, options, onChange }: { label: string; arm: ArmSpec; options: ExperimentOptions; onChange: (a: ArmSpec) => void }) {
  const choices = promptChoices(options);
  return (
    <div className="arm-picker">
      <span className="label">{label}</span>
      <select className="input" value={arm.prompt} onChange={(e) => onChange({ ...arm, prompt: e.target.value })} aria-label={`${label} prompt`}>
        {!choices.some((c) => c.value === arm.prompt) && <option value={arm.prompt}>{arm.prompt}</option>}
        {choices.map((c) => <option key={c.value} value={c.value} title={c.title}>{c.label}</option>)}
      </select>
      <input className="input" list="model-suggestions" value={arm.model} onChange={(e) => onChange({ ...arm, model: e.target.value.trim() })}
        aria-label={`${label} model`} placeholder="OpenRouter model id" />
    </div>
  );
}

function ArmsForm({ arms, setArms, options }: { arms: ArmSpec[]; setArms: (a: ArmSpec[]) => void; options: ExperimentOptions }) {
  const same = arms[0].prompt === arms[1].prompt && arms[0].model === arms[1].model;
  return (
    <>
      <div className="arms-grid">
        {arms.map((a, i) => (
          <ArmPicker key={i} label={i === 0 ? "Arm A" : "Arm B"} arm={a} options={options}
            onChange={(next) => setArms(arms.map((x, j) => (j === i ? next : x)))} />
        ))}
      </div>
      {same && <p className="small" style={{ color: "var(--warn)", margin: 0 }}>Both arms are identical — change the prompt or the model.</p>}
    </>
  );
}

// ── Live A/B ──────────────────────────────────────────────────────────────────

function ArmMetrics({ label, m, arm, target }: { label: string; m: LiveArmMetrics; arm: LiveExperiment["arms"]["A"]; target: number }) {
  const reasons = Object.entries(m.reasons).filter(([r]) => r !== "great").slice(0, 3);
  return (
    <div className="arm-card">
      <div className="arm-head">
        <span className="arm-tag">{label}</span>
        <span className="truncate small" title={arm.pinned}>v{arm.prompt_version} · {shortModel(arm.model)}</span>
      </div>
      <div className="arm-big">{pct(m.accept_rate)}<span className="faint small"> accepted</span></div>
      <div className="meter" aria-label={`${m.decided} of ${target} decided`}><span style={{ width: `${Math.min(100, (m.decided / target) * 100)}%` }} /></div>
      <div className="faint small">{m.decided} / {target} decided · {m.pending} waiting in Triage</div>
      <dl className="arm-stats">
        <dt>Accepted per note</dt><dd>{num(m.accepted_per_note)}</dd>
        <dt>Edited after accept</dt><dd>{pct(m.edit_rate)}</dd>
        <dt>Notes with no cards</dt><dd>{m.empty_notes} / {m.notes}</dd>
        <dt>Again rate in reviews</dt><dd>{pct(m.again_rate)}{m.reviews ? <span className="faint"> · {m.reviews}</span> : null}</dd>
      </dl>
      {reasons.length > 0 && (
        <div className="faint small">Top reject reasons: {reasons.map(([r, n]) => `${r} ${n}`).join(", ")}</div>
      )}
    </div>
  );
}

function LivePanel({ options }: { options: ExperimentOptions | null }) {
  const toast = useToast();
  const res = useResource(() => backend.live(), [], { live: false });
  const [arms, setArms] = useState<ArmSpec[] | null>(null);
  const [name, setName] = useState("");
  const [target, setTarget] = useState(150);
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (options && !arms) setArms(defaultArms(options)); }, [options, arms]);

  const cur = res.data?.current;
  const start = async () => {
    if (!arms) return;
    setBusy(true);
    try {
      await backend.startLive({ name, arms, target_per_arm: target });
      toast({ text: "Live test started — new generation runs split notes between the arms" });
      res.reload();
    } catch (e) {
      toast({ text: `Couldn't start: ${e instanceof Error ? e.message : String(e)}` });
    } finally { setBusy(false); }
  };
  const stop = async () => {
    if (!window.confirm("Stop the live test? New cards go back to the live prompt, and the results are logged to MLflow.")) return;
    setBusy(true);
    try {
      await backend.stopLive();
      toast({ text: "Stopped and logged to MLflow" });
      res.reload();
    } catch (e) {
      toast({ text: `Couldn't stop: ${e instanceof Error ? e.message : String(e)}` });
    } finally { setBusy(false); }
  };

  return (
    <section className="panel panel-pad stack" style={{ gap: 14 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div className="row"><FlaskConical size={17} className="muted" /><h2 className="section-title">Live test in Triage</h2></div>
        {cur && <span className="badge badge-new">Running since {ago(cur.started_at)}</span>}
      </div>
      <p className="muted small" style={{ margin: 0 }}>
        While a test runs, each note in every generation run (including the automatic one) goes to arm A or B at random.
        Triage doesn't show which arm made a card, so your accept / reject decisions are the score.
      </p>
      {res.error ? <ErrorBox message={res.error} onRetry={res.reload} />
        : !res.data ? <Skeleton h={120} />
        : cur && cur.metrics ? (
          <>
            <div className="faint small">{cur.name}</div>
            <div className="arms-grid">
              {(["A", "B"] as const).map((a) => (
                <ArmMetrics key={a} label={a} m={cur.metrics!.arms[a]} arm={cur.arms[a]} target={cur.target_per_arm} />
              ))}
            </div>
            <p className="small" style={{ margin: 0 }}>
              {cur.metrics.ready
                ? <>Both arms reached {cur.target_per_arm} decisions. Accept-rate difference p = {num(cur.metrics.accept_p_value, 3)} — you can stop the test.</>
                : <span className="muted">Wait until both arms reach {cur.target_per_arm} decisions before judging — early leads are mostly noise.</span>}
            </p>
            <button className="btn btn-sm" style={{ alignSelf: "flex-start" }} onClick={() => void stop()} disabled={busy}>
              <Square size={14} /> Stop and log to MLflow
            </button>
          </>
        ) : options && arms ? (
          <>
            <ArmsForm arms={arms} setArms={setArms} options={options} />
            <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>
              <input className="input" style={{ flex: 1, minWidth: 180 }} placeholder="Name (optional)" value={name} onChange={(e) => setName(e.target.value)} />
              <label className="row small muted" style={{ gap: 6 }}>
                Decisions per arm
                <input className="input" type="number" min={10} max={5000} style={{ width: 90 }} value={target}
                  onChange={(e) => setTarget(Math.max(10, Number(e.target.value) || 150))} />
              </label>
            </div>
            <button className="btn btn-primary" style={{ alignSelf: "flex-start" }} disabled={busy || (arms[0].prompt === arms[1].prompt && arms[0].model === arms[1].model)}
              onClick={() => void start()}>
              <Play size={15} /> Start live test
            </button>
          </>
        ) : <Skeleton h={120} />}
      {res.data && res.data.past.length > 0 && (
        <details className="past">
          <summary className="small muted">Past live tests ({res.data.past.length})</summary>
          <ul className="past-list">
            {res.data.past.map((p) => (
              <li key={p.id} className="small">
                <span>{p.name}</span>
                <span className="faint"> · {p.started_at.slice(0, 10)} → {p.stopped_at?.slice(0, 10)} · A v{p.arms.A.prompt_version} {shortModel(p.arms.A.model)} vs B v{p.arms.B.prompt_version} {shortModel(p.arms.B.model)}</span>
                {p.mlflow_runs?.A && (
                  <a className="faint" href={`${MLFLOW}/#/experiments/${p.mlflow_runs.A.experiment_id}`} target="_blank" rel="noreferrer"> · MLflow</a>
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

// ── Blind comparisons ─────────────────────────────────────────────────────────

function NewComparison({ options }: { options: ExperimentOptions | null }) {
  const toast = useToast();
  const navigate = useNavigate();
  const notesRes = useResource(() => backend.notes(), [], { live: false });
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [arms, setArms] = useState<ArmSpec[] | null>(null);
  const [maxCards, setMaxCards] = useState(5);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (options && !arms) setArms(defaultArms(options)); }, [options, arms]);

  const visible = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean);
    return (notesRes.data?.notes ?? []).filter((n) => words.every((w) => n.path.toLowerCase().includes(w))).slice(0, 60);
  }, [notesRes.data, query]);
  const toggle = (p: string) => setPicked((s) => s.includes(p) ? s.filter((x) => x !== p)
    : s.length >= MAX_COMPARE ? (toast({ text: `Up to ${MAX_COMPARE} notes` }), s) : [...s, p]);

  const start = async () => {
    if (!arms) return;
    setBusy(true);
    try {
      const c = await backend.startComparison({ name, paths: picked, arms, max_cards: maxCards });
      navigate(`/experiments/compare/${c.id}`);
    } catch (e) {
      toast({ text: `Couldn't start: ${e instanceof Error ? e.message : String(e)}` });
      setBusy(false);
    }
  };

  return (
    <section className="panel panel-pad stack" style={{ gap: 14 }}>
      <div className="row"><Columns2 size={17} className="muted" /><h2 className="section-title">New blind comparison</h2></div>
      <p className="muted small" style={{ margin: 0 }}>
        Both arms make cards from the same notes (whole note; nothing goes to Triage). You see them side by side as
        Run 1 and Run 2, shuffled per note, and pick the better set. Prompts, models and the AI judge's verdict stay hidden until you reveal.
      </p>
      {options && arms ? <ArmsForm arms={arms} setArms={setArms} options={options} /> : <Skeleton h={70} />}
      <div className="field">
        <span className="label">Notes · {picked.length} picked{picked.length === 0 ? ` (about ${SUGGESTED_NOTES} is a good batch)` : ""}</span>
        {picked.length > 0 && (
          <div className="chips">
            {picked.map((p) => <button key={p} className="chip on" onClick={() => toggle(p)} title="Remove">{noteTitle(p)} ×</button>)}
          </div>
        )}
        <div className="search">
          <Search size={16} />
          <input className="input" placeholder="Find notes…" value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        {notesRes.error ? <ErrorBox message={notesRes.error} onRetry={notesRes.reload} /> : (
          <ul className="pick-list">
            {visible.map((n: NoteInfo) => (
              <li key={n.path}>
                <label className={`pick-row${picked.includes(n.path) ? " on" : ""}`}>
                  <input type="checkbox" checked={picked.includes(n.path)} onChange={() => toggle(n.path)} />
                  <span className="truncate">{noteTitle(n.path)}</span>
                  <span className="faint small truncate">{n.path.replace(/^knowledge\//, "").split("/").slice(0, -1).join(" / ")}</span>
                </label>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>
        <input className="input" style={{ flex: 1, minWidth: 180 }} placeholder="Name (optional)" value={name} onChange={(e) => setName(e.target.value)} />
        <div className="segmented" aria-label="Cards per note">
          {CARD_OPTIONS.map((n) => <button key={n} className={maxCards === n ? "on" : ""} onClick={() => setMaxCards(n)}>{n} cards</button>)}
        </div>
      </div>
      <button className="btn btn-primary" style={{ alignSelf: "flex-start" }}
        disabled={busy || !arms || picked.length === 0 || (arms[0].prompt === arms[1].prompt && arms[0].model === arms[1].model)}
        onClick={() => void start()}>
        <Columns2 size={15} /> Compare on {picked.length || "…"} note{picked.length === 1 ? "" : "s"}
      </button>
    </section>
  );
}

const STATUS_LABEL = { queued: "Queued", running: "Generating", done: "Ready", cancelled: "Cancelled", interrupted: "Interrupted" } as const;

function ComparisonList() {
  const res = useResource(() => backend.comparisons(), [], { live: false });
  const list = res.data?.comparisons ?? [];
  return (
    <section className="panel panel-pad stack" style={{ gap: 10 }}>
      <h2 className="section-title">Comparisons</h2>
      {res.error ? <ErrorBox message={res.error} onRetry={res.reload} />
        : !res.data ? <Skeleton h={60} />
        : list.length === 0 ? <Empty icon={<Columns2 size={22} />} title="No comparisons yet"><p style={{ margin: 0 }}>Start one with a handful of notes.</p></Empty>
        : (
          <ul className="cmp-list">
            {list.map((c) => (
              <li key={c.id}>
                <Link to={`/experiments/compare/${c.id}`} className="cmp-row">
                  <span className="truncate" style={{ fontWeight: 560 }}>{c.name}</span>
                  <span className="faint small">{ago(c.created_at)}</span>
                  <span className="spacer" />
                  <span className="small muted">{c.voted}/{c.notes} voted</span>
                  <span className={`badge ${c.revealed_at ? "badge-mcq" : c.status === "done" ? "badge-new" : "badge-qa"}`}>
                    {c.revealed_at ? "Revealed" : STATUS_LABEL[c.status]}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
    </section>
  );
}

export default function Experiments() {
  const opts = useResource(() => backend.experimentOptions(), [], { live: false });
  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Experiments</h1>
          <div className="sub">Test prompts and models against each other. Blind until you reveal.</div>
        </div>
      </div>
      {opts.error && <div style={{ marginBottom: 16 }}><ErrorBox message={opts.error} onRetry={opts.reload} /></div>}
      <datalist id="model-suggestions">
        {[...new Set([opts.data?.live_model, ...MODEL_SUGGESTIONS].filter(Boolean))].map((m) => <option key={m} value={m} />)}
      </datalist>
      <div className="exp-grid">
        <div className="stack" style={{ gap: 20 }}>
          <NewComparison options={opts.data} />
        </div>
        <div className="stack" style={{ gap: 20 }}>
          <ComparisonList />
          <LivePanel options={opts.data} />
        </div>
      </div>
    </div>
  );
}

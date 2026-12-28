import { Link } from "react-router-dom";
import { Activity as ActivityIcon, AlertTriangle, BrainCircuit, CalendarRange, GraduationCap, Target } from "lucide-react";
import { api } from "../lib/api";
import { reviewDay } from "../lib/events";
import { useResource } from "../lib/sync";
import { noteTitle, shortDate } from "../lib/format";
import { Empty, ErrorBox, Skeleton } from "../components/ui";
import { MathText } from "../components/Html";
import type { Activity, Insights } from "../lib/types";

const pct = (x: number | null | undefined) => (x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`);

/** Retention colour: green at/above target, amber within 10 points, red below that. */
function tone(x: number | null, target: number): string {
  if (x === null) return "";
  return x >= target ? "good" : x >= target - 0.1 ? "warn" : "bad";
}

/** Vertical bars for a daily series; labels every `every` bars so 30 columns fit a phone. */
function DayBars({ days, value, sub, today = false, every = 7 }: {
  days: string[];
  value: number[];
  sub?: number[]; // a highlighted part of each bar (e.g. passed reviews)
  today?: boolean;
  every?: number;
}) {
  const max = Math.max(1, ...value);
  return (
    <div className="daybars">
      {days.map((d, i) => (
        <div className="db" key={d} title={`${shortDate(d)}: ${value[i]}${sub ? ` (${sub[i]} recalled)` : ""}`}>
          <span className={`db-fill${value[i] === 0 ? " zero" : ""}${today && i === 0 ? " now" : ""}`} style={{ height: `${(value[i] / max) * 100}%` }}>
            {sub && value[i] > 0 && <span className="db-sub" style={{ height: `${(sub[i] / value[i]) * 100}%` }} />}
          </span>
          <span className="db-d">{i % every === 0 ? (today && i === 0 ? "Now" : shortDate(d)) : ""}</span>
        </div>
      ))}
    </div>
  );
}

function HBars({ rows }: { rows: { label: string; value: number; cls?: string }[] }) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <div className="hbars">
      {rows.map((r) => (
        <div className="hb" key={r.label}>
          <span className="hb-l">{r.label}</span>
          <span className="meter"><span className={r.cls} style={{ width: `${(r.value / max) * 100}%` }} /></span>
          <span className="hb-n">{r.value}</span>
        </div>
      ))}
    </div>
  );
}

function Maturity({ m }: { m: Insights["maturity"] }) {
  const total = m.new + m.learning + m.mature || 1;
  const parts = [
    { key: "mature", label: "Mature", n: m.mature, hint: "interval 21+ days" },
    { key: "learning", label: "Learning", n: m.learning, hint: "under 21 days" },
    { key: "new", label: "New", n: m.new, hint: "never reviewed" },
  ];
  return (
    <div className="stack" style={{ gap: 14 }}>
      <div className="stackbar">
        {parts.map((p) => p.n > 0 && <span key={p.key} className={`sb-${p.key}`} style={{ width: `${(p.n / total) * 100}%` }} />)}
      </div>
      <div className="legend-rows">
        {parts.map((p) => (
          <div key={p.key} className="lr">
            <span className={`dot sb-${p.key}`} />
            <span>{p.label} <span className="faint small">· {p.hint}</span></span>
            <b>{p.n}</b>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function Stats() {
  const today = reviewDay();
  const ins = useResource(() => api.insights(today), [today]);
  const act = useResource<Activity>(() => api.activity(today, 30, 30), [today]);
  const data = ins.data;
  const s = data?.summary;

  if (ins.error) return <div className="page"><ErrorBox message={ins.error} onRetry={ins.reload} /></div>;

  const target = s?.target_retention ?? 0.9;
  const history = act.data?.history ?? [];
  const forecast = act.data?.forecast ?? [];

  return (
    <div className="page stats-page">
      <div className="page-head">
        <div>
          <h1>Stats</h1>
          <div className="sub">How well you're remembering, scheduled with FSRS (target {pct(target)} recall)</div>
        </div>
      </div>

      {s && s.reviewed === 0 && (
        <div className="notice">
          <BrainCircuit size={18} />
          <span>Retention and difficulty fill in as you review. Each card's memory is estimated from its first review onward.</span>
          <Link to="/review" className="btn btn-sm btn-primary">Start reviewing</Link>
        </div>
      )}

      <div className="tiles">
        <div className="panel tile">
          <div className="label"><BrainCircuit size={15} /> Recall today</div>
          <div className={`value ${tone(s?.predicted_retention ?? null, target)}`}>{s ? pct(s.predicted_retention) : "–"}</div>
          <div className="meta">{s ? (s.reviewed ? `predicted, over ${s.reviewed} reviewed card${s.reviewed === 1 ? "" : "s"}` : "no reviews yet") : " "}</div>
        </div>
        <div className="panel tile">
          <div className="label"><Target size={15} /> Actual retention</div>
          <div className={`value ${tone(s?.actual_retention ?? null, target)}`}>{s ? pct(s.actual_retention) : "–"}</div>
          <div className="meta">{s ? (s.retention_reviews ? `last 30 days · ${s.retention_reviews} repeat review${s.retention_reviews === 1 ? "" : "s"}` : "needs repeat reviews") : " "}</div>
        </div>
        <div className="panel tile">
          <div className="label"><CalendarRange size={15} /> Due this week</div>
          <div className="value">{s?.due_week ?? "–"}</div>
          <div className="meta">{s ? `${s.due_today} today` : " "}</div>
        </div>
        <div className="panel tile">
          <div className="label"><GraduationCap size={15} /> Mature cards</div>
          <div className="value">{data ? data.maturity.mature : "–"}</div>
          <div className="meta">{s ? `of ${s.cards} · ${s.reviews_30d} reviews in 30 days` : " "}</div>
        </div>
      </div>

      <div className="stats-grid">
        <section className="panel">
          <div className="panel-head"><h2>Reviews</h2><span className="hint"><span className="dot db-key" /> recalled · last 30 days</span></div>
          <div className="panel-pad">
            {act.data ? (
              <DayBars days={history.map((h) => h.day)} value={history.map((h) => h.reviewed)} sub={history.map((h) => h.correct)} />
            ) : <Skeleton h={140} />}
          </div>
        </section>
        <section className="panel">
          <div className="panel-head"><h2>Workload</h2><span className="hint">cards due · next 30 days</span></div>
          <div className="panel-pad">
            {act.data ? <DayBars days={forecast.map((f) => f.day)} value={forecast.map((f) => f.due)} today /> : <Skeleton h={140} />}
          </div>
        </section>
      </div>

      <div className="stats-grid three">
        <section className="panel">
          <div className="panel-head"><h2>Card maturity</h2></div>
          <div className="panel-pad">{data ? <Maturity m={data.maturity} /> : <Skeleton h={120} />}</div>
        </section>
        <section className="panel">
          <div className="panel-head"><h2>Recall chance</h2><span className="hint">reviewed cards, today</span></div>
          <div className="panel-pad">
            {data ? (
              s!.reviewed ? <HBars rows={data.recall.map((b, i) => ({ label: b.label, value: b.cards, cls: i < 2 ? "bad" : i === 2 ? "warn" : "good" }))} />
                : <div className="muted small">No reviewed cards yet.</div>
            ) : <Skeleton h={120} />}
          </div>
        </section>
        <section className="panel">
          <div className="panel-head"><h2>Difficulty</h2><span className="hint">1 easy · 10 hard</span></div>
          <div className="panel-pad">
            {data ? (
              s!.reviewed ? (
                <div className="diffbars">
                  {data.difficulty.map((n, i) => {
                    const max = Math.max(1, ...data.difficulty);
                    return (
                      <div className="dfb" key={i} title={`Difficulty ${i + 1}–${i + 2}: ${n} card${n === 1 ? "" : "s"}`}>
                        <span className="db-n">{n || ""}</span>
                        <span className={`dfb-fill${n === 0 ? " zero" : ""}`} style={{ height: `${(n / max) * 100}%`, opacity: 0.35 + (i / 8) * 0.65 }} />
                        <span className="db-d">{i + 1}</span>
                      </div>
                    );
                  })}
                </div>
              ) : <div className="muted small">No reviewed cards yet.</div>
            ) : <Skeleton h={120} />}
          </div>
        </section>
      </div>

      <section className="panel">
        <div className="panel-head"><h2>Topics</h2><span className="hint">weakest first</span></div>
        {!data ? <div className="panel-pad"><Skeleton h={160} /></div> : data.topics.length === 0 ? (
          <div className="panel-pad muted small">No cards yet — accept some in Triage.</div>
        ) : (
          <div className="topic-table">
            <div className="tt-row tt-head">
              <span>Topic</span><span>Recall today</span><span className="num">30-day</span><span className="num">Difficulty</span><span className="num">Due</span>
            </div>
            {data.topics.map((t) => (
              <Link key={t.topic} to={`/cards?topic=${encodeURIComponent(t.topic)}`} className="tt-row">
                <span className="tt-topic">
                  <span className="truncate">{t.topic}</span>
                  <span className="faint small">{t.reviewed}/{t.cards} reviewed{t.lapses ? ` · ${t.lapses} forgotten` : ""}</span>
                </span>
                <span className="tt-meter">
                  <span className="meter"><span className={tone(t.retention, target)} style={{ width: `${(t.retention ?? 0) * 100}%` }} /></span>
                  <span className="small">{pct(t.retention)}</span>
                </span>
                <span className="num small">{pct(t.pass_rate)}</span>
                <span className="num small">{t.avg_difficulty === null ? "–" : t.avg_difficulty.toFixed(1)}</span>
                <span className="num small">{t.due || "–"}</span>
              </Link>
            ))}
          </div>
        )}
      </section>

      <section className="panel">
        <div className="panel-head"><h2>Struggling cards</h2><span className="hint">forgotten 3+ times</span></div>
        {!data ? <div className="panel-pad"><Skeleton h={80} /></div> : data.leeches.length === 0 ? (
          <Empty icon={<ActivityIcon size={22} />} title="Nothing keeps slipping">
            Cards you forget three or more times show up here, so you can rewrite or split them.
          </Empty>
        ) : (
          <div className="leech-list">
            {data.leeches.map((l) => (
              <Link key={l.id} to={`/cards?card=${encodeURIComponent(l.id)}`} className="leech">
                <AlertTriangle size={16} className="leech-icon" />
                <span className="leech-main">
                  <MathText className="leech-q" text={l.question} />
                  <span className="faint small truncate">{noteTitle(l.source_note)}</span>
                </span>
                <span className="leech-meta small">
                  <span><b>{l.lapses}×</b> forgotten</span>
                  <span className="faint">last {shortDate(l.last_forgotten)}{l.difficulty !== null && ` · difficulty ${l.difficulty.toFixed(1)}`}</span>
                </span>
              </Link>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

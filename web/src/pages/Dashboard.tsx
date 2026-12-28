import { useMemo } from "react";
import { Link } from "react-router-dom";
import { CalendarClock, Flame, Layers, Play, Sparkles, Target, Star } from "lucide-react";
import { api } from "../lib/api";
import { reviewDay } from "../lib/events";
import { useResource, useSync } from "../lib/sync";
import { noteTopic } from "../lib/format";
import { Forecast, Heatmap, HeatLegend } from "../components/Charts";
import { ErrorBox, Skeleton } from "../components/ui";

function greeting() {
  const h = new Date().getHours();
  return h < 5 ? "Working late" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

export default function Dashboard() {
  const today = reviewDay();
  const { stats } = useSync();
  const activity = useResource(() => api.activity(today, 182), [today]);
  const cards = useResource(() => api.cards(today), [today]);

  const retention = useMemo(() => {
    const last30 = activity.data?.history.slice(-30) ?? [];
    const reviewed = last30.reduce((a, d) => a + d.reviewed, 0);
    const correct = last30.reduce((a, d) => a + d.correct, 0);
    return reviewed ? { pct: Math.round((correct / reviewed) * 100), reviewed } : null;
  }, [activity.data]);

  const topics = useMemo(() => {
    const m = new Map<string, { total: number; due: number }>();
    for (const c of cards.data?.cards ?? []) {
      const t = noteTopic(c.source_note);
      const e = m.get(t) ?? { total: 0, due: 0 };
      e.total++;
      if (c.is_due) e.due++;
      m.set(t, e);
    }
    return [...m.entries()].sort((a, b) => b[1].total - a[1].total).slice(0, 8);
  }, [cards.data]);
  const topicMax = Math.max(1, ...topics.map(([, v]) => v.total));

  const due = stats?.due_count ?? 0;
  const t = stats?.today;
  const accuracy = t && t.cards_reviewed ? Math.round((t.correct / t.cards_reviewed) * 100) : null;
  const newThisWeek = (cards.data?.cards ?? []).filter((c) => c.created_at && Date.now() - Date.parse(c.created_at) < 7 * 86400e3).length;

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>{greeting()}</h1>
          <div className="sub">{new Date().toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</div>
        </div>
      </div>

      <div className="stack" style={{ gap: 16 }}>
        <div className="hero">
          <div>
            {stats ? (
              <>
                <h2>{due === 0 ? "All caught up" : `${due} card${due === 1 ? "" : "s"} due`}</h2>
                <p>{due === 0 ? "Nothing to review right now. New cards arrive as you write notes." : `About ${Math.max(1, Math.round((due * 12) / 60))} min at your usual pace`}</p>
              </>
            ) : (
              <h2>Loading…</h2>
            )}
          </div>
          <div className="hero-actions">
            {(stats?.staged_count ?? 0) > 0 && (
              <Link to="/triage" className="btn btn-lg btn-outline"><Sparkles size={18} /> Triage {stats!.staged_count} new</Link>
            )}
            <Link to={due > 0 ? "/review" : "/review?all=1"} className="btn btn-lg"><Play size={18} /> {due > 0 ? "Start review" : "Review all"}</Link>
            <Link to="/review?important=1&all=1" className="btn btn-lg btn-outline" title="Go through every starred card"><Star size={18} /> Starred</Link>
          </div>
        </div>

        <div className="tiles">
          <div className="panel tile">
            <div className="label"><Flame size={15} /> Streak</div>
            <div className="value">{stats ? `${stats.streak} day${stats.streak === 1 ? "" : "s"}` : "–"}</div>
            <div className="meta">{stats && t?.cards_reviewed ? "Reviewed today" : "Review today to keep it"}</div>
          </div>
          <div className="panel tile">
            <div className="label"><CalendarClock size={15} /> Today</div>
            <div className="value">{t?.cards_reviewed ?? "–"}</div>
            <div className="meta">{accuracy !== null ? `${accuracy}% correct` : "No reviews yet"}</div>
          </div>
          <Link to="/stats" className="panel tile tile-link">
            <div className="label"><Target size={15} /> 30-day accuracy</div>
            <div className="value">{retention ? `${retention.pct}%` : "–"}</div>
            <div className="meta">{retention ? `${retention.reviewed} reviews · stats →` : "See stats →"}</div>
          </Link>
          <div className="panel tile">
            <div className="label"><Layers size={15} /> Cards</div>
            <div className="value">{stats?.total_cards ?? "–"}</div>
            <div className="meta">{newThisWeek ? `+${newThisWeek} this week` : `${stats?.staged_count ?? 0} awaiting triage`}</div>
          </div>
        </div>

        {(activity.error || cards.error) && <ErrorBox message={activity.error ?? cards.error ?? ""} onRetry={() => { activity.reload(); cards.reload(); }} />}

        <div className="dash-grid">
          <div className="panel">
            <div className="panel-head"><h2>Activity</h2><HeatLegend /></div>
            <div className="panel-pad" style={{ paddingTop: 12 }}>
              {activity.data ? <Heatmap history={activity.data.history} /> : <Skeleton h={120} />}
            </div>
          </div>
          <div className="panel">
            <div className="panel-head"><h2>Upcoming</h2><span className="hint">next 14 days</span></div>
            <div className="panel-pad" style={{ paddingTop: 4 }}>
              {activity.data ? <Forecast forecast={activity.data.forecast} /> : <Skeleton h={150} />}
            </div>
          </div>
        </div>

        <div className="panel">
          <div className="panel-head"><h2>Topics</h2><span className="row" style={{ gap: 14 }}><Link to="/stats" className="small">Stats →</Link><Link to="/cards" className="small">Browse cards →</Link></span></div>
          <div className="panel-pad" style={{ paddingTop: 10 }}>
            {!cards.data && <Skeleton h={140} />}
            {topics.map(([topic, v]) => (
              <Link key={topic} to={`/cards?topic=${encodeURIComponent(topic)}`} className="topic-row" style={{ color: "inherit" }}>
                <span className="truncate">{topic}{v.due > 0 && <span className="badge badge-due" style={{ marginLeft: 8 }}>{v.due} due</span>}</span>
                <span className="meter"><span style={{ width: `${(v.total / topicMax) * 100}%` }} /></span>
                <span className="faint small" style={{ textAlign: "right" }}>{v.total}</span>
              </Link>
            ))}
            {cards.data && topics.length === 0 && <div className="muted small">No cards yet — accept some in Triage.</div>}
          </div>
        </div>
      </div>
    </div>
  );
}

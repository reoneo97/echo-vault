import { useMemo } from "react";
import { shortDate } from "../lib/format";
import type { Activity } from "../lib/types";

const CELL = 12;
const GAP = 3;

/** GitHub-style calendar of reviews per day (weeks as columns, Monday first). */
export function Heatmap({ history }: { history: Activity["history"] }) {
  const { weeks, max, months } = useMemo(() => {
    const first = new Date(history[0].day + "T12:00:00");
    const lead = (first.getDay() + 6) % 7; // Monday = 0
    const cells: ({ day: string; reviewed: number; correct: number } | null)[] = [...Array(lead).fill(null), ...history];
    const weeks: (typeof cells)[] = [];
    for (let i = 0; i < cells.length; i += 7) weeks.push(cells.slice(i, i + 7));
    const max = Math.max(1, ...history.map((h) => h.reviewed));
    const months: { x: number; label: string }[] = [];
    let last = -1;
    weeks.forEach((w, i) => {
      const firstDay = w.find(Boolean);
      if (!firstDay) return;
      const m = new Date(firstDay.day + "T12:00:00").getMonth();
      if (m !== last) {
        months.push({ x: i, label: new Date(firstDay.day + "T12:00:00").toLocaleDateString(undefined, { month: "short" }) });
        last = m;
      }
    });
    return { weeks, max, months };
  }, [history]);

  const level = (n: number) => (n === 0 ? 0 : Math.min(4, Math.ceil((n / max) * 4)));
  const width = weeks.length * (CELL + GAP) + 26 + 14; // room for the last month label
  const height = 7 * (CELL + GAP) + 18;
  return (
    <svg className="heatmap" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Reviews per day">
      {months.map((m) => (
        <text key={m.x} x={26 + m.x * (CELL + GAP)} y={10} fontSize={9.5} fill="var(--faint)">{m.label}</text>
      ))}
      {["Mon", "Wed", "Fri"].map((d, i) => (
        <text key={d} x={0} y={18 + (i * 2) * (CELL + GAP) + CELL - 2} fontSize={9} fill="var(--faint)">{d}</text>
      ))}
      {weeks.map((w, x) =>
        w.map((c, y) =>
          c ? (
            <rect key={c.day} x={26 + x * (CELL + GAP)} y={16 + y * (CELL + GAP)} width={CELL} height={CELL}
              fill={`var(--heat-${level(c.reviewed)})`}>
              <title>{`${shortDate(c.day)}: ${c.reviewed} review${c.reviewed === 1 ? "" : "s"}${c.reviewed ? `, ${Math.round((c.correct / c.reviewed) * 100)}% correct` : ""}`}</title>
            </rect>
          ) : null,
        ),
      )}
    </svg>
  );
}

export function HeatLegend() {
  return (
    <span className="legend">
      Less {[0, 1, 2, 3, 4].map((l) => <i key={l} style={{ background: `var(--heat-${l})` }} />)} More
    </span>
  );
}

/** Cards falling due per upcoming day; day 0 includes everything overdue. */
export function Forecast({ forecast }: { forecast: Activity["forecast"] }) {
  const max = Math.max(1, ...forecast.map((f) => f.due));
  return (
    <div className="bars">
      {forecast.map((f, i) => (
        <div className="bar" key={f.day} title={`${shortDate(f.day)}: ${f.due} due`}>
          <span className="n">{f.due || ""}</span>
          <span className={`fill${i === 0 ? " today" : ""}${f.due === 0 ? " zero" : ""}`} style={{ height: `${(f.due / max) * 100}%` }} />
          <span className="d">{i === 0 ? "Now" : new Date(f.day + "T12:00:00").toLocaleDateString(undefined, { weekday: "narrow" })}</span>
        </div>
      ))}
    </div>
  );
}

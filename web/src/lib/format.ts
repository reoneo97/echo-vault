export function ago(ts: number | string | null | undefined): string {
  if (ts === null || ts === undefined) return "never";
  const t = typeof ts === "number" ? ts : Date.parse(ts);
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 36) return `${h}h ago`;
  const d = Math.round(h / 24);
  return d < 60 ? `${d}d ago` : `${Math.round(d / 30)}mo ago`;
}

export function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(b + "T00:00:00Z") - Date.parse(a + "T00:00:00Z")) / 86400e3);
}

/** "today", "tomorrow", "in 5d", "3d overdue" relative to the review day. */
export function dueLabel(due: string, today: string): string {
  const d = daysBetween(today, due);
  if (d < 0) return `${-d}d overdue`;
  if (d === 0) return "today";
  if (d === 1) return "tomorrow";
  if (d < 60) return `in ${d}d`;
  return `in ${Math.round(d / 30)}mo`;
}

export function shortDate(day: string): string {
  return new Date(day + "T12:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function noteTitle(path: string): string {
  if (!path || path === "manual") return "Manual card";
  return (path.split("/").pop() ?? path).replace(/\.md$/, "").replace(/[-_]/g, " ");
}

export function noteTopic(path: string): string {
  if (!path || path === "manual") return "manual";
  const parts = path.split("/");
  // knowledge/ml/llm/X.md -> ml/llm
  return parts.length > 2 ? parts.slice(1, -1).slice(0, 2).join("/") : parts[0];
}

export const TYPE_LABEL = { qa: "Q&A", mcq: "Multiple choice", tf: "True / False" } as const;

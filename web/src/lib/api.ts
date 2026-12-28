import type { Activity, DeckCard, Insights, QueueCard, StagedCard, Stats } from "./types";
import type { LogEvent } from "./events";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: { Accept: "application/json" } });
  if (!res.ok) throw new ApiError(res.status, `${path} → ${res.status}`);
  return (await res.json()) as T;
}

export const api = {
  stats: (today: string) => get<Stats>(`/api/stats?today=${today}`),
  queue: (today: string, all = false, important = false) =>
    get<{ cards: QueueCard[]; total_cards: number }>(
      `/api/queue?today=${today}${all ? "&all=true" : ""}${important ? "&important=true" : ""}`),
  staged: () => get<{ cards: StagedCard[] }>("/api/staged"),
  cards: (today: string) => get<{ cards: DeckCard[] }>(`/api/cards?today=${today}`),
  activity: (today: string, days = 182, ahead = 14) => get<Activity>(`/api/activity?today=${today}&days=${days}&ahead=${ahead}`),
  insights: (today: string) => get<Insights>(`/api/insights?today=${today}`),
  async postEvents(events: LogEvent[]) {
    const res = await fetch("/api/events", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ events }),
    });
    if (!res.ok) throw new ApiError(res.status, `/api/events → ${res.status}`);
    return (await res.json()) as { accepted: string[]; duplicates: string[]; rejected: string[] };
  },
};

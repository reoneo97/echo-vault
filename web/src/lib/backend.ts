/**
 * The server backend (FastAPI on the homelab, proxied by Caddy at /backend): card generation jobs
 * and the tutor. Everything that calls an LLM lives behind these endpoints.
 */
import { ApiError } from "./api";

const BASE = "/backend";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(BASE + path, {
    ...init,
    headers: { Accept: "application/json", ...(init?.body ? { "Content-Type": "application/json" } : {}) },
  });
  if (!res.ok) {
    let detail = `${res.status}`;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch { /* keep status */ }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export type NoteStatus = "new" | "changed" | "processed";
export interface NoteInfo { path: string; status: NoteStatus; modified: number; words: number }

export type JobNoteStatus = "queued" | "waiting" | "running" | "done" | "skipped" | "failed" | "cancelled";
export interface JobNote { path: string; status: JobNoteStatus; cards: number; detail: string }
export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";
/** Automatic generation (backend/app/schedule.py). */
export interface Schedule {
  every_days: number;
  hour: number;
  timezone: string;
  last_run: string | null;
  next_run: string | null;
}

export interface Job {
  id: string;
  kind: "generate" | "backfill-context";
  source: string;
  status: JobStatus;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  notes: JobNote[];
  total_cards: number;
  card_ids?: string[];
  error: string;
  counts: Partial<Record<JobNoteStatus, number>>;
  params: { paths: string[]; all_pending: boolean; force: boolean; max_cards: number | null };
}
export interface JobRequest {
  kind?: "generate" | "backfill-context";
  paths?: string[];
  all_pending?: boolean;
  limit?: number;
  force?: boolean;
  max_cards?: number;
}

export interface TutorTurn { role: "user" | "assistant"; content: string }
export type Assessment = "correct" | "partial" | "incorrect" | "none";
export interface TutorReply {
  session_id: string;
  reply: string;
  cards_referenced: string[];
  assessment: Assessment;
  topic: string;
  cards: { id: string; question: string; source: string }[];
}
export interface TutorTopic { topic: string; cards: number; avg_easiness: number }

export const backend = {
  notes: () => call<{ notes: NoteInfo[]; pending: number }>("/notes"),
  jobs: () => call<{ jobs: Job[]; schedule?: Schedule }>("/jobs"),
  job: (id: string) => call<Job>(`/jobs/${encodeURIComponent(id)}`),
  startJob: (req: JobRequest) => call<Job>("/jobs", { method: "POST", body: JSON.stringify({ source: "web", ...req }) }),
  cancelJob: (id: string) => call<Job>(`/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  tutorTopics: () => call<{ topics: TutorTopic[] }>("/tutor/topics"),
  tutorChat: (body: { session_id: string; message: string; history: TutorTurn[]; focus: string }) =>
    call<TutorReply>("/tutor/chat", { method: "POST", body: JSON.stringify(body) }),
};

export const ACTIVE: JobStatus[] = ["queued", "running"];

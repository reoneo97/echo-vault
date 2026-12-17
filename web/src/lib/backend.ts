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
  kind: "generate" | "backfill-context" | "compare";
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
export interface TutorTopic { topic: string; cards: number; reviewed: number; retention: number | null; avg_difficulty: number | null }

// ── Experiments (backend/app/experiments.py, comparisons.py) ─────────────────
export interface ArmSpec { prompt: string; model: string }
export interface PinnedArm extends ArmSpec { pinned: string; prompt_version: string }
export interface PromptVersion { version: string; aliases: string[]; description: string; created: number | null }
export interface ExperimentOptions {
  prompt_name: string;
  versions: PromptVersion[];
  live_model: string;
  live_alias: string;
  judge_model: string;
  critic_model: string;
}
export interface LiveArmMetrics {
  cards: number; decided: number; accepted: number; rejected: number; pending: number; edited: number;
  accept_rate: number | null; edit_rate: number | null; notes: number; empty_notes: number;
  cards_per_note: number | null; accepted_per_note: number | null; reasons: Record<string, number>;
  reviews: number; reviewed_cards: number; again_rate: number | null;
}
export interface LiveExperiment {
  id: string; name: string; status: "running" | "stopped"; started_at: string; stopped_at: string | null;
  target_per_arm: number; arms: Record<"A" | "B", PinnedArm>;
  notes_run: Record<string, number>; mlflow_runs?: Record<string, { experiment_id: string; run_id: string }>;
  metrics?: { arms: Record<"A" | "B", LiveArmMetrics>; accept_p_value: number | null; target_per_arm: number; ready: boolean };
}
export interface CompareCard {
  type: "standard" | "multiple_choice" | "true_false";
  question: string; answer: string; options: string[] | null; correct_answer: string | null;
  explanation: string; option_rationales: string[] | null; source_excerpt: string;
}
export type Side = "1" | "2";
export interface CompareRun {
  cards: CompareCard[]; error: boolean;
  // only after reveal
  arm?: "A" | "B"; seconds?: number; model_used?: string; input_tokens?: number; output_tokens?: number;
  generated?: number; approved?: number; error_text?: string;
}
export interface CompareVote { winner: Side | "tie"; keep: Partial<Record<Side, boolean[]>>; comment: string; voted_at?: string }
export interface CompareNote {
  path: string; content: string; status: JobNoteStatus; runs: Record<Side, CompareRun | null>; vote: CompareVote | null;
  order?: ["A" | "B", "A" | "B"]; judge?: { winner: Side | "tie" | "error"; reason: string } | null;
}
export interface CompareArmSummary {
  human_wins: number; judge_wins: number; cards: number; kept: number; shown: number; notes: number;
  keep_rate: number | null; cards_per_note: number | null; seconds_per_note: number | null;
  input_tokens: number; output_tokens: number; errors: number;
}
export interface Comparison {
  id: string; name: string; created_at: string; status: "queued" | "running" | "done" | "cancelled" | "interrupted";
  max_cards: number; revealed_at: string | null; notes: CompareNote[];
  arms?: Record<"A" | "B", PinnedArm>;
  summary?: { arms: Record<"A" | "B", CompareArmSummary>; voted: number; human_ties: number; judge_ties: number;
    judge_agreement: number | null; judge_agreement_n: number };
  mlflow_runs?: Record<string, { experiment_id: string; run_id: string }>;
}
export interface ComparisonSummary {
  id: string; name: string; created_at: string; status: Comparison["status"]; notes: number; voted: number; revealed_at: string | null;
}

export const backend = {
  notes: () => call<{ notes: NoteInfo[]; pending: number }>("/notes"),
  jobs: () => call<{ jobs: Job[]; schedule?: Schedule }>("/jobs"),
  job: (id: string) => call<Job>(`/jobs/${encodeURIComponent(id)}`),
  startJob: (req: JobRequest) => call<Job>("/jobs", { method: "POST", body: JSON.stringify({ source: "web", ...req }) }),
  cancelJob: (id: string) => call<Job>(`/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  experimentOptions: () => call<ExperimentOptions>("/experiments/options"),
  live: () => call<{ current: LiveExperiment | null; past: LiveExperiment[] }>("/experiments/live"),
  pastLive: (id: string) => call<LiveExperiment>(`/experiments/live/${encodeURIComponent(id)}`),
  startLive: (body: { name: string; arms: ArmSpec[]; target_per_arm: number }) =>
    call<LiveExperiment>("/experiments/live", { method: "POST", body: JSON.stringify(body) }),
  stopLive: () => call<LiveExperiment>("/experiments/live/stop", { method: "POST" }),
  comparisons: () => call<{ comparisons: ComparisonSummary[] }>("/comparisons"),
  comparison: (id: string) => call<Comparison>(`/comparisons/${encodeURIComponent(id)}`),
  startComparison: (body: { name: string; paths: string[]; arms: ArmSpec[]; max_cards: number }) =>
    call<Comparison>("/comparisons", { method: "POST", body: JSON.stringify(body) }),
  vote: (id: string, index: number, vote: Omit<CompareVote, "voted_at">) =>
    call<Comparison>(`/comparisons/${encodeURIComponent(id)}/notes/${index}/vote`, { method: "PUT", body: JSON.stringify(vote) }),
  reveal: (id: string) => call<Comparison>(`/comparisons/${encodeURIComponent(id)}/reveal`, { method: "POST" }),
  tutorTopics: () => call<{ topics: TutorTopic[] }>("/tutor/topics"),
  tutorChat: (body: { session_id: string; message: string; history: TutorTurn[]; focus: string }) =>
    call<TutorReply>("/tutor/chat", { method: "POST", body: JSON.stringify(body) }),
};

export const ACTIVE: JobStatus[] = ["queued", "running"];

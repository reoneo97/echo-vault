import { requestUrl } from "obsidian";
import { EchoVaultSettings, CardFeedbackEntry, ReviewEvent } from "./types";

export async function checkBackendHealth(
    settings: EchoVaultSettings
): Promise<boolean> {
    try {
        const res = await requestUrl({
            url: `${settings.backendUrl}/health`,
            method: "GET",
        });
        return res.status === 200 && res.json?.status === "ok";
    } catch {
        return false;
    }
}


// ── Server jobs ───────────────────────────────────────────────────────────────
// Card generation runs on the homelab server; this plugin never calls an LLM. It starts a job
// (notes by vault-relative path) and polls it. The server reads notes from its Syncthing copy, so
// `expect` carries each note's sha256 and the job waits until that exact version has arrived.

export type JobNoteStatus = "queued" | "waiting" | "running" | "done" | "skipped" | "failed" | "cancelled";
export interface JobNote { path: string; status: JobNoteStatus; cards: number; detail: string }
export interface ServerJob {
    id: string;
    kind: "generate" | "backfill-context";
    status: "queued" | "running" | "done" | "failed" | "cancelled";
    notes: JobNote[];
    total_cards: number;
    card_ids?: string[];
    error: string;
    counts: Partial<Record<JobNoteStatus, number>>;
}
export interface JobRequest {
    paths?: string[];
    all_pending?: boolean;
    limit?: number;
    force?: boolean;
    max_cards?: number;
    expect?: Record<string, string>;
}

export async function startJob(req: JobRequest, settings: EchoVaultSettings): Promise<ServerJob> {
    const res = await requestUrl({
        url: `${settings.backendUrl}/jobs`,
        method: "POST",
        contentType: "application/json",
        body: JSON.stringify({ kind: "generate", source: "plugin", ...req }),
    });
    return res.json as ServerJob;
}

export async function getJob(id: string, settings: EchoVaultSettings): Promise<ServerJob> {
    const res = await requestUrl({ url: `${settings.backendUrl}/jobs/${encodeURIComponent(id)}`, method: "GET" });
    return res.json as ServerJob;
}

const TERMINAL = new Set(["done", "failed", "cancelled"]);

export async function waitForJob(
    id: string, settings: EchoVaultSettings, onUpdate?: (job: ServerJob) => void, intervalMs = 2000,
): Promise<ServerJob> {
    for (;;) {
        const job = await getJob(id, settings);
        onUpdate?.(job);
        if (TERMINAL.has(job.status)) return job;
        await new Promise((r) => setTimeout(r, intervalMs));
    }
}

export async function sendFeedback(
    entries: CardFeedbackEntry[],
    settings: EchoVaultSettings
): Promise<void> {
    await requestUrl({
        url: `${settings.backendUrl}/feedback`,
        method: "POST",
        contentType: "application/json",
        body: JSON.stringify({ entries }),
    });
}

export async function sendReviewEvents(
    events: ReviewEvent[],
    settings: EchoVaultSettings
): Promise<void> {
    if (events.length === 0) return;
    await requestUrl({
        url: `${settings.backendUrl}/review-events`,
        method: "POST",
        contentType: "application/json",
        body: JSON.stringify({ events }),
    });
}


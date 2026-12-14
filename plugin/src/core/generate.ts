/**
 * Card generation — runs on the homelab server, never on this machine.
 *
 * The plugin still owns the git side (commit, per-file diffs, scope filter) to decide WHICH notes
 * changed, then starts a server job for those paths and polls it. The server reads each note from its
 * Syncthing copy (waiting until the version hashed here arrives), generates cards with the agent
 * pipeline, and appends them to staged_queue.json, which syncs back and shows up in triage
 * (plugin "Review staged cards" panel or the web app). See backend/app/jobs.py.
 */
import { Notice, Vault } from "obsidian";
import { gitCommit, gitDiff, gitResetLastCommit, isOwnGitRepo, gitInit, gitHasCommits } from "./git";
import { JobRequest, ServerJob, startJob, waitForJob } from "./api-client";
import { FlashcardStore } from "./store";
import { Logger } from "./logger";
import { EchoVaultSettings } from "./types";
import { hashContent } from "./utils";

export type GenerateStage = "committing" | "analyzing" | "generating";

/** Outcome of a server generation job, as the UI needs it. */
export interface ServerGenerationResult {
    job: ServerJob;
    totalCards: number;
    cardIds: string[];
}

const MAX_FILES_PER_COMMIT_BATCH = 10;
const MAX_NOTES_PER_JOB = 50; // server limit

async function sha256Hex(bytes: ArrayBuffer): Promise<string> {
    const digest = await crypto.subtle.digest("SHA-256", bytes);
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** sha256 of each note's bytes on disk — the server waits until Syncthing has delivered exactly these. */
async function expectedHashes(paths: string[], vault: Vault): Promise<Record<string, string>> {
    const out: Record<string, string> = {};
    for (const p of paths) {
        try {
            out[p] = await sha256Hex(await vault.adapter.readBinary(p));
        } catch {
            // unreadable here: let the server use whatever copy it has
        }
    }
    return out;
}

function maxCards(settings: EchoVaultSettings): number {
    return Math.max(1, Math.min(20, settings.maxCardsPerGeneration || 5));
}

/** Start a generation job on the server and wait for it, with progress notices. */
export async function runServerJob(
    req: JobRequest,
    vault: Vault,
    settings: EchoVaultSettings,
    logger?: Logger,
    onUpdate?: (job: ServerJob) => void,
): Promise<ServerGenerationResult> {
    const expect = req.paths?.length ? await expectedHashes(req.paths, vault) : undefined;
    const started = await startJob({ max_cards: maxCards(settings), ...req, ...(expect ? { expect } : {}) }, settings);
    logger?.info("Server job started", { id: started.id, paths: req.paths?.length ?? "all pending" });
    const notice = new Notice("Generating cards on the server…", 0);
    let job: ServerJob;
    try {
        job = await waitForJob(started.id, settings, (j) => {
            const c = j.counts;
            const finished = (c.done ?? 0) + (c.skipped ?? 0) + (c.failed ?? 0);
            notice.setMessage(`Generating cards on the server… ${finished}/${j.notes.length} notes, ${j.total_cards} cards`);
            onUpdate?.(j);
        });
    } finally {
        notice.hide();
    }
    const failed = job.notes.filter((n) => n.status === "failed");
    logger?.info("Server job finished", { id: job.id, status: job.status, cards: job.total_cards, failed: failed.length });
    if (failed.length > 0) {
        logger?.warn("Notes failed on the server", { notes: failed.map((n) => `${n.path}: ${n.detail}`) });
        new Notice(`${failed.length} note${failed.length > 1 ? "s" : ""} failed: ${failed[0].detail}`);
    }
    return { job, totalCards: job.total_cards, cardIds: job.card_ids ?? [] };
}

function scopeFilter(settings: EchoVaultSettings): (path: string) => boolean {
    const scopePrefixes = settings.scopedFolders
        ? settings.scopedFolders.split(",").map((s) => s.trim()).filter(Boolean).map((s) => s.endsWith("/") ? s : s + "/")
        : [];
    const excludePrefixes = settings.excludeFilePrefixes
        ? settings.excludeFilePrefixes.split(",").map((s) => s.trim()).filter(Boolean)
        : [];
    return (path: string) => {
        if (!path.endsWith(".md")) return false;
        if (path.startsWith(settings.flashcardFolderPath + "/") || path.startsWith(".obsidian/")) return false;
        if (scopePrefixes.length > 0 && !scopePrefixes.some((p) => path.startsWith(p))) return false;
        const basename = path.split("/").pop() ?? "";
        return !excludePrefixes.some((p) => basename.startsWith(p));
    };
}

/** Mark notes the server handled (done or nothing new) as processed, which also drops them from the import queue. */
async function recordHandled(job: ServerJob, vault: Vault, store: FlashcardStore): Promise<void> {
    const handled = job.notes.filter((n) => n.status === "done" || n.status === "skipped");
    const files: { path: string; contentHash: string }[] = [];
    for (const n of handled) {
        try {
            files.push({ path: n.path, contentHash: hashContent(await vault.adapter.read(n.path)) });
        } catch {
            // note gone locally; nothing to record
        }
    }
    if (files.length > 0) await store.recordProcessedFiles(files);
}

/**
 * Commit the vault, find changed notes in scope, and generate cards for them on the server.
 * Returns null when there is nothing to do (no changes / nothing in scope).
 */
export async function commitAndGenerate(
    vaultPath: string,
    vault: Vault,
    store: FlashcardStore,
    settings: EchoVaultSettings,
    logger?: Logger,
    onProgress?: (stage: GenerateStage) => void
): Promise<ServerGenerationResult | null> {
    logger?.info("commitAndGenerate started", { vaultPath });

    if (!(await isOwnGitRepo(vaultPath))) {
        logger?.info("No git repo found, initializing");
        new Notice("Initializing git repository in vault...");
        await gitInit(vaultPath);
    }
    const hasCommits = await gitHasCommits(vaultPath);

    onProgress?.("committing");
    new Notice("Committing vault changes...");
    if (!hasCommits) {
        const initial = await gitCommit(vaultPath, "Initial commit");
        if (!initial.hasChanges) {
            new Notice("No files to commit.");
            return null;
        }
    }
    const commitResult = await gitCommit(vaultPath, `EchoVault: ${new Date().toLocaleString()}`);
    if (!commitResult.hasChanges) {
        logger?.info("No changes to commit");
        new Notice("No changes to commit.");
        return null;
    }
    logger?.info("Committed", { hash: commitResult.hash });

    onProgress?.("analyzing");
    const { files } = await gitDiff(vaultPath, commitResult.hash);
    const inScope = scopeFilter(settings);
    let paths = [...new Set(files.map((f) => f.path))].filter(inScope);
    logger?.info("Changed notes in scope", { changed: files.length, inScope: paths.length });
    if (paths.length === 0) {
        new Notice("No changed notes matched the scoped folders setting.");
        return null;
    }
    if (paths.length > MAX_FILES_PER_COMMIT_BATCH) {
        const overflow = paths.slice(MAX_FILES_PER_COMMIT_BATCH);
        await store.initImportQueue(overflow);
        new Notice(`Processing ${MAX_FILES_PER_COMMIT_BATCH} of ${paths.length} changed notes. ${overflow.length} more queued — use "Import Existing Notes" to continue.`);
        paths = paths.slice(0, MAX_FILES_PER_COMMIT_BATCH);
    }

    onProgress?.("generating");
    let result: ServerGenerationResult;
    try {
        result = await runServerJob({ paths }, vault, settings, logger);
    } catch (e: unknown) {
        const msg = e instanceof Error ? e.message : String(e);
        logger?.error("Server job failed to start, reverting commit", { error: msg });
        await gitResetLastCommit(vaultPath);
        new Notice(`Couldn't reach the EchoVault server: ${msg}. Commit reverted — retry when it's online.`);
        return null;
    }
    await recordHandled(result.job, vault, store);
    return result;
}

/** Generate cards for notes chosen in the import queue panel. */
export async function importSelected(
    filePaths: string[],
    _vaultPath: string,
    vault: Vault,
    store: FlashcardStore,
    settings: EchoVaultSettings,
    logger?: Logger,
    onProgress?: (completed: number, total: number) => void,
): Promise<ServerGenerationResult | null> {
    const paths = filePaths.filter((p) => p.endsWith(".md")).slice(0, MAX_NOTES_PER_JOB);
    if (paths.length === 0) return null;
    const result = await runServerJob({ paths }, vault, settings, logger, (job) => {
        const c = job.counts;
        onProgress?.((c.done ?? 0) + (c.skipped ?? 0) + (c.failed ?? 0), job.notes.length);
    });
    await recordHandled(result.job, vault, store);
    return result;
}

/** Generate cards for every note the server hasn't made cards from yet (server-side scope). */
export async function importVault(
    _vaultPath: string,
    vault: Vault,
    store: FlashcardStore,
    settings: EchoVaultSettings,
    logger?: Logger,
): Promise<ServerGenerationResult | null> {
    const result = await runServerJob({ all_pending: true, limit: MAX_NOTES_PER_JOB }, vault, settings, logger);
    if (result.job.notes.length === 0) new Notice("Every note already has cards — nothing new to generate.");
    await recordHandled(result.job, vault, store);
    return result;
}

/** Regenerate from the whole current note, even if cards were already made from it. */
export async function forceGenerateFromFile(
    filePath: string,
    _vaultPath: string,
    vault: Vault,
    store: FlashcardStore,
    settings: EchoVaultSettings,
    logger?: Logger,
): Promise<ServerGenerationResult | null> {
    if (!filePath.endsWith(".md")) {
        new Notice("Only markdown notes can be turned into cards.");
        return null;
    }
    const result = await runServerJob({ paths: [filePath], force: true }, vault, settings, logger);
    await recordHandled(result.job, vault, store);
    return result;
}

/**
 * FSRS-6 spaced repetition, applied by calendar day. Must stay identical to
 * review_app/review_app/fsrs.py (see its docstring for the rules); both are checked against
 * fixtures/fsrs-vectors.json, generated from the reference implementation (py-fsrs 6.3.4).
 *
 * Memory = stability (days until recall chance falls to 90%) + difficulty (1-10).
 * Ratings from quality 0-5: 0-1 Again, 2-3 Hard, 4 Good, 5 Easy. Hard is a pass.
 * Again brings the card back the same day (interval 0).
 */

const W = [
    0.212, 1.2931, 2.3065, 8.2956, 6.4133, 0.8334, 3.0194, 0.001, 1.8722, 0.1666, 0.796,
    1.4835, 0.0614, 0.2629, 1.6483, 0.6014, 1.8729, 0.5425, 0.0912, 0.0658, 0.1542,
];
const DESIRED_RETENTION = 0.9;
const MAX_INTERVAL = 36500;
const DECAY = -W[20];
const FACTOR = 0.9 ** (1 / DECAY) - 1;
const S_MIN = 0.001;

export const AGAIN = 1, HARD = 2, GOOD = 3, EASY = 4;
export const PASS_QUALITY = 2;

export interface Memory { stability: number; difficulty: number }

export function ratingOf(quality: number): number {
    return quality <= 1 ? AGAIN : quality <= 3 ? HARD : quality === 4 ? GOOD : EASY;
}

export function passed(quality: number): boolean {
    return quality >= PASS_QUALITY;
}

export function retrievability(stability: number, elapsedDays: number): number {
    return (1 + FACTOR * Math.max(0, elapsedDays) / stability) ** DECAY;
}

const clampD = (d: number) => Math.min(Math.max(d, 1), 10);
const initialDifficulty = (rating: number) => W[4] - Math.exp(W[5] * (rating - 1)) + 1;

export function nextInterval(stability: number): number {
    const days = (stability / FACTOR) * (DESIRED_RETENTION ** (1 / DECAY) - 1);
    return Math.min(Math.max(Math.floor(days + 0.5), 1), MAX_INTERVAL);
}

function shortTermStability(s: number, rating: number): number {
    let inc = Math.exp(W[17] * (rating - 3 + W[18])) * s ** -W[19];
    if (rating >= HARD) inc = Math.max(inc, 1);
    return Math.max(s * inc, S_MIN);
}

function nextDifficulty(d: number, rating: number): number {
    const delta = -(W[6] * (rating - 3));
    const damped = d + ((10 - d) * delta) / 9;
    return clampD(W[7] * initialDifficulty(EASY) + (1 - W[7]) * damped);
}

function nextStability(d: number, s: number, r: number, rating: number): number {
    let out: number;
    if (rating === AGAIN) {
        const longTerm = W[11] * d ** -W[12] * ((s + 1) ** W[13] - 1) * Math.exp((1 - r) * W[14]);
        out = Math.min(longTerm, s / Math.exp(W[17] * W[18]));
    } else {
        const hardPenalty = rating === HARD ? W[15] : 1;
        const easyBonus = rating === EASY ? W[16] : 1;
        out = s * (1 + Math.exp(W[8]) * (11 - d) * s ** -W[9] * (Math.exp((1 - r) * W[10]) - 1) * hardPenalty * easyBonus);
    }
    return Math.max(out, S_MIN);
}

/** One review. memory=null for a card's first review. Returns the new memory and interval in days. */
export function fsrsStep(memory: Memory | null, rating: number, elapsedDays: number): { memory: Memory; interval: number } {
    let next: Memory;
    if (memory === null) {
        next = { stability: Math.max(W[rating - 1], S_MIN), difficulty: clampD(initialDifficulty(rating)) };
    } else if (elapsedDays < 1) {
        next = { stability: shortTermStability(memory.stability, rating), difficulty: nextDifficulty(memory.difficulty, rating) };
    } else {
        const r = retrievability(memory.stability, elapsedDays);
        next = {
            stability: nextStability(memory.difficulty, memory.stability, r, rating),
            difficulty: nextDifficulty(memory.difficulty, rating),
        };
    }
    return { memory: next, interval: rating === AGAIN ? 0 : nextInterval(next.stability) };
}

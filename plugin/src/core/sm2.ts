export interface SM2State {
    repetitions: number;
    easinessFactor: number;
    interval: number;
}

export interface SM2Result extends SM2State {
    nextReviewDate: string;
}

/**
 * Pure SM-2 step. Must stay identical to backend/app/sm2.py — both are checked
 * against fixtures/sm2-vectors.json.
 * @param quality Rating 0-5 (0=Again, 2=Hard, 4=Good, 5=Easy)
 */
export function sm2Step(
    quality: number,
    repetitions: number,
    easinessFactor: number,
    interval: number
): SM2State {
    let newRepetitions: number;
    let newInterval: number;

    if (quality < 3) {
        newRepetitions = 0;
        newInterval = 0;
    } else {
        newRepetitions = repetitions + 1;
        if (repetitions === 0) {
            newInterval = 1;
        } else if (repetitions === 1) {
            newInterval = 6;
        } else {
            newInterval = Math.floor(interval * easinessFactor + 0.5);
        }
    }

    let newEF =
        easinessFactor +
        (0.1 - (5 - quality) * (0.08 + (5 - quality) * 0.02));
    if (newEF < 1.3) newEF = 1.3;

    return {
        repetitions: newRepetitions,
        easinessFactor: Math.floor(newEF * 100 + 0.5) / 100,
        interval: newInterval,
    };
}

/** SM-2 step scheduled from today's date. */
export function sm2(
    quality: number,
    repetitions: number,
    easinessFactor: number,
    interval: number
): SM2Result {
    const state = sm2Step(quality, repetitions, easinessFactor, interval);
    const next = new Date();
    next.setDate(next.getDate() + state.interval);
    return { ...state, nextReviewDate: next.toISOString().split("T")[0] };
}

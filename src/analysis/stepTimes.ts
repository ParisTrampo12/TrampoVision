/**
 * Seconds spent in each step of the last pose reading, for the bench (issue #25): scripts/base-eval.ts reads them from the page
 * (`window.__trampovisionSteps`) once the analysis is saved, and tools/reference/banc.py turns them into seconds of computing per
 * second of video. Nothing is shown to the user and nothing leaves the page.
 */
export interface StepTimes {
  /** Loading the pose model (and its detector): downloads, compiling, the first run. */
  modele_s: number;
  /** Seeking the hidden <video> to each analyzed frame (decoding). */
  lecture_s: number;
  /**
   * The person detector, alone. `null` for an engine whose detector and pose model run as one call (MediaPipe, and the motion
   * detector in front of it): their time is all in `pose_s`.
   */
  detection_s: number | null;
  /** The pose model on the people found (or the whole call, for an engine without a separate detector). */
  pose_s: number;
  /** The second reading of the flights (flightReread.ts): its seeks and its pose model together. 0 when it does not run. */
  relecture_s: number;
}

declare global {
  // Read by scripts/base-eval.ts through Playwright.
  var __trampovisionSteps: StepTimes | undefined;
}

/** A fresh record, published on the page at once: a reading that fails half way still shows what it spent. */
export function startStepTimes(): StepTimes {
  const times: StepTimes = { modele_s: 0, lecture_s: 0, detection_s: null, pose_s: 0, relecture_s: 0 };
  globalThis.__trampovisionSteps = times;
  return times;
}

type Step = 'modele_s' | 'lecture_s' | 'detection_s' | 'pose_s' | 'relecture_s';

/** Runs `work` and adds the seconds it took to `step`. */
export async function timeStep<T>(times: StepTimes, step: Step, work: () => T | Promise<T>): Promise<T> {
  const start = performance.now();
  try {
    return await work();
  } finally {
    times[step] = (times[step] ?? 0) + (performance.now() - start) / 1000;
  }
}

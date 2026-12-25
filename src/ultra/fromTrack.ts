import type { AnalysisResult, PoseTrack } from '../analysis/types';
import { LM } from '../pose/landmarks';
import { HALPE26 } from '../pose/onnx/keypointMaps';
import type { Keypoint } from '../pose/types';
import { decodeRoutine } from './decode';
import { TRUNK } from './evidence';
import { J, JOINTS, trunkAngle, type Reading } from './readPose';
import type { UltraRoutine } from './routine';
import type { AthleteTrack, Sighting } from './track';

/**
 * The routine decoder of the ultra mode on a pose track of any engine: one reading a frame (33 landmarks) instead of several (Halpe 26),
 * and the flights of the analysis instead of the ones it looks for. No model runs.
 */

/** A contact longer than this between two flights is somebody standing on the bed: the flights are not joined, seconds. */
const LONGEST_CONTACT = 0.7;
/** Half a usual contact with the bed: what a flight gets on a side where no other is joined, seconds. */
const HALF_CONTACT = 0.17;
/** Joints under this score say nothing of where the body is. */
const SEEN = 0.25;

/** One frame of the app as a reading of the ultra mode: the neck and the pelvis are the middles of the shoulders and of the hips. */
export function readingOf(landmarks: readonly Keypoint[]): Reading {
  const points = new Float32Array(3 * JOINTS);
  HALPE26.forEach((from, k) => {
    if (from < 0) return;
    const { x, y, visibility } = landmarks[from];
    points.set([x, y, visibility], 3 * k);
  });
  const middle = (to: number, a: number, b: number) => {
    const p = landmarks[a];
    const q = landmarks[b];
    points.set([(p.x + q.x) / 2, (p.y + q.y) / 2, Math.min(p.visibility, q.visibility)], 3 * to);
  };
  middle(J.neck, LM.L_SHOULDER, LM.R_SHOULDER);
  middle(J.pelvis, LM.L_HIP, LM.R_HIP);
  points.copyWithin(3 * J.headTop, 3 * J.nose, 3 * J.nose + 3);
  const core: number[] = [
    J.nose,
    J.neck,
    J.pelvis,
    J.lShoulder,
    J.rShoulder,
    J.lHip,
    J.rHip,
    J.lKnee,
    J.rKnee,
    J.lAnkle,
    J.rAnkle,
  ];
  const score = core.reduce((sum, k) => sum + points[3 * k + 2], 0) / core.length;
  return { points, score, angle: trunkAngle(points) };
}

function boxOf(p: Float32Array): Sighting | null {
  let [x0, x1, y0, y1] = [Infinity, -Infinity, Infinity, -Infinity];
  for (let k = 0; k < JOINTS; k++) {
    if (p[3 * k + 2] <= SEEN) continue;
    x0 = Math.min(x0, p[3 * k]);
    x1 = Math.max(x1, p[3 * k]);
    y0 = Math.min(y0, p[3 * k + 1]);
    y1 = Math.max(y1, p[3 * k + 1]);
  }
  return x1 < x0 ? null : { x: (x0 + x1) / 2, y: (y0 + y1) / 2, w: x1 - x0, h: y1 - y0, seen: true };
}

/** The flights of the analysis, from the middle of a contact with the bed to the middle of the next one, in frames. */
export function spansOf(
  cycles: readonly { takeoffTimeS: number | null; landingTimeS: number | null }[],
  fps: number,
  frames: number,
): { from: number; to: number }[] {
  const whole = cycles.flatMap((c) =>
    c.takeoffTimeS === null || c.landingTimeS === null ? [] : [{ up: c.takeoffTimeS, down: c.landingTimeS }],
  );
  const frame = (t: number) => Math.max(0, Math.min(frames - 1, Math.round(t * fps)));
  return whole
    .map(({ up, down }, i) => {
      const before = whole[i - 1];
      const after = whole[i + 1];
      return {
        from: frame(before && up - before.down < LONGEST_CONTACT ? (before.down + up) / 2 : up - HALF_CONTACT),
        to: frame(after && after.up - down < LONGEST_CONTACT ? (down + after.up) / 2 : down + HALF_CONTACT),
      };
    })
    .filter((s) => s.to - s.from > 0.2 * fps);
}

/** What the decoder reads of the flights the analysis found; null when nobody was read. */
export function routineOfTrack(track: PoseTrack, result: AnalysisResult): UltraRoutine | null {
  const readings = track.frames.map((f) => (f ? [readingOf(f)] : []));
  const trunks = readings
    .flat()
    .map(({ points: p }) => Math.hypot(p[3 * J.neck] - p[3 * J.pelvis], p[3 * J.neck + 1] - p[3 * J.pelvis + 1]))
    .sort((a, b) => a - b);
  // The trunk looks shorter when it leans to the camera, hardly ever longer.
  const body = (trunks[Math.floor(trunks.length * 0.75)] ?? 0) / TRUNK;
  if (!body) return null;
  const athlete: AthleteTrack = {
    boxes: readings.map((list, i) => {
      const seen = list.length ? boxOf(list[0].points) : null;
      if (seen || !Number.isFinite(result.comX[i])) return seen;
      return { x: result.comX[i], y: result.comY[i], w: 0.4 * body, h: 0.6 * body, seen: false };
    }),
    camera: readings.map(() => ({ x: 0, y: 0 })),
    body,
    cuts: [],
    others: readings.map(() => []),
    spans: spansOf(result.jumps.cycles, track.fps, readings.length),
  };
  return decodeRoutine(readings, athlete, track.fps).routine;
}

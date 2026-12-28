import { LM } from '../pose/landmarks';
import type { Keypoint } from '../pose/types';

/**
 * How the body is held around the contacts with the bed, read on the poses (tools/nommage/classifieur.py): a landing on the seat, the back
 * or the front shows in where the trunk, the thighs and the shins point, not in the trunk alone.
 */

/** What one window of time gives: see `POSTURE_SIZE`. */
export type Posture = number[];
/** Three segments × (to the right, sideways, down, length), three heights between shoulders, hips and ankles, how sure the hips are, and 1. */
export const POSTURE_SIZE = 17;

/** Seconds around a contact: in the air, at the contact, on the bed. */
const LANDING: [number, number][] = [
  [-0.12, -0.02],
  [0, 0.1],
  [0.12, 0.25],
];
const TAKEOFF: [number, number][] = [
  [-0.25, -0.12],
  [-0.1, 0],
  [0.02, 0.12],
];
const SURE = 0.25;

interface Point {
  x: number;
  y: number;
  score: number;
}
type Joints = Record<'shoulders' | 'hips' | 'knees' | 'ankles', Point | null>;

/** The middle of the two sides, the surer one weighing more; null when neither is seen. */
function middle(points: readonly Keypoint[], left: number, right: number): Point | null {
  const seen = [points[left], points[right]].filter((p) => p.visibility > SURE);
  const sum = seen.reduce((s, p) => s + p.visibility, 0);
  if (!sum) return null;
  const mean = (of: 'x' | 'y') => seen.reduce((s, p) => s + p[of] * p.visibility, 0) / sum;
  return { x: mean('x'), y: mean('y'), score: sum / 2 };
}

const jointsOf = (points: readonly Keypoint[] | null): Joints | null =>
  points && {
    shoulders: middle(points, LM.L_SHOULDER, LM.R_SHOULDER),
    hips: middle(points, LM.L_HIP, LM.R_HIP),
    knees: middle(points, LM.L_KNEE, LM.R_KNEE),
    ankles: middle(points, LM.L_ANKLE, LM.R_ANKLE),
  };

const mean = (values: readonly number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : 0);

/** The length of the trunk seen from the side it is longest, over the clip: what the lengths are measured in. */
function longestTrunk(joints: readonly (Joints | null)[]): number {
  const lengths = joints.flatMap((j) =>
    j?.shoulders && j.hips ? [Math.hypot(j.shoulders.x - j.hips.x, j.shoulders.y - j.hips.y)] : [],
  );
  lengths.sort((a, b) => a - b);
  return lengths[Math.floor(0.8 * (lengths.length - 1))] || 1;
}

/** The same from the poses. */
export const trunkOf = (frames: readonly (readonly Keypoint[] | null)[]) => longestTrunk(frames.map(jointsOf));

const SEGMENTS = [
  ['hips', 'shoulders'],
  ['hips', 'knees'],
  ['knees', 'ankles'],
] as const;

function postureOf(window: readonly (Joints | null)[], trunk: number): Posture {
  if (!window.length) return Array.from({ length: POSTURE_SIZE }, () => 0);
  const out: Posture = [];
  for (const [from, to] of SEGMENTS) {
    const seen = window.flatMap((j) => {
      const [a, b] = [j?.[from], j?.[to]];
      const length = a && b ? Math.hypot(b.x - a.x, b.y - a.y) : 0;
      return a && b && length ? [{ x: (b.x - a.x) / length, y: (b.y - a.y) / length, length }] : [];
    });
    out.push(mean(seen.map((s) => s.x)), mean(seen.map((s) => Math.abs(s.x))), mean(seen.map((s) => s.y)));
    out.push((2 * mean(seen.map((s) => s.length))) / trunk);
  }
  const below = (low: keyof Joints, high: keyof Joints) =>
    (2 * mean(window.flatMap((j) => (j?.[low] && j[high] ? [j[low].y - j[high].y] : [])))) / trunk;
  out.push(below('ankles', 'hips'), below('shoulders', 'hips'), below('ankles', 'shoulders'));
  out.push(mean(window.map((j) => j?.hips?.score ?? 0)), 1);
  return out;
}

/** The postures around the landing and the takeoff of each of `jumps` (seconds; null when that end is not known), `frames` being `fps` a second. */
export function bedPostures(
  frames: readonly (readonly Keypoint[] | null)[],
  fps: number,
  jumps: readonly { takeoffS: number | null; landingS: number | null }[],
): { takeoff: Posture[] | null; landing: Posture[] | null }[] {
  const joints = frames.map(jointsOf);
  const trunk = longestTrunk(joints);
  const around = (t: number | null, windows: readonly [number, number][]) =>
    t === null
      ? null
      : windows.map(([a, b]) => {
          const from = Math.max(0, Math.round((t + a) * fps));
          return postureOf(joints.slice(from, Math.max(from, Math.round((t + b) * fps) + 1)), trunk);
        });
  return jumps.map(({ takeoffS, landingS }) => ({
    takeoff: around(takeoffS, TAKEOFF),
    landing: around(landingS, LANDING),
  }));
}

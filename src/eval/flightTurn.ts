import { median } from '../analysis/signal';
import type { AnalysisResult } from '../analysis/types';
import { LM } from '../pose/landmarks';
import type { Keypoint } from '../pose/types';
import type { FrameShape } from '../skills/frameShape';

/**
 * Which way a somersault turns, and how much, read on the poses (tools/nommage/classifieur.py). Front or back is the way the trunk turns in the
 * picture times the way the athlete faces **when leaving the bed**: with an odd number of half twists the body faces the other way at the
 * landing, and the facing of the whole jump (src/skills/facing.ts) then says nothing. The trunk is followed from one end of the flight to the
 * other whatever it leaves from or lands on: feet, back or front.
 */
export interface FlightTurn {
  /** Facing at the takeoff and at the landing, about -1 (left of the picture when upright) to 1 (right); up to 2 when very clear, 0: not seen. */
  regards: [number, number];
  /** Angle of the trunk at the takeoff and at the landing, in turns (0 upright, positive head to the right), followed in between; null: not read. */
  tronc: [number, number] | null;
}

/** As in src/skills/facing.ts: the toes say less. */
const CUES = [
  ['faceVote', 1],
  ['kneeVote', 1],
  ['footVote', 0.7],
] as const;
const ON_BED_S = { takeoff: 0.35, landing: 0.25 };
const AROUND_S = 0.05;
const SURE = 0.25;
/** Seen from above or below, the trunk is too short to point anywhere: in lengths of the trunk. */
const SHORT = 0.3;
/** A longer hole can hide a turn. */
const HOLE_S = 0.5;
const MIN_READ = 4;

function facing(shape: FrameShape, time: ArrayLike<number>, from: number, to: number): number {
  let sum = 0;
  let weights = 0;
  for (const [cue, weight] of CUES) {
    const votes: number[] = [];
    for (let i = 0; i < time.length; i++)
      if (time[i] >= from && time[i] <= to && Number.isFinite(shape[cue][i])) votes.push(shape[cue][i]);
    if (votes.length < 3) continue;
    sum += weight * median(votes);
    weights += weight;
  }
  return weights ? sum / weights : 0;
}

function trunkEnds(
  flight: readonly (readonly Keypoint[] | null)[],
  fps: number,
  trunk: number,
): [number, number] | null {
  let first: number | null = null;
  let angle = 0;
  let last = 0;
  let hole = 0;
  let read = 0;
  flight.forEach((points, i) => {
    const joints = points && [LM.L_SHOULDER, LM.R_SHOULDER, LM.L_HIP, LM.R_HIP].map((k) => points[k]);
    if (!joints || joints.some((p) => !p || p.visibility <= SURE)) return;
    const [ls, rs, lh, rh] = joints;
    const x = (ls.x + rs.x - lh.x - rh.x) / 2;
    const y = (ls.y + rs.y - lh.y - rh.y) / 2;
    if (Math.hypot(x, y) < SHORT * trunk) return;
    const seen = Math.atan2(x, -y) / (2 * Math.PI);
    angle = first === null ? seen : seen - Math.round(seen - angle);
    first ??= angle;
    hole = Math.max(hole, i - last);
    last = i;
    read++;
  });
  hole = Math.max(hole, flight.length - 1 - last);
  return first === null || read < MIN_READ || hole >= HOLE_S * fps ? null : [first, angle];
}

/** One `FlightTurn` for each of `jumps` (seconds). `shape`: what is measured at each `time` of the analysis; `frames`: the poses, `fps` a second. */
export function flightTurns(
  { time }: Pick<AnalysisResult, 'time'>,
  shape: FrameShape,
  frames: readonly (readonly Keypoint[] | null)[],
  fps: number,
  trunk: number,
  jumps: readonly { takeoffS: number | null; landingS: number | null }[],
): FlightTurn[] {
  return jumps.map(({ takeoffS: a, landingS: b }) => {
    if (a === null || b === null) return { regards: [0, 0], tronc: null };
    const quarter = (b - a) / 4;
    // On the bed, then over the first or the last quarter of the flight: a twist seldom turns the body that early.
    const look = (bed: [number, number], air: [number, number]) =>
      facing(shape, time, ...bed) + facing(shape, time, ...air);
    return {
      regards: [
        look([a - ON_BED_S.takeoff, a + AROUND_S], [a, a + quarter]),
        look([b - AROUND_S, b + ON_BED_S.landing], [b - quarter, b]),
      ],
      tronc: trunkEnds(frames.slice(Math.max(0, Math.round(a * fps)), Math.round(b * fps) + 1), fps, trunk),
    };
  });
}

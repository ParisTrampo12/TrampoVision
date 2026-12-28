import { LM } from '../pose/landmarks';
import type { Keypoint } from '../pose/types';

/**
 * How the body turns around its own length during a flight, read on the poses (tools/nommage/classifieur.py): a half twist brings the left
 * shoulder where the right one was. Everything is measured across the trunk, so that a somersault changes nothing to it. The signed width
 * of the shoulders and hips says face or back, the nose which side: together, an angle that is followed from takeoff to landing.
 */

/** Instants read in each flight, spread evenly. */
export const TURN_STEPS = 13;
/** Four curves of `TURN_STEPS`, then what sums them up (see `turnOf`). */
export const TURN_SIZE = 4 * TURN_STEPS + 14;
/** The flight is read from this long before its takeoff to this long after its landing, seconds. */
const MARGIN_S = 0.05;
const SURE = 0.3;
/** Seen from the front, in trunk lengths: how wide the shoulders and hips are, and from the side, how far the nose is. */
const WIDE = 0.45;
const AHEAD = 0.25;
/** A side seen this wide is no doubt the left or the right one. */
const CLEAR = 0.08;

const mean = (values: readonly number[]) => (values.length ? values.reduce((a, b) => a + b, 0) / values.length : 0);

/** `TURN_STEPS` values along the flight, straight on over the frames that are not read; zeros when fewer than two are. */
function along(curve: readonly (number | null)[]): number[] {
  const read = curve.flatMap((v, i) => (v === null ? [] : [i]));
  if (read.length < 2) return Array.from({ length: TURN_STEPS }, () => 0);
  return Array.from({ length: TURN_STEPS }, (_, k) => {
    const t = (k * (curve.length - 1)) / (TURN_STEPS - 1);
    const next = read.findIndex((i) => i >= t);
    if (next <= 0) return curve[read[next < 0 ? read.length - 1 : 0]]!;
    const [a, b] = [read[next - 1], read[next]];
    return curve[a]! + ((curve[b]! - curve[a]!) * (t - a)) / (b - a);
  });
}

/** The angles one after the other, without a jump of a whole turn between two of them. */
function followed(angles: readonly number[]): number[] {
  let turns = 0;
  return angles.map((a, i) => {
    if (i) turns -= Math.round((a - angles[i - 1]) / (2 * Math.PI));
    return a + 2 * Math.PI * turns;
  });
}

const travel = (curve: readonly number[]) => curve.slice(1).reduce((sum, v, i) => sum + Math.abs(v - curve[i]), 0);

function changes(curve: readonly number[]): number {
  const clear = curve.filter((v) => Math.abs(v) > CLEAR);
  return clear.slice(1).filter((v, i) => v * clear[i] < 0).length;
}

function turnOf(flight: readonly (readonly Keypoint[] | null)[], trunk: number): number[] {
  const curves: (number | null)[][] = [[], [], [], []];
  for (const points of flight) {
    const [ls, rs, lh, rh] = [LM.L_SHOULDER, LM.R_SHOULDER, LM.L_HIP, LM.R_HIP].map((k) => points?.[k]);
    const chest = ls && rs && { x: (ls.x + rs.x) / 2, y: (ls.y + rs.y) / 2 };
    const hips = lh && rh && { x: (lh.x + rh.x) / 2, y: (lh.y + rh.y) / 2 };
    const length = chest && hips ? Math.hypot(chest.x - hips.x, chest.y - hips.y) : 0;
    const seen = [ls, rs, lh, rh].every((p) => p && p.visibility > SURE);
    if (!points || !chest || !hips || !length || !seen) {
      curves.forEach((c) => c.push(null));
      continue;
    }
    // Across the trunk, the same way whichever way up the body is.
    const across = { x: -(chest.y - hips.y) / length, y: (chest.x - hips.x) / length };
    const offset = (a: { x: number; y: number }, b: { x: number; y: number }) =>
      ((b.x - a.x) * across.x + (b.y - a.y) * across.y) / trunk;
    const nose = points[LM.NOSE];
    const ears = [points[LM.L_EAR], points[LM.R_EAR]].filter((p) => p.visibility > SURE);
    curves[0].push(offset(ls!, rs!));
    curves[1].push(offset(lh!, rh!));
    curves[2].push(
      nose.visibility > SURE && ears.length
        ? offset({ x: mean(ears.map((p) => p.x)), y: mean(ears.map((p) => p.y)) }, nose)
        : null,
    );
    curves[3].push(nose.visibility > SURE ? offset(chest, nose) : null);
  }
  const [shoulders, hips, face, head] = curves.map(along);
  const width = shoulders.map((v, i) => (v + hips[i]) / 2);
  const side = face.map((v, i) => v + head[i] / 2);
  const angles = followed(width.map((v, i) => Math.atan2(v / WIDE, side[i] / AHEAD)));
  // Facing the camera or turning one's back to it at takeoff makes no difference to what follows.
  const start = mean(width.slice(0, 3)) < 0 ? -1 : 1;
  const halves = Math.abs(mean(angles.slice(-2)) - mean(angles.slice(0, 2))) / Math.PI;
  const turned = changes(shoulders);
  return [
    ...shoulders.map((v) => 2 * v * start),
    ...hips.map((v) => 2 * v * start),
    ...side.map((v) => 2 * v * start),
    ...angles.map((a) => Math.cos(a - angles[0])),
    // The half twists: how many, at least one, clearly one, two, three; odd or even.
    halves,
    Math.min(halves, 1),
    Number(halves > 0.6),
    Number(halves > 1.5),
    Number(halves > 2.5),
    Math.cos(Math.PI * halves),
    // The same from the sides that change places alone.
    turned,
    changes(width),
    turned % 2,
    Number(turned > 1),
    travel(shoulders),
    travel(hips),
    8 * mean(width.slice(0, 3)) * mean(width.slice(-3)),
    // How far from the middle: near it, the angle says little.
    mean(width.map((v, i) => Math.hypot(v / WIDE, side[i] / AHEAD))),
  ];
}

/** The turn of the body in each of `jumps` (seconds), zeros where the flight is not known whole. `trunk`: the length of the trunk, pixels. */
export function bodyTurns(
  frames: readonly (readonly Keypoint[] | null)[],
  fps: number,
  trunk: number,
  jumps: readonly { takeoffS: number | null; landingS: number | null }[],
): number[][] {
  return jumps.map(({ takeoffS, landingS }) => {
    if (takeoffS !== null && landingS !== null) {
      const from = Math.max(0, Math.round((takeoffS - MARGIN_S) * fps));
      const flight = frames.slice(from, Math.round((landingS + MARGIN_S) * fps) + 1);
      if (flight.length >= 4) return turnOf(flight, trunk);
    }
    return Array.from({ length: TURN_SIZE }, () => 0);
  });
}

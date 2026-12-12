import { LM } from '../landmarks';
import type { Keypoint } from '../types';
import { COCO17 } from './keypointMaps';

/**
 * Three pose models' readings of the same box, merged joint by joint (the "third look" plan, issue #34): the readings that agree
 * (closer than `agreeTorso` torso lengths) are averaged, a reading alone against two that agree is left out, and where none agree
 * the first reading (RTMPose-m, the app's own) is kept. On the upstream pose bench, no box was grossly wrong for two models at
 * once: a vote of two against one puts right the head/feet flips of a single model. Only the COCO 17 joints are voted on (all
 * three models give them); the heels and toes, which only the first model gives, are its own, unless its ankle on that side was
 * voted out (then they are left unseen). Pure function: no model, no video.
 */

export interface FuseOptions {
  /** Two readings of a joint agree when they are closer than this many torso lengths (the upstream plan's 0.2). */
  agreeTorso: number;
  /**
   * The score of a joint that two readings or more agree on, at the least: the models' scores are not on one scale (RTMPose's are
   * packed between 0.45 and 0.9, ViTPose's heatmap peaks lower), and two models agreeing is worth more than either score alone.
   * Above the 0.4 below which the analysis drops a joint.
   */
  agreedScore: number;
  /** A reading of a joint below this score does not vote: two models guessing a hidden joint at the same wrong spot make no joint. */
  minVoteScore: number;
}

export const DEFAULT_FUSE_OPTIONS: FuseOptions = { agreeTorso: 0.2, agreedScore: 0.6, minVoteScore: 0.3 };

/** The heel and the toe of each side, which only the first model gives: they follow its ankle (see `fuseReadings`). */
const FEET: readonly [ankle: number, heel: number, toe: number][] = [
  [LM.L_ANKLE, LM.L_HEEL, LM.L_FOOT],
  [LM.R_ANKLE, LM.R_HEEL, LM.R_FOOT],
];

/** The joints voted on: those of COCO 17, which every model of the vote gives. */
const VOTED = COCO17;

/** The picture's size, to measure distances in pixels: the landmarks are normalized to the width and the height. */
export interface PictureSize {
  width: number;
  height: number;
}

const seen = (p: Keypoint | undefined): p is Keypoint => !!p && p.visibility > 0;

/** Hips to shoulders (middle to middle), pixels, or null when one of the four is not seen. */
function torsoLength(pose: readonly Keypoint[], size: PictureSize): number | null {
  const [ls, rs, lh, rh] = [LM.L_SHOULDER, LM.R_SHOULDER, LM.L_HIP, LM.R_HIP].map((k) => pose[k]);
  if (!seen(ls) || !seen(rs) || !seen(lh) || !seen(rh)) return null;
  const dx = ((ls.x + rs.x - lh.x - rh.x) / 2) * size.width;
  const dy = ((ls.y + rs.y - lh.y - rh.y) / 2) * size.height;
  return Math.hypot(dx, dy);
}

function median(values: number[]): number {
  const s = [...values].sort((a, b) => a - b);
  const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

const mean = (points: readonly Keypoint[]) => ({
  x: points.reduce((sum, p) => sum + p.x, 0) / points.length,
  y: points.reduce((sum, p) => sum + p.y, 0) / points.length,
});

/**
 * The merged pose of one box. `readings[0]` is the first model's (kept where the others do not settle it); every reading is a
 * pose of the app's 33 landmarks, normalized to the picture. The torso length is the median of the readings' own; with no
 * reading's torso seen, the first reading is returned as it is.
 */
export function fuseReadings(
  readings: readonly (readonly Keypoint[])[],
  size: PictureSize,
  options: Partial<FuseOptions> = {},
): Keypoint[] {
  const o = { ...DEFAULT_FUSE_OPTIONS, ...options };
  const first = readings[0];
  const out = first.map((p) => ({ ...p }));
  const torsos = readings.map((r) => torsoLength(r, size)).filter((t): t is number => t !== null && t > 0);
  if (readings.length < 2 || !torsos.length) return out;
  const near = o.agreeTorso * median(torsos);
  const close = (a: Keypoint, b: Keypoint) => Math.hypot((a.x - b.x) * size.width, (a.y - b.y) * size.height) <= near;

  for (const k of VOTED) {
    const points = readings.map((r) => r[k]).filter((p) => seen(p) && p.visibility >= o.minVoteScore);
    if (points.length < 2) continue;
    // The largest group of readings that all agree with each other, the tightest one between groups of the same size.
    let best: Keypoint[] = [];
    let bestSpread = Infinity;
    const n = points.length;
    for (let mask = 1; mask < 1 << n; mask++) {
      const group = points.filter((_, i) => mask & (1 << i));
      if (group.length < 2 || group.length < best.length) continue;
      let agree = true;
      let spread = 0;
      for (let i = 0; i < group.length && agree; i++)
        for (let j = i + 1; j < group.length; j++) {
          if (!close(group[i], group[j])) {
            agree = false;
            break;
          }
          spread += Math.hypot((group[i].x - group[j].x) * size.width, (group[i].y - group[j].y) * size.height);
        }
      if (!agree) continue;
      spread /= (group.length * (group.length - 1)) / 2;
      if (group.length > best.length || spread < bestSpread) {
        best = group;
        bestSpread = spread;
      }
    }
    if (!best.length) continue; // no two agree: the first reading stays
    const visibility = Math.max(seen(first[k]) ? first[k].visibility : 0, o.agreedScore);
    out[k] = { ...mean(best), visibility };
  }
  // A first reading whose ankle was voted out (a head/feet flip) has its heel and toe on the wrong side too: they are left unseen
  // rather than kept a torso length away from the ankle.
  for (const [ankle, heel, toe] of FEET) {
    const own = first[ankle];
    if (seen(own) && !close(own, out[ankle])) {
      out[heel] = { ...out[heel], visibility: 0 };
      out[toe] = { ...out[toe], visibility: 0 };
    }
  }
  return out;
}

import type { Keypoint, PoseEngineId } from '../pose/types';
import type { PersonBox, Seen } from './jumperTracks';

/**
 * Second reading of the jumper during the flights (`ExtractOptions.flightReread`, on by default with rtmpose-humanart): the engine
 * that chooses the jumper over the clip reads it at 10 frames a second (`TRACKS_FPS` in extractPoseTrack.ts), too few for the
 * rotations of a fast skill. Once the jumper is chosen, the frames in between are read again during the flights only, at the clip's
 * own rate (the app's stride), on the jumper's box taken from the first reading: no detector, one person per frame. Pure functions:
 * the model part is in extractPoseTrack.ts. Measured with tools/reference/banc.py (issue #10).
 */

/**
 * The setting (`localStorage` `trampovision.flightReread`): `auto`, the default, rereads the flights with the engine that chooses
 * the jumper over the clip (`rtmpose-humanart`, measured on the bench in issue #10: 38.3 to 55.1 out of 100 for 8 % more
 * computing; issue #12). `off` turns it off; `on` asks it of every engine, but only the engines that choose the jumper over the
 * clip have flights to reread (extractPoseTrack.ts).
 */
export const FLIGHT_REREAD = ['auto', 'on', 'off'] as const;
export type FlightRereadSetting = (typeof FLIGHT_REREAD)[number];

/** Whether the flights are reread for this engine and setting. The other engines never reread (extractPoseTrack.ts). */
export function rereadsFlights(setting: FlightRereadSetting, engine: PoseEngineId | undefined): boolean {
  return setting === 'on' || (setting === 'auto' && engine === 'rtmpose-humanart');
}

/** Hips higher than the bed by this share of the jumper's height: in the air. Half of what makes a flight in tools/reference. */
const AIRBORNE_HEIGHTS = 0.15;
/** Half-width of the window over which the bed's level (the lowest the hips get, in the picture) is taken, in seconds. */
const BED_WINDOW_S = 1.5;
/**
 * Each flight window is widened by this much on both sides (seconds), at least by one sample of the first reading: the takeoff and
 * the landing are placed by a fit over 0.3 s on each side of the bed contact (refineBoundary, jumpCycles.ts), which needs frames
 * really read there, not the first reading's frames joined by straight lines. Factory issue #38.
 */
export const CONTACT_MARGIN_S = 0.3;
/** A box is guessed between two sightings at most this far apart (seconds); further, there is nobody to read. */
const BOX_GAP_S = 0.5;
/** The box read: a square around the person's box, this many times its larger side (a body that turns fills a square); the pose model pads it again (cropAround). */
const BOX_GROWTH = 1.15;

/** One sighting of the jumper on the first reading, in the picture (source pixels): its time and box. */
export interface Sighting {
  t: number;
  box: PersonBox;
}

const hipY = (s: Seen) => (s.points[23].y + s.points[24].y) / 2;
const height = (b: PersonBox) => b.y2 - b.y1;

function median(values: readonly number[]): number {
  const s = [...values].sort((a, b) => a - b);
  return s.length ? s[Math.floor(s.length / 2)] : 0;
}

/**
 * The time spans (seconds, sorted, disjoint) where the jumper is in the air: hips above the bed by `AIRBORNE_HEIGHTS` of the jumper's
 * height (median box height). `hips` are in the gym's places (camera move taken out); null where the jumper was not seen. Each span is
 * widened by `marginS` on both sides, and by one sample at least: takeoff and landing fall between two samples, and the bed contact
 * around them is read too (CONTACT_MARGIN_S).
 */
export function flightWindows(
  times: readonly number[],
  hips: readonly (number | null)[],
  boxHeights: readonly number[],
  marginS = CONTACT_MARGIN_S,
): [number, number][] {
  const size = median(boxHeights);
  if (!size || times.length < 2) return [];
  const step = (times[times.length - 1] - times[0]) / (times.length - 1);
  const air: boolean[] = times.map((t, i) => {
    const y = hips[i];
    if (y === null) return false;
    let bed = -Infinity;
    for (let k = 0; k < times.length; k++) {
      const yk = hips[k];
      if (yk !== null && Math.abs(times[k] - t) <= BED_WINDOW_S) bed = Math.max(bed, yk);
    }
    return bed - y > AIRBORNE_HEIGHTS * size;
  });
  const spans: [number, number][] = [];
  air.forEach((up, i) => {
    if (!up) return;
    const from = times[i] - Math.max(step, marginS);
    const to = times[i] + Math.max(step, marginS);
    const last = spans[spans.length - 1];
    if (last && from <= last[1]) last[1] = Math.max(last[1], to);
    else spans.push([from, to]);
  });
  return spans;
}

/** Whether `t` falls in one of the spans. */
export const inSpans = (spans: readonly [number, number][], t: number) => spans.some(([a, b]) => t >= a && t <= b);

/**
 * The reread's step in frames of the clip: the largest divisor of the first reading's step that is at most `step` (the clip's own
 * rate, 30 a second at most), so that every frame of the first reading falls on a frame of the reread and is kept between the
 * flights. A 50 fps clip read 10 times a second (every 5 frames) is reread every frame, not every 2.
 */
export function rereadStep(step: number, firstStep: number): number {
  for (let d = Math.min(step, firstStep); d > 1; d--) if (firstStep % d === 0) return d;
  return 1;
}

/**
 * The box to read the jumper in at time `t`: interpolated between the sightings just before and after (at most `BOX_GAP_S` apart),
 * made a square `BOX_GROWTH` times its larger side, kept inside the picture. Null when there is no sighting close enough on both sides.
 */
export function boxAt(sightings: readonly Sighting[], t: number, width: number, heightPx: number): PersonBox | null {
  const after = sightings.findIndex((s) => s.t >= t);
  if (after < 0) return null;
  const b = sightings[after];
  const a = b.t === t ? b : sightings[after - 1];
  if (!a || b.t - a.t > BOX_GAP_S) return null;
  const u = b.t === a.t ? 0 : (t - a.t) / (b.t - a.t);
  const mix = (p: number, q: number) => p + (q - p) * u;
  const cx = mix((a.box.x1 + a.box.x2) / 2, (b.box.x1 + b.box.x2) / 2);
  const cy = mix((a.box.y1 + a.box.y2) / 2, (b.box.y1 + b.box.y2) / 2);
  const side = BOX_GROWTH * Math.max(mix(a.box.x2 - a.box.x1, b.box.x2 - b.box.x1), mix(height(a.box), height(b.box)));
  const box = {
    x1: Math.max(0, cx - side / 2),
    y1: Math.max(0, cy - side / 2),
    x2: Math.min(width, cx + side / 2),
    y2: Math.min(heightPx, cy + side / 2),
  };
  return box.x2 > box.x1 && box.y2 > box.y1 ? box : null;
}

/** The jumper's sightings and hips from a track (frame index → what was seen in the gym's places), for the two functions above. */
export function jumperSeries(
  seen: ReadonlyMap<number, Seen>,
  original: ReadonlyMap<Seen, Seen>,
  times: readonly number[],
): { sightings: Sighting[]; hips: (number | null)[]; boxHeights: number[] } {
  const sightings: Sighting[] = [];
  const hips: (number | null)[] = times.map(() => null);
  const boxHeights: number[] = [];
  [...seen.keys()]
    .sort((a, b) => a - b)
    .forEach((i) => {
      const gym = seen.get(i)!;
      const picture = original.get(gym) ?? gym;
      sightings.push({ t: times[i], box: picture.box });
      hips[i] = hipY(gym);
      boxHeights.push(height(gym.box));
    });
  return { sightings, hips, boxHeights };
}

/**
 * A pose read again in a box is kept only if its hips are inside that box: the box is interpolated, and where the first reading
 * lost the jumper someone else (a coach, a spotter) may stand in it.
 */
export function hipsInBox(points: readonly Keypoint[], box: PersonBox): boolean {
  const x = (points[23].x + points[24].x) / 2;
  const y = (points[23].y + points[24].y) / 2;
  return x >= box.x1 && x <= box.x2 && y >= box.y1 && y <= box.y2;
}

/**
 * Between the flights the reread keeps only the first reading's frames, so the frames in between are empty. The analysis bridges
 * a gap of a set length in samples (`maxGapS` of stabilize.ts at the track's rate): at the reread's faster rate, a gap it bridged at
 * the first reading's rate would no longer be. Outside the flights, each run of empty frames between two read frames at most
 * `maxSpanS` apart is filled by a straight line between them, with the lower visibility of the two. Changes `frames` in place.
 */
export function bridgeOutsideFlights(
  times: readonly number[],
  frames: (Keypoint[] | null)[],
  inFlight: (t: number) => boolean,
  maxSpanS: number,
): void {
  let last = -1;
  for (let i = 0; i < frames.length; i++) {
    const b = frames[i];
    if (!b) continue;
    if (last >= 0 && i - last > 1 && times[i] - times[last] <= maxSpanS + 1e-9) {
      const a = frames[last]!;
      for (let j = last + 1; j < i; j++) {
        if (inFlight(times[j])) continue;
        const u = (times[j] - times[last]) / (times[i] - times[last]);
        frames[j] = a.map((p, k) => ({
          x: p.x + (b[k].x - p.x) * u,
          y: p.y + (b[k].y - p.y) * u,
          visibility: Math.min(p.visibility, b[k].visibility),
        }));
      }
    }
    last = i;
  }
}

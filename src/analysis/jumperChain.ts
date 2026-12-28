import { hipCentre, linkTracks, pickJumper, type PersonBox, type Seen, type Track } from './jumperTracks';

/**
 * The jumper as a chain of pieces, chosen over the whole clip at once (factory experiment `chaine-sauteur`).
 *
 * `linkTracks` links frame by frame, nearest first. In a wide competition shot a judge sits right behind the bed: each time the
 * athlete comes down in front of the judge, the athlete's track can take the judge's box and stay there, and `joinTrack`, which only
 * adds pieces where the track is empty, cannot take the flights that follow. Here:
 * 1. the people who stay at one place are set apart before linking (`stillPeople`) and linked among themselves, so that a track in
 *    motion cannot end on one of them;
 * 2. every track is cut where it starts or stops moving;
 * 3. the pieces are chained by dynamic programming: the chain with the most vertical travel, less a price for each change of track.
 * The chain replaces the first choice (`pickJumper`) only when it travels clearly more (`CHAIN_LEAD`).
 *
 * The constants were set on the bench's tuning videos, then `MOVING_SIZES` on the coaches' training notes: an athlete filmed from near
 * rises by less than their own size. Never on the judged videos. Pure functions.
 */

/** Someone is still at a place held, within `STILL_RADIUS` of their size, on `STILL_SHARE` of the frames of `STILL_S` seconds. */
const STILL_S = 6;
const STILL_RADIUS = 0.3;
const STILL_SHARE = 0.9;
/** The vertical range of the hips is taken over this many seconds on both sides of a frame... */
const TRAVEL_HALF_S = 0.6;
/** ...and a piece moves where that range is above this many sizes of the person. */
const MOVING_SIZES = 0.75;
/** What a frame without travel is worth (picture heights): a little, so that the jumper standing before the routine is kept. */
const STANDING_WORTH = 0.01;
/** Shortest track looked at (frames): a lone false detection is not a piece. */
const MIN_FRAMES = 3;
/** Longest time without the jumper inside a chain (seconds), and the dearest a change of track can cost (picture heights · frames). */
const CHAIN_GAP_S = 4;
const SWITCH_COST = 0.5;
/** Two pieces of the jumper may overlap this long (seconds): a track that loses them often goes on a little, on somebody else. */
const OVERLAP_S = 1;
/** A change of track goes to someone of about the same size, at most this many sizes away sideways: on the same trampoline. */
const SWITCH_MAX_SCALE = 3;
const SWITCH_MAX_SIDE = 2;
/** The chain must travel this many times more than the first choice to replace it. */
const CHAIN_LEAD = 1.25;

const size = (b: PersonBox) => Math.max(b.y2 - b.y1, b.x2 - b.x1, 1);
const median = (values: number[]) => values.sort((a, b) => a - b)[values.length >> 1];

/** The people of each frame who stay at one place of the gym for several seconds: judges, spotters, spectators, not a jumper in the air. */
export function stillPeople(frames: readonly (readonly Seen[])[], fps: number): Set<Seen>[] {
  const places = frames.map((people) => people.map((s) => ({ ...hipCentre(s), size: size(s.box) })));
  const half = Math.round((STILL_S / 2) * fps);
  const last = frames.length - 1;
  return frames.map((people, i) => {
    // The window keeps its length at both ends of the clip.
    const from = Math.max(0, Math.min(i - half, last - 2 * half));
    const to = Math.min(last, Math.max(i + half, 2 * half));
    return new Set(
      people.filter((_, k) => {
        const p = places[i][k];
        let held = 0;
        for (let j = from; j <= to; j++)
          if (places[j].some((q) => Math.hypot(q.x - p.x, q.y - p.y) < STILL_RADIUS * Math.min(p.size, q.size))) held++;
        return held >= STILL_SHARE * (to - from + 1);
      }),
    );
  });
}

/** The vertical range of the hips around each frame of a track (pixels), in the order of the frames. */
function travelAround(seen: readonly (readonly [number, Seen])[], fps: number): number[] {
  const half = Math.round(TRAVEL_HALF_S * fps);
  const y = seen.map(([, s]) => hipCentre(s).y);
  let from = 0;
  return seen.map(([i]) => {
    while (seen[from][0] < i - half) from++;
    let lo = Infinity;
    let hi = -Infinity;
    for (let k = from; k < seen.length && seen[k][0] <= i + half; k++) {
      lo = Math.min(lo, y[k]);
      hi = Math.max(hi, y[k]);
    }
    return hi - lo;
  });
}

const inOrder = (t: Track) => [...t.seen].sort((a, b) => a[0] - b[0]);

/** How much a track goes up and down, summed over its frames (picture heights). */
export const travel = (t: Track, height: number, fps: number) =>
  travelAround(inOrder(t), fps).reduce((sum, r) => sum + r / height, 0);

/** A part of a track that moves all along, or stands all along. */
interface Piece {
  track: number;
  seen: [number, Seen][];
  /** What each frame is worth. */
  worths: number[];
  /** The usual size of the person on this track: the last box before a loss is often a part of the body. */
  size: number;
}

const sum = (values: readonly number[]) => values.reduce((a, b) => a + b, 0);

function piecesOf(track: Track, index: number, height: number, fps: number): Piece[] {
  const seen = inOrder(track);
  if (seen.length < MIN_FRAMES) return [];
  const around = travelAround(seen, fps);
  const person = median(seen.map(([, s]) => size(s.box)));
  const pieces: Piece[] = [];
  let moved: boolean | null = null;
  seen.forEach((entry, n) => {
    const moves = around[n] > MOVING_SIZES * person;
    if (moves !== moved) pieces.push({ track: index, seen: [], worths: [], size: person });
    moved = moves;
    const piece = pieces[pieces.length - 1];
    piece.seen.push(entry);
    piece.worths.push(moves ? around[n] / height : STANDING_WORTH);
  });
  return pieces;
}

/** How many frames of piece `p` come before piece `q` starts. */
function framesBefore(p: Piece, q: Piece): number {
  let n = p.seen.length;
  while (n > 0 && p.seen[n - 1][0] >= q.seen[0][0]) n--;
  return n;
}

/**
 * What it costs to go from piece `p` to the start of piece `q`, where `p` is left if they overlap; null when they cannot be one person.
 */
function switchCost(p: Piece, q: Piece, fps: number): number | null {
  const kept = framesBefore(p, q);
  if (!kept || p.seen[p.seen.length - 1][0] - q.seen[0][0] > OVERLAP_S * fps) return null;
  const [end, a] = p.seen[kept - 1];
  const [start, b] = q.seen[0];
  const gap = (start - end) / fps;
  if (gap > CHAIN_GAP_S) return null;
  if (p.track === q.track) return 0;
  const sizes = [p.size, q.size];
  const small = Math.min(...sizes);
  if (Math.max(...sizes) > SWITCH_MAX_SCALE * small) return null;
  const side = Math.abs(a.box.x1 + a.box.x2 - b.box.x1 - b.box.x2) / 2 / small;
  const up = Math.abs(a.box.y1 + a.box.y2 - b.box.y1 - b.box.y2) / 2 / small;
  // The longer the gap, the further the person can be; a jumper goes further up and down than sideways.
  const reach = Math.min(6.4 * gap + 0.6, 3);
  if (side > Math.min(reach, SWITCH_MAX_SIDE) || up > 2 * reach) return null;
  return SWITCH_COST * (0.5 + side / SWITCH_MAX_SIDE) + sum(p.worths.slice(kept));
}

/** The chain of pieces of these tracks that travels the most, as one track; null without any piece. */
export function bestChain(tracks: readonly Track[], height: number, fps: number): Track | null {
  const pieces = tracks
    .flatMap((t, k) => piecesOf(t, k, height, fps))
    .sort((p, q) => p.seen[p.seen.length - 1][0] - q.seen[q.seen.length - 1][0]);
  if (!pieces.length) return null;
  const best = pieces.map((p) => sum(p.worths));
  const own = [...best];
  const before = pieces.map(() => -1);
  pieces.forEach((q, j) => {
    for (let i = 0; i < j; i++) {
      const cost = switchCost(pieces[i], q, fps);
      if (cost !== null && best[i] + own[j] - cost > best[j]) {
        best[j] = best[i] + own[j] - cost;
        before[j] = i;
      }
    }
  });
  const chain: Piece[] = [];
  for (let j = best.indexOf(Math.max(...best)); j >= 0; j = before[j]) chain.unshift(pieces[j]);
  const seen = chain.flatMap((p, k) =>
    k + 1 < chain.length ? p.seen.slice(0, framesBefore(p, chain[k + 1])) : p.seen,
  );
  return { id: tracks[chain[0].track].id, seen: new Map(seen) };
}

/**
 * The jumper of the clip: the first choice among `tracks` (`pickJumper`), or the best chain when it travels clearly more. `frames` and
 * `tracks` are in the gym's places (`inGym`), `tracks` those of `linkTracks`, with the same `sizeRange`.
 */
export function chooseJumper(
  frames: readonly (readonly Seen[])[],
  tracks: readonly Track[],
  height: number,
  fps: number,
  sizeRange = Infinity,
): Track | null {
  const first = pickJumper(tracks, null, height, fps);
  const still = stillPeople(frames, fps);
  const apart = (kept: boolean) => frames.map((people, i) => people.filter((s) => still[i].has(s) === kept));
  const chain = bestChain(
    [...linkTracks(apart(false), fps, sizeRange), ...linkTracks(apart(true), fps, sizeRange)],
    height,
    fps,
  );
  if (!chain || !first) return first;
  return travel(chain, height, fps) > CHAIN_LEAD * travel(first, height, fps) ? chain : first;
}

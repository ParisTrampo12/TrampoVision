import type { Keypoint } from '../pose/types';

/**
 * Choosing the jumper over the whole clip, from everyone the detector found (the ONNX engine with tracks, see engines.ts): the people
 * are linked frame to frame into tracks, the tracks cut by a blur are joined, and the jumper is the track whose hips travel the most
 * up and down once the camera's own move is taken out. "Touch the athlete" picks the track of the person touched instead.
 *
 * A port of tools/reference/analyse.py (`suivre`, `joindre`, `choisir_sauteur`, `choisir_par_toucher`), where it was measured on
 * the local test videos against a strong reference. Its thresholds were set at 8 analyzed frames a second; here they are times, so
 * that they hold at the app's rate. Pure functions: the model part is in extractPoseTrack.ts.
 */

/** A box in source pixels. */
export interface PersonBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

/** One person on one frame: the detector's box and the pose model's points (MediaPipe topology), both in source pixels. */
export interface Seen {
  box: PersonBox;
  points: Keypoint[];
}

/** One person followed from frame to frame: frame index → what was seen there. */
export interface Track {
  id: number;
  seen: Map<number, Seen>;
}

/** MediaPipe's hips. */
const HIPS = [23, 24] as const;
/** The rate the thresholds were measured at (tools/reference, `--rate 8`): a "step" below is 1/8 s. */
const REFERENCE_HZ = 8;

/** The thresholds, in steps of the reference rate. */
const LINK_GAP_STEPS = 8;
const JOIN_GAP_STEPS = 20;
const JOIN_MIN_STEPS = 3;
const SCORE_MIN_STEPS = 5;
/**
 * A piece may share this many steps with the jumper's track and still be joined, where the two are one person (`SAME_PERSON` sizes
 * apart): the detector sometimes boxes one athlete twice for a frame, and the second box starts a track of its own.
 */
const JOIN_OVERLAP_STEPS = 1;
const SAME_PERSON = 0.5;
/** A second athlete (synchro) is seen at the same time as the first on at least this share of their frames. */
const TOGETHER = 0.5;
/** Tracks tried with their pieces joined, the best first by their own score. */
const CANDIDATES = 15;

const steps = (frames: number, fps: number) => (frames * REFERENCE_HZ) / fps;
const framesOf = (s: number, fps: number) => Math.max(1, Math.round((s * fps) / REFERENCE_HZ));

const centre = (b: PersonBox) => ({ x: (b.x1 + b.x2) / 2, y: (b.y1 + b.y2) / 2 });
const size = (b: PersonBox) => Math.max(b.y2 - b.y1, b.x2 - b.x1, 1);

/**
 * Distance of the centres over the smaller of the two sizes: over the larger, a coach in the foreground would be "near" anyone. The
 * price is a track cut when the jumper tucks fast, which `joinTrack` mends.
 */
export function relativeDistance(a: Seen, b: Seen): number {
  const ca = centre(a.box);
  const cb = centre(b.box);
  return Math.hypot(ca.x - cb.x, ca.y - cb.y) / Math.min(size(a.box), size(b.box));
}

/** The distance allowed (in sizes) between two sightings of one person `gap` steps apart: the longer, the more (a somersault is fast). */
const linkTolerance = (gap: number) => 0.8 * gap + 0.6;
const joinTolerance = (gap: number) => Math.min(linkTolerance(gap), 3);

/**
 * Links the people from frame to frame, nearest first, a person boxed twice taken once (`dropDoubles`). A track that found no one for longer than about a second is closed. Greedy:
 * enough for a handful of people.
 */
export function linkTracks(frames: readonly (readonly Seen[])[], fps: number): Track[] {
  const maxGap = framesOf(LINK_GAP_STEPS, fps);
  const tracks: Track[] = [];
  let open: { track: Track; last: number }[] = [];
  frames.forEach((found, i) => {
    const people = dropDoubles(found);
    open = open.filter((o) => i - o.last <= maxGap);
    const pairs: [number, number, number][] = [];
    open.forEach((o, a) => {
      const prev = o.track.seen.get(o.last)!;
      people.forEach((person, b) => {
        // Compared with what the gap allows, so that a track seen on the frame before wins over one lost a while ago at the same
        // place: with the plain distance, two tracks of one person (a box doubled for a frame) take it in turns and both break.
        const d = relativeDistance(prev, person);
        if (d < linkTolerance(steps(i - o.last, fps))) pairs.push([d, a, b]);
      });
    });
    pairs.sort((p, q) => p[0] - q[0]);
    const takenA = new Set<number>();
    const takenB = new Set<number>();
    for (const [, a, b] of pairs) {
      if (takenA.has(a) || takenB.has(b)) continue;
      open[a].track.seen.set(i, people[b]);
      open[a].last = i;
      takenA.add(a);
      takenB.add(b);
    }
    people.forEach((person, b) => {
      if (takenB.has(b)) return;
      const track: Track = { id: tracks.length, seen: new Map([[i, person]]) };
      tracks.push(track);
      open.push({ track, last: i });
    });
  });
  return tracks;
}

/** The middle of the hips (pixels). */
export function hipCentre(s: Seen): { x: number; y: number } {
  const [l, r] = HIPS.map((k) => s.points[k]);
  return { x: (l.x + r.x) / 2, y: (l.y + r.y) / 2 };
}

function percentile(sorted: readonly number[], q: number): number {
  const at = (sorted.length - 1) * q;
  const lo = Math.floor(at);
  const hi = Math.ceil(at);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (at - lo);
}

/**
 * The jumper goes up and down: the vertical travel of the hips (in picture heights, the camera's move taken out by `cameraY`) times
 * the number of frames they are seen. In picture heights and not box sizes: over its box, the shake of the points of a tiny spectator
 * at the back weighs as much as a jump.
 */
export function jumperScore(track: Track, cameraY: readonly number[] | null, height: number, fps: number): number {
  if (track.seen.size < framesOf(SCORE_MIN_STEPS, fps)) return 0;
  const y = [...track.seen].map(([i, s]) => hipCentre(s).y - (cameraY?.[i] ?? 0)).sort((a, b) => a - b);
  return ((percentile(y, 0.95) - percentile(y, 0.05)) / height) * track.seen.size;
}

/**
 * The jumper's track with the pieces joined to it that carry it on where the detector lost them (a blur): no overlap in time (but for
 * a frame or so where both boxes are the same person), within a few seconds, near where they were lost or found, and long enough (a
 * lone false detection is not joined). Nearest first.
 */
export function joinTrack(jumper: Track, others: readonly Track[], fps: number): Track {
  const joined: Track = { id: jumper.id, seen: new Map(jumper.seen) };
  const maxGap = framesOf(JOIN_GAP_STEPS, fps);
  const minLength = framesOf(JOIN_MIN_STEPS, fps);
  const maxOverlap = framesOf(JOIN_OVERLAP_STEPS, fps);
  let left = others.filter((t) => t.seen.size >= minLength);
  for (;;) {
    let best: { track: Track; piece: number[] } | null = null;
    let bestD = Infinity;
    const mine = [...joined.seen.keys()];
    for (const t of left) {
      const shared = [...t.seen.keys()].filter((i) => joined.seen.has(i));
      if (shared.length > maxOverlap) continue;
      if (shared.some((i) => relativeDistance(joined.seen.get(i)!, t.seen.get(i)!) > SAME_PERSON)) continue;
      const piece = [...t.seen.keys()].filter((i) => !joined.seen.has(i));
      if (piece.length < minLength) continue;
      const a = Math.min(...piece);
      const b = Math.max(...piece);
      // It must fit in a gap of the jumper's, or carry it on, without overlapping.
      if (mine.some((i) => i >= a && i <= b)) continue;
      const before = mine.filter((i) => i < a);
      const after = mine.filter((i) => i > b);
      const ends: [number, number][] = [];
      if (before.length) {
        const i = Math.max(...before);
        ends.push([a - i, relativeDistance(joined.seen.get(i)!, t.seen.get(a)!)]);
      }
      if (after.length) {
        const i = Math.min(...after);
        ends.push([i - b, relativeDistance(t.seen.get(b)!, joined.seen.get(i)!)]);
      }
      for (const [gap, d] of ends) {
        const tol = joinTolerance(steps(gap, fps));
        if (gap <= maxGap && d < tol && d / tol < bestD) {
          best = { track: t, piece };
          bestD = d / tol;
        }
      }
    }
    if (!best) return joined;
    for (const i of best.piece) joined.seen.set(i, best.track.seen.get(i)!);
    const taken = best.track;
    left = left.filter((t) => t !== taken);
  }
}

/**
 * The jumper's track, its pieces joined, or null. The pieces are joined before comparing: a blurred jumper whose track breaks at every
 * somersault would otherwise lose to a coach followed in one piece.
 */
export function pickJumper(
  tracks: readonly Track[],
  cameraY: readonly number[] | null,
  height: number,
  fps: number,
): Track | null {
  const score = (t: Track) => jumperScore(t, cameraY, height, fps);
  const ranked = tracks
    .map((t) => ({ t, s: score(t) }))
    .filter((r) => r.s > 0)
    .sort((a, b) => b.s - a.s)
    .slice(0, CANDIDATES);
  let best: Track | null = null;
  let bestScore = 0;
  for (const { t } of ranked) {
    const joined = joinTrack(
      t,
      tracks.filter((o) => o !== t),
      fps,
    );
    const s = score(joined);
    if (s > bestScore) {
      best = joined;
      bestScore = s;
    }
  }
  return best && dropStillStretches(best, tracks, fps);
}

/** A stretch of the jumper's track where the hips stay within this share of the box's size, this long at least, is someone still. */
const STILL_BAND = 0.15;
const STILL_MIN_S = 1.5;
/** What replaces it must go up and down this much (in sizes of the still person's box)... */
const STILL_REPLACED_TRAVEL = 1;
/** ...on the same trampoline: within this many sizes, sideways, of where the still person is. */
const STILL_SAME_PLACE = 1.5;

/**
 * The jumper's track with the stretches where it stood still on someone else (factory experiment piste-immobile). In wide
 * competition shots a judge sits right behind the bed: at a bed contact the athlete's box covers theirs, the track of the athlete
 * goes on with the judge, and as the judge is followed in one piece for seconds, the track that wins (vertical travel times frames
 * seen) is the athlete's first jumps glued to a judge who does not move. The athlete's next flights are then pieces of their own,
 * which `joinTrack` cannot join, as the judge already fills those frames.
 *
 * A stretch where the hips stay within `STILL_BAND` of the box's size for `STILL_MIN_S` at least is taken out and the track joined
 * again. The new track is kept only if what fills the stretch goes up and down (`STILL_REPLACED_TRAVEL` sizes at least) on the
 * same trampoline (`STILL_SAME_PLACE`): an athlete standing still before or after the routine, with no one jumping there, stays.
 */
export function dropStillStretches(jumper: Track, tracks: readonly Track[], fps: number): Track {
  const minFrames = Math.max(2, Math.round(STILL_MIN_S * fps));
  let current = jumper;
  const frames = [...current.seen.keys()].sort((a, b) => a - b);
  // The still stretches, found greedily from their first frame.
  const stretches: number[][] = [];
  for (let k = 0; k < frames.length;) {
    const run = [frames[k]];
    const first = hipCentre(current.seen.get(frames[k])!);
    let x0 = first.x;
    let x1 = first.x;
    let y0 = first.y;
    let y1 = first.y;
    let j = k + 1;
    for (; j < frames.length; j++) {
      const p = hipCentre(current.seen.get(frames[j])!);
      const nx0 = Math.min(x0, p.x);
      const nx1 = Math.max(x1, p.x);
      const ny0 = Math.min(y0, p.y);
      const ny1 = Math.max(y1, p.y);
      const band = STILL_BAND * median(run.map((i) => size(current.seen.get(i)!.box)));
      if (nx1 - nx0 > band || ny1 - ny0 > band) break;
      [x0, x1, y0, y1] = [nx0, nx1, ny0, ny1];
      run.push(frames[j]);
    }
    if (run[run.length - 1] - run[0] + 1 >= minFrames) stretches.push(run);
    k = j;
  }
  for (const run of stretches) {
    const a = run[0];
    const b = run[run.length - 1];
    const still = run.map((i) => current.seen.get(i)!);
    const place = median(still.map((s) => hipCentre(s).x));
    const sizeOf = median(still.map((s) => size(s.box)));
    const without: Track = { id: current.id, seen: new Map([...current.seen].filter(([i]) => i < a || i > b)) };
    // Not the still person again: none of the tracks they were seen in.
    const stillSeen = new Set(still);
    const others = tracks.filter((t) => ![...t.seen.values()].some((s) => stillSeen.has(s)));
    const joined = joinTrack(without, others, fps);
    const filling = [...joined.seen].filter(([i]) => i >= a && i <= b).map(([, s]) => hipCentre(s));
    if (!filling.length || filling.some((p) => Math.abs(p.x - place) > STILL_SAME_PLACE * sizeOf)) continue;
    const ys = filling.map((p) => p.y);
    if (Math.max(...ys) - Math.min(...ys) < STILL_REPLACED_TRAVEL * sizeOf) continue;
    current = joined;
  }
  return current;
}

function median(values: readonly number[]): number {
  const sorted = [...values].sort((p, q) => p - q);
  return sorted.length ? percentile(sorted, 0.5) : NaN;
}

/**
 * `count` jumpers (synchro), best first: each is picked among the tracks the ones before did not use, so a person is never given to
 * two jumpers. A further jumper must be seen at the same time as the first one (`TOGETHER`): a piece of the first jumper that could
 * not be joined is seen when the first is not, and is no second athlete.
 */
export function pickJumpers(
  tracks: readonly Track[],
  cameraY: readonly number[] | null,
  height: number,
  fps: number,
  count: number,
): Track[] {
  const picked: Track[] = [];
  let left = [...tracks];
  while (picked.length < count) {
    const jumper = pickJumper(left, cameraY, height, fps);
    if (!jumper) break;
    if (picked.length) {
      const together = [...jumper.seen.keys()].filter((i) => picked[0].seen.has(i)).length;
      if (together < TOGETHER * jumper.seen.size) break;
    }
    picked.push(jumper);
    const used = new Set([...jumper.seen.values()]);
    left = left.filter((t) => ![...t.seen.values()].some((s) => used.has(s)));
  }
  return picked;
}

/**
 * The track of the person touched on frame `frame` ("touch the athlete"): the one whose box holds the point, the smallest when
 * several do, else the nearest within one of its sizes; with the pieces that carry it on. Null when no one is there.
 */
export function pickByTouch(
  tracks: readonly Track[],
  frame: number,
  point: { x: number; y: number },
  fps: number,
): Track | null {
  const there = tracks.filter((t) => t.seen.has(frame));
  if (!there.length) return null;
  const box = (t: Track) => t.seen.get(frame)!.box;
  const inside = there.filter((t) => {
    const b = box(t);
    return point.x >= b.x1 && point.x <= b.x2 && point.y >= b.y1 && point.y <= b.y2;
  });
  let chosen: Track;
  if (inside.length) {
    chosen = inside.reduce((a, b) => (size(box(b)) < size(box(a)) ? b : a));
  } else {
    const dist = (t: Track) => Math.hypot(centre(box(t)).x - point.x, centre(box(t)).y - point.y);
    chosen = there.reduce((a, b) => (dist(b) < dist(a) ? b : a));
    if (dist(chosen) > size(box(chosen))) return null;
  }
  return joinTrack(
    chosen,
    tracks.filter((t) => t !== chosen),
    fps,
  );
}

/**
 * The camera's cumulative move without its outlying steps: a step of more than `maxStep` pixels between two frames (a blurred
 * background, or the bed taken for it) is an estimation error, counted as none.
 */
export function smoothCamera(camera: readonly { x: number; y: number }[], maxStep: number): { x: number; y: number }[] {
  const out = camera.length ? [{ ...camera[0] }] : [];
  for (let i = 1; i < camera.length; i++) {
    let dx = camera[i].x - camera[i - 1].x;
    let dy = camera[i].y - camera[i - 1].y;
    if (Math.hypot(dx, dy) > maxStep) dx = dy = 0;
    out.push({ x: out[i - 1].x + dx, y: out[i - 1].y + dy });
  }
  return out;
}

/** The people of every frame moved back by the camera's move: places in the gym, where linking does not take a pan for people moving. */
export function inGym(frames: readonly (readonly Seen[])[], camera: readonly { x: number; y: number }[]): Seen[][] {
  return frames.map((people, i) => {
    const { x: dx, y: dy } = camera[i] ?? { x: 0, y: 0 };
    return people.map((p) => ({
      box: { x1: p.box.x1 - dx, y1: p.box.y1 - dy, x2: p.box.x2 - dx, y2: p.box.y2 - dy },
      points: p.points.map((k) => ({ ...k, x: k.x - dx, y: k.y - dy })),
    }));
  });
}

/** Two boxes of one frame that overlap this much (intersection over the smaller) are taken as one person boxed twice. */
const DOUBLE_BOX = 0.7;

/**
 * The people of one frame without the second boxes of a person the detector boxed twice (the first kept: the detector gives the best
 * first). A second box would start a track of its own, which then takes the person in turns with the right one, and both break.
 */
export function dropDoubles(people: readonly Seen[]): Seen[] {
  const kept: Seen[] = [];
  for (const p of people) {
    const area = (b: PersonBox) => Math.max(0, b.x2 - b.x1) * Math.max(0, b.y2 - b.y1);
    const double = kept.some((k) => {
      const w = Math.min(k.box.x2, p.box.x2) - Math.max(k.box.x1, p.box.x1);
      const h = Math.min(k.box.y2, p.box.y2) - Math.max(k.box.y1, p.box.y1);
      return w > 0 && h > 0 && (w * h) / Math.max(1, Math.min(area(k.box), area(p.box))) > DOUBLE_BOX;
    });
    if (!double) kept.push(p);
  }
  return kept;
}

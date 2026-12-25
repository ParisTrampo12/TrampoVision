import type { Keypoint } from '../pose/types';
import { LANDMARK_COUNT } from '../pose/landmarks';
import { HALPE26, toLandmarks } from '../pose/onnx/keypointMaps';
import { CameraMotion } from '../motion/camera';
import { DEFAULT_MOTION_CONFIG } from '../motion/config';
import { chooseJumper } from './jumperChain';
import { DEFAULT_STABILIZE_OPTIONS } from './stabilize';
import {
  boxAt,
  bridgeOutsideFlights,
  flightWindows,
  hipsInBox,
  inSpans,
  jumperSeries,
  rereadStep,
} from './flightReread';
import { inGym, linkTracks, smoothCamera, type PersonBox, type Seen } from './jumperTracks';
import { analysisStride } from './stride';
import type { PoseTrack } from './types';

/**
 * The part of the native chain (tools/nommage/amont.py, issue #54) that is not a model: the same functions as the app's, on what the
 * Python side reads. Differences with `extractPoseTrack.ts`, all to spend less: the jumper is chosen on the boxes alone (their middles
 * stand for the hips), so that the pose model reads one person a frame, and only that one; there is one athlete. Pure functions.
 */

export interface Clip {
  width: number;
  height: number;
  /** Frames per second and number of frames of the clip, on a regular grid. */
  fps: number;
  count: number;
}

/** The detector's rate, as in the app (`TRACKS_FPS`). */
const DETECTOR_FPS = 10;
const CAMERA_MAX_STEP = 0.15;
/** Width of the gray pictures the camera's move is measured on. */
export const GRAY_WIDTH = 160;

/** Every how many frames the detector and the pose model look at the clip. */
export function stridesOf(fps: number): { first: number; fine: number } {
  const first = analysisStride(fps, DETECTOR_FPS);
  return { first, fine: rereadStep(analysisStride(fps), first) };
}

const middle = (b: PersonBox): Keypoint[] =>
  Array.from({ length: LANDMARK_COUNT }, () => ({ x: (b.x1 + b.x2) / 2, y: (b.y1 + b.y2) / 2, visibility: 1 }));

/** The camera's cumulative move at each picture, measured on what is not a person. `grays`: the pictures one after the other, 0 to 1. */
export function cameraPath(
  grays: Float32Array,
  size: { width: number; height: number },
  boxes: readonly (readonly PersonBox[])[],
  clip: Clip,
): { x: number; y: number }[] {
  const { width, height } = size;
  const scale = clip.width / width;
  const motion = new CameraMotion(width, height, DEFAULT_MOTION_CONFIG);
  const mask = new Float32Array(width * height);
  const at = { x: 0, y: 0 };
  const path = boxes.map((here, i) => {
    mask.fill(0);
    for (const box of [...(boxes[i - 1] ?? []), ...here]) {
      const x1 = Math.max(0, Math.floor(box.x1 / scale) - 1);
      const x2 = Math.min(width - 1, Math.ceil(box.x2 / scale) + 1);
      const y1 = Math.max(0, Math.floor(box.y1 / scale) - 1);
      const y2 = Math.min(height - 1, Math.ceil(box.y2 / scale) + 1);
      for (let y = y1; y <= y2; y++) mask.fill(1, y * width + x1, y * width + x2 + 1);
    }
    const step = motion.step(grays.subarray(i * width * height, (i + 1) * width * height), mask);
    if (step?.ok) {
      at.x += step.dx * scale;
      at.y += step.dy * scale;
    }
    return { ...at };
  });
  return smoothCamera(path, CAMERA_MAX_STEP * clip.height);
}

/** A frame to read (on the clip's grid) and the box the athlete is in; `guessed`: between two sightings, somebody else may be there. */
export interface PoseJob {
  frame: number;
  box: PersonBox;
  guessed: boolean;
}

export interface Plan {
  jobs: PoseJob[];
  /** The flights, seconds. */
  spans: [number, number][];
}

/** Around a picture where the jumper is lost, the pictures left out are read this far on both sides, in pictures. */
const LOST_REACH = 2;

/** The people of the pictures that were read, linked, and the jumper among them. */
function follow(
  clip: Clip,
  boxes: readonly (readonly PersonBox[])[],
  camera: readonly { x: number; y: number }[],
  fps: number,
) {
  const people: Seen[][] = boxes.map((list) => list.map((box) => ({ box, points: middle(box) })));
  const gym = inGym(people, camera);
  const original = new Map<Seen, Seen>();
  gym.forEach((list, i) => list.forEach((p, k) => original.set(p, people[i][k])));
  const links = linkTracks(gym, fps);
  return { original, links, jumper: chooseJumper(gym, links, clip.height, fps) };
}

const halfway = (a: PersonBox, b: PersonBox): PersonBox => ({
  x1: (a.x1 + b.x1) / 2,
  y1: (a.y1 + b.y1) / 2,
  x2: (a.x2 + b.x2) / 2,
  y2: (a.y2 + b.y2) / 2,
});

/**
 * The detector reads every other picture first. `boxes[i]` is null for a picture it left out: its people are put halfway between the two
 * pictures around it, each on their own track (a jumper leaves the straight line by 7 cm at most over a quarter of a second). `look`: the
 * pictures left out that it must read after all, where the jumper is lost, or all of them when nobody jumps.
 */
export function betweenPictures(
  clip: Clip,
  boxes: readonly (readonly PersonBox[] | null)[],
  camera: readonly { x: number; y: number }[],
): { look: number[]; filled: PersonBox[][] } {
  const fps = clip.fps / stridesOf(clip.fps).first;
  const even = boxes.filter((_, i) => i % 2 === 0).map((list) => list ?? []);
  const { original, links, jumper } = follow(
    clip,
    even,
    camera.filter((_, i) => i % 2 === 0),
    fps / 2,
  );
  const filled = boxes.map((list) => [...(list ?? [])]);
  for (const { seen } of links)
    for (const [i, a] of seen) {
      const b = seen.get(i + 1);
      if (b && 2 * i + 1 < boxes.length && !boxes[2 * i + 1])
        filled[2 * i + 1].push(halfway(original.get(a)!.box, original.get(b)!.box));
    }
  const left = boxes.flatMap((list, i) => (list ? [] : [i]));
  if (!jumper) return { look: left, filled };
  const lost = even.flatMap((_, i) => (jumper.seen.has(i) ? [] : [2 * i]));
  return { look: left.filter((i) => lost.some((k) => Math.abs(k - i) <= LOST_REACH)), filled };
}

/** Who jumps, from the boxes of every picture the detector saw, and the frames where the pose model has to read them. */
export function planOf(
  clip: Clip,
  boxes: readonly (readonly PersonBox[])[],
  camera: readonly { x: number; y: number }[],
): Plan {
  const { first, fine } = stridesOf(clip.fps);
  const fps = clip.fps / first;
  const times = boxes.map((_, i) => (i * first) / clip.fps);
  const { original, jumper } = follow(clip, boxes, camera, fps);
  if (!jumper) return { jobs: [], spans: [] };
  const { sightings, hips, boxHeights } = jumperSeries(jumper.seen, original, times);
  const spans = flightWindows(times, hips, boxHeights);
  const jobs: PoseJob[] = [];
  for (let frame = 0; frame < clip.count; frame += fine) {
    const seen = frame % first === 0 ? jumper.seen.get(frame / first) : undefined;
    if (seen) {
      jobs.push({ frame, box: original.get(seen)!.box, guessed: false });
      continue;
    }
    const t = frame / clip.fps;
    const box = inSpans(spans, t) ? boxAt(sightings, t, clip.width, clip.height) : null;
    if (box) jobs.push({ frame, box, guessed: true });
  }
  return { jobs, spans };
}

/** The athlete's track, from the plan and the 26 points (x, y, score) read for each of its frames. */
export function trackOf(clip: Clip, plan: Plan, poses: readonly (readonly number[][])[], backend: string): PoseTrack {
  const { first, fine } = stridesOf(clip.fps);
  const times = Array.from({ length: Math.ceil(clip.count / fine) }, (_, i) => (i * fine) / clip.fps);
  const frames: (Keypoint[] | null)[] = times.map(() => null);
  plan.jobs.forEach(({ frame, box, guessed }, i) => {
    const points = toLandmarks(
      poses[i].map(([x, y, score]) => ({ x, y, score })),
      HALPE26,
    );
    if (!guessed || hipsInBox(points, box)) frames[frame / fine] = points;
  });
  // Between the flights, the gaps the analysis bridges at the detector's rate stay bridged at the finer one, as in the app.
  const step = first / clip.fps;
  const longest = (Math.max(1, Math.round(DEFAULT_STABILIZE_OPTIONS.maxGapS / step)) + 1) * step;
  bridgeOutsideFlights(times, frames, (t) => inSpans(plan.spans, t), longest);
  return {
    width: clip.width,
    height: clip.height,
    fps: clip.fps / fine,
    sourceFps: clip.fps,
    times,
    frames,
    world: times.map(() => null),
    backend,
  };
}

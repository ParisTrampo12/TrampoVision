import { t } from '../i18n/core';
import { CameraMotion } from '../motion/camera';
import { DEFAULT_MOTION_CONFIG } from '../motion/config';
import { grayFromRgba, workSize } from '../motion/pixels';
import { trunkAngle, UprightTracker } from '../motion/upright';
import { estimatorFactory, picksByTracks } from '../pose/engines';
import type { BoxPoseEstimator } from '../pose/onnx/OnnxPoseEstimator';
import { bodySignature, createPixelReader } from '../pose/appearance';
import { MultiAthleteTracker } from '../pose/selectAthlete';
import type { EstimatorOptions, Keypoint, PoseEstimator, PoseEstimatorFactory, WorldPoint } from '../pose/types';
import { disposeVideo, frameSeekTime, loadVideo, seekTo } from '../video/frames';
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
import { startStepTimes, timeStep, type StepTimes } from './stepTimes';
import { analysisStride } from './stride';
import {
  inGym,
  linkTracks,
  pickByTouch,
  pickJumpers,
  smoothCamera,
  type PersonBox,
  type Seen,
  type Track,
} from './jumperTracks';
import type { PoseTrack } from './types';

/** People detected per frame, at least: the tracker needs to see the others to ignore them. */
const MIN_POSES = 4;
/** People the model looks for on top of the athletes: the ones to ignore. */
const EXTRA_POSES = 2;
/** Athletes followed when the number is left to the app (`numPoses` 0): the ones that do not jump are dropped afterwards. */
export const AUTO_ATHLETES = 3;
/**
 * People looked at per frame when the jumper is chosen over the clip (`picksByTracks`), the detector's best first: everyone who can be
 * on a gym's video, and a competition broadcast (issue #15). There the judges, the photographers and the spectators in the stands come
 * to 10 to 27 boxes a frame, and the jumper, small and blurred in the air, scores below them: with 8, he was left out on up to a
 * quarter of the frames, his track broke and a spectator's won (Trampoline-AQA tuning videos). A video with fewer people costs no more.
 */
const TRACK_PEOPLE = 16;
/**
 * Frames analyzed per second at most when the jumper is chosen over the clip: about the rate it was measured at (tools/reference,
 * 8 a second), and a phone film at 60 fps is read six times faster than frame by frame.
 */
const TRACKS_FPS = 10;
/** Width of the gray picture the camera's move is measured on, and how many times bigger it is read before being averaged down. */
const CAMERA_WIDTH = 160;
const CAMERA_SUPERSAMPLE = 2;
/** A camera step larger than this share of the picture's height between two analyzed frames is an estimation error (jumperTracks). */
const CAMERA_MAX_STEP = 0.15;

export interface ExtractOptions extends EstimatorOptions {
  // `numPoses` is the number of athletes to follow, each with a track of their own; 0 = up to `AUTO_ATHLETES`, to be sorted out later.
  sourceFps: number;
  /** Analyze every Nth frame (1 = every frame). */
  stride: number;
  signal?: AbortSignal;
  onProgress?: (done: number, total: number) => void;
  onBackend?: (description: string) => void;
  createEstimator?: PoseEstimatorFactory;
  /** With an engine that chooses the jumper over the clip: everyone it followed, for "touch the athlete" (`touchedTrack`). */
  onChoice?: (choice: TrackChoice) => void;
  /**
   * Experimental (issue #10): with an engine that chooses the jumper over the clip, read the chosen jumper again during the flights at
   * the clip's own rate (`stride`), on its box from the first reading, without the detector (flightReread.ts).
   */
  flightReread?: boolean;
}

/** Everyone followed over the clip by an engine that `picksByTracks`, in the gym's places, and what it takes to make a track of one. */
export interface TrackChoice {
  tracks: Track[];
  /** The camera's cumulative move at each analyzed frame (source pixels). */
  camera: { x: number; y: number }[];
  /** A person in the gym's places → the same person in the picture. */
  original: Map<Seen, Seen>;
  times: number[];
  width: number;
  height: number;
  fps: number;
  sourceFps: number;
  backend: string;
}

function toPoseTrack(choice: TrackChoice, jumper: Track): PoseTrack {
  return {
    width: choice.width,
    height: choice.height,
    fps: choice.fps,
    sourceFps: choice.sourceFps,
    times: choice.times,
    frames: choice.times.map((_, i) => {
      const seen = jumper.seen.get(i);
      return seen ? choice.original.get(seen)!.points : null;
    }),
    world: choice.times.map(() => null),
    backend: choice.backend,
  };
}

/**
 * "Touch the athlete": the track of the person touched at `time` (seconds) on `point` (source pixels), with the pieces that carry it
 * on; null when nobody is there.
 */
export function touchedTrack(choice: TrackChoice, time: number, point: { x: number; y: number }): PoseTrack | null {
  if (!choice.times.length) return null;
  let frame = 0;
  choice.times.forEach((t, i) => {
    if (Math.abs(t - time) < Math.abs(choice.times[frame] - time)) frame = i;
  });
  const cam = choice.camera[frame] ?? { x: 0, y: 0 };
  const jumper = pickByTouch(choice.tracks, frame, { x: point.x - cam.x, y: point.y - cam.y }, choice.fps);
  return jumper ? toPoseTrack(choice, jumper) : null;
}

/**
 * Stage 1: walk through the video frame by frame (seek → detect) on a hidden <video> element and
 * collect the athlete's landmarks in pixel coordinates. Nothing leaves the browser.
 * Seeking (instead of real-time playback) makes the result independent of machine speed.
 */
export async function extractPoseTrack(url: string, opts: ExtractOptions): Promise<PoseTrack> {
  return (await extractPoseTracks(url, opts))[0];
}

/** Same as `extractPoseTrack`, for `opts.numPoses` athletes: one track each, in a stable order (leftmost in the first frame first). */
export async function extractPoseTracks(url: string, opts: ExtractOptions): Promise<PoseTrack[]> {
  const video = await loadVideo(url);
  try {
    return await extractFromVideo(video, opts);
  } finally {
    disposeVideo(video);
  }
}

async function extractFromVideo(video: HTMLVideoElement, opts: ExtractOptions): Promise<PoseTrack[]> {
  const { videoWidth: width, videoHeight: height, duration } = video;
  if (!width || !height || !Number.isFinite(duration)) throw new Error(t('err.dimensions'));

  const athletes = opts.numPoses > 0 ? Math.floor(opts.numPoses) : AUTO_ATHLETES;
  // Always look for more people than the athletes: with a single pose the model picks who to follow by itself and can swap
  // to somebody in the foreground. Seeing everyone lets the tracker keep the people it locked on.
  const steps = startStepTimes();
  const estimator = await timeStep(steps, 'modele_s', () =>
    (opts.createEstimator ?? estimatorFactory(opts.engine))({
      ...opts,
      numPoses: Math.max(athletes + EXTRA_POSES, MIN_POSES),
    }),
  );
  const { backend } = estimator;
  opts.onBackend?.(
    `${backend.engine} · ${backend.delegate}${backend.fallbackReason ? ' (GPU failed, using CPU)' : ''}`,
  );

  try {
    const total = Math.max(1, Math.floor((duration * opts.sourceFps) / opts.stride));
    // The model is ready: the busy screen moves on from loading it to counting frames.
    opts.onProgress?.(0, total);
    if (picksByTracks(opts.engine) && isBoxEstimator(estimator)) {
      const stride = Math.max(opts.stride, analysisStride(opts.sourceFps, TRACKS_FPS));
      const frames = Math.max(1, Math.floor((duration * opts.sourceFps) / stride));
      opts.onProgress?.(0, frames);
      steps.detection_s = 0;
      const read = await readEveryone(video, estimator, frames, { ...opts, stride }, steps);
      // Linking and choosing in the gym's places (the camera's move taken out); the people handed back are those of the picture.
      const gym = inGym(read.people, read.camera);
      const original = new Map<Seen, Seen>();
      gym.forEach((people, i) => people.forEach((p, k) => original.set(p, read.people[i][k])));
      const fps = opts.sourceFps / stride;
      const choice: TrackChoice = {
        tracks: linkTracks(gym, fps),
        camera: read.camera,
        original,
        times: read.times,
        width,
        height,
        fps,
        sourceFps: opts.sourceFps,
        backend: `${backend.engine} (${backend.delegate})`,
      };
      opts.onChoice?.(choice);
      const picked = orderLeftFirst(pickJumpers(choice.tracks, null, height, fps, athletes), original);
      if (opts.flightReread && stride > Math.max(opts.stride, analysisStride(opts.sourceFps)) && picked.length)
        return await timeStep(steps, 'relecture_s', () =>
          rereadFlights(video, estimator, choice, picked, stride, opts),
        );
      return picked.map((jumper) => toPoseTrack(choice, jumper));
    }
    const times: number[] = [];
    const frames: (Keypoint[] | null)[][] = Array.from({ length: athletes }, () => []);
    const world: (WorldPoint[] | null)[][] = Array.from({ length: athletes }, () => []);
    const tracker = new MultiAthleteTracker(athletes);
    // With several athletes the colors of their clothes help to keep them apart; one athlete needs no such help.
    const readPixels = athletes > 1 ? createPixelReader(video, width) : null;
    let lastTs = 0;

    for (let i = 0; i < total; i++) {
      if (opts.signal?.aborted) throw new DOMException('Analysis cancelled', 'AbortError');
      const frame = i * opts.stride;
      await timeStep(steps, 'lecture_s', () =>
        seekTo(video, Math.min(frameSeekTime(frame, opts.sourceFps), duration - 1e-3)),
      );

      lastTs = Math.max(lastTs + 1, Math.round((frame / opts.sourceFps) * 1000));
      const detections = await timeStep(steps, 'pose_s', () => estimator.detect(video, lastTs));
      const candidates = detections.map((d) =>
        d.landmarks.map((p) => ({ x: p.x * width, y: p.y * height, visibility: p.visibility })),
      );
      const pixels = readPixels?.() ?? null;
      const looks = candidates.map((c) => (pixels ? bodySignature(pixels, c) : null));
      const found = tracker.select(candidates, looks);
      found.forEach((athlete, a) => {
        // The 3D landmarks of the same person: the tracker returns one of the candidates, so its index is the detection's index.
        const chosen = athlete ? candidates.indexOf(athlete) : -1;
        world[a].push(chosen >= 0 ? (detections[chosen].world ?? null) : null);
        frames[a].push(athlete);
      });

      times.push(frame / opts.sourceFps);
      opts.onProgress?.(i + 1, total);
    }

    return frames.map((athleteFrames, a) => ({
      width,
      height,
      fps: opts.sourceFps / opts.stride,
      sourceFps: opts.sourceFps,
      times,
      frames: athleteFrames,
      world: world[a],
      backend: `${backend.engine} (${backend.delegate})`,
    }));
  } finally {
    estimator.dispose();
  }
}

/**
 * The chosen jumpers read again at the clip's own rate (`opts.stride`, 30 a second at most) during their flights, on their boxes from the first reading
 * (flightReread.ts), keeping a pose only if its hips are in the box; between the flights, the first reading's frames, which fall
 * on the new times (rereadStep), joined by straight lines over the gaps the analysis would have bridged at the first reading's rate.
 */
async function rereadFlights(
  video: HTMLVideoElement,
  estimator: BoxPoseEstimator,
  choice: TrackChoice,
  jumpers: Track[],
  firstStride: number,
  opts: ExtractOptions,
): Promise<PoseTrack[]> {
  const { videoWidth: width, videoHeight: height, duration } = video;
  // The clip's own rate, up to the app's (30 a second): a 120 fps film is not read frame by frame; and a step that falls on every
  // frame of the first reading (rereadStep).
  const stride = rereadStep(Math.max(opts.stride, analysisStride(opts.sourceFps)), firstStride);
  const first = jumpers.map((j) => toPoseTrack(choice, j).frames);
  const series = jumpers.map((j) => jumperSeries(j.seen, choice.original, choice.times));
  const spans = series.map((s) => flightWindows(choice.times, s.hips, s.boxHeights));
  const total = Math.max(1, Math.floor((duration * opts.sourceFps) / stride));
  const times: number[] = [];
  const frames: (Keypoint[] | null)[][] = jumpers.map(() => []);
  // How far each jumper is turned, frame after frame: a frame read again is read upright from the angle the turn is heading for (issue #23).
  const turns = jumpers.map(() => new UprightTracker());
  opts.onProgress?.(0, total);
  for (let k = 0; k < total; k++) {
    if (opts.signal?.aborted) throw new DOMException('Analysis cancelled', 'AbortError');
    const frame = k * stride;
    const t = frame / opts.sourceFps;
    times.push(t);
    // The first reading's frame at this very frame of the clip, if it read one (matched by frame number, not by time).
    const i = frame % firstStride === 0 ? frame / firstStride : -1;
    const toRead: { a: number; box: PersonBox }[] = [];
    jumpers.forEach((_, a) => {
      const kept = i >= 0 && i < first[a].length ? first[a][i] : null;
      frames[a].push(kept);
      // In a flight, a frame the first reading did not give (between two of its frames, or where it lost the jumper) is read.
      const box = !kept && inSpans(spans[a], t) ? boxAt(series[a].sightings, t, width, height) : null;
      if (box) toRead.push({ a, box });
    });
    if (toRead.length) {
      await seekTo(video, Math.min(frameSeekTime(frame, opts.sourceFps), duration - 1e-3));
      const poses = await estimator.detectInBoxes(
        video,
        toRead.map((r) => ({ ...r.box, score: 1 })),
        { hints: toRead.map((r) => (turns[r.a].tracking ? turns[r.a].predict() : null)) },
      );
      toRead.forEach((r, n) => {
        const points = poses[n].landmarks.map((p) => ({ x: p.x * width, y: p.y * height, visibility: p.visibility }));
        if (hipsInBox(points, r.box)) frames[r.a][k] = points;
      });
    }
    // The points are in pixels: the picture is one pixel wide for `trunkAngle`.
    frames.forEach((jumperFrames, a) => {
      const pose = jumperFrames[k];
      turns[a].update(pose ? trunkAngle(pose, 1, 1) : null);
    });
    opts.onProgress?.(k + 1, total);
  }
  // Between the flights, the gaps the analysis bridged at the first reading's rate stay bridged at the reread's (stabilize.ts).
  const firstStep = firstStride / opts.sourceFps;
  const maxSpanS = (Math.max(1, Math.round(DEFAULT_STABILIZE_OPTIONS.maxGapS / firstStep)) + 1) * firstStep;
  frames.forEach((jumperFrames, a) => bridgeOutsideFlights(times, jumperFrames, (t) => inSpans(spans[a], t), maxSpanS));
  return frames.map((jumperFrames) => ({
    width,
    height,
    fps: opts.sourceFps / stride,
    sourceFps: opts.sourceFps,
    times,
    frames: jumperFrames,
    world: times.map(() => null),
    backend: `${choice.backend}, flights reread`,
  }));
}

const isBoxEstimator = (e: PoseEstimator): e is BoxPoseEstimator => 'findPeople' in e && 'detectInBoxes' in e;

/** The tracks in a stable order, the leftmost where it is first seen first (as `MultiAthleteTracker` gives them). */
function orderLeftFirst(tracks: Track[], original: Map<Seen, Seen>): Track[] {
  const x = (t: Track) => {
    const s = original.get(t.seen.get(Math.min(...t.seen.keys()))!)!;
    return (s.box.x1 + s.box.x2) / 2;
  };
  return [...tracks].sort((a, b) => x(a) - x(b));
}

/**
 * Everyone on every analyzed frame (box and points, source pixels), and the camera's cumulative move, smoothed: what the choice of
 * the jumper over the clip reads.
 */
async function readEveryone(
  video: HTMLVideoElement,
  estimator: BoxPoseEstimator,
  total: number,
  opts: ExtractOptions,
  steps: StepTimes,
): Promise<{ times: number[]; people: Seen[][]; camera: { x: number; y: number }[] }> {
  const { videoWidth: width, videoHeight: height, duration } = video;
  const gray = { ...workSize(width, height, CAMERA_WIDTH), data: new Float32Array(0) };
  gray.data = new Float32Array(gray.width * gray.height);
  const canvas = document.createElement('canvas');
  canvas.width = gray.width * CAMERA_SUPERSAMPLE;
  canvas.height = gray.height * CAMERA_SUPERSAMPLE;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const motion = new CameraMotion(gray.width, gray.height, DEFAULT_MOTION_CONFIG);
  const mask = new Float32Array(gray.width * gray.height);
  const scale = width / gray.width;
  const times: number[] = [];
  const people: Seen[][] = [];
  const camera: { x: number; y: number }[] = [];
  let previous: Seen[] = [];
  for (let i = 0; i < total; i++) {
    if (opts.signal?.aborted) throw new DOMException('Analysis cancelled', 'AbortError');
    const frame = i * opts.stride;
    await timeStep(steps, 'lecture_s', () =>
      seekTo(video, Math.min(frameSeekTime(frame, opts.sourceFps), duration - 1e-3)),
    );
    const boxes = await timeStep(steps, 'detection_s', () => estimator.findPeople(video, TRACK_PEOPLE));
    // Who is who is not known yet: a person who leans is read again upright at the lean of their first reading (issue #23).
    const poses = await timeStep(steps, 'pose_s', () => estimator.detectInBoxes(video, boxes, {}));
    const here: Seen[] = boxes.map((box, k) => ({
      box: { x1: box.x1, y1: box.y1, x2: box.x2, y2: box.y2 },
      points: poses[k].landmarks.map((p) => ({ x: p.x * width, y: p.y * height, visibility: p.visibility })),
    }));
    // The camera's move, measured on the background: the people of this frame and the last one are masked out (they move).
    let step = { x: 0, y: 0 };
    if (ctx) {
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      grayFromRgba(ctx.getImageData(0, 0, canvas.width, canvas.height).data, canvas.width, CAMERA_SUPERSAMPLE, gray);
      mask.fill(0);
      for (const { box } of [...previous, ...here]) {
        const x1 = Math.max(0, Math.floor(box.x1 / scale) - 1);
        const x2 = Math.min(gray.width - 1, Math.ceil(box.x2 / scale) + 1);
        const y1 = Math.max(0, Math.floor(box.y1 / scale) - 1);
        const y2 = Math.min(gray.height - 1, Math.ceil(box.y2 / scale) + 1);
        for (let y = y1; y <= y2; y++) mask.fill(1, y * gray.width + x1, y * gray.width + x2 + 1);
      }
      const estimate = motion.step(gray.data, mask);
      if (estimate?.ok) step = { x: estimate.dx * scale, y: estimate.dy * scale };
    }
    const at = camera.length ? camera[camera.length - 1] : { x: 0, y: 0 };
    camera.push({ x: at.x + step.x, y: at.y + step.y });
    previous = here;
    people.push(here);
    times.push(frame / opts.sourceFps);
    opts.onProgress?.(i + 1, total);
  }
  return { times, people, camera: smoothCamera(camera, CAMERA_MAX_STEP * height) };
}

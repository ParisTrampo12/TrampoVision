import { describe, expect, it } from 'vitest';
import { HALPE26 } from '../pose/onnx/keypointMaps';
import { computeAnalysis } from './computeAnalysis';
import type { PersonBox } from './jumperTracks';
import { cameraPath, planOf, stridesOf, trackOf, type Clip } from './nativeChain';
import { standingPose } from './testPose';

const clip: Clip = { width: 1280, height: 720, fps: 25, count: 250 };
const { first, fine } = stridesOf(clip.fps);

/** Where the feet of someone who bounces are at time `t`: 1.2 s in the air, 0.3 s on the bed. */
const feet = (t: number) => {
  const u = (t % 1.5) / 1.2;
  return u < 1 ? 600 - 4 * 250 * u * (1 - u) : 600 + 20 * Math.sin((Math.PI * ((t % 1.5) - 1.2)) / 0.3);
};
const around = (x: number, footY: number): PersonBox => ({ x1: x - 40, y1: footY - 175, x2: x + 40, y2: footY });
/** The detector's pictures: a judge who sits still, seen best, and the jumper. */
const boxes = Array.from({ length: Math.ceil(clip.count / first) }, (_, i) => [
  around(200, 500),
  around(640, feet((i * first) / clip.fps)),
]);
const still = boxes.map(() => ({ x: 0, y: 0 }));

describe('the native chain', () => {
  it('looks at about ten frames a second, then at every frame of a 25 or 30 fps clip', () => {
    expect([25, 30, 50, 60].map((fps) => stridesOf(fps))).toEqual([
      { first: 3, fine: 1 },
      { first: 3, fine: 1 },
      { first: 5, fine: 1 },
      { first: 6, fine: 2 },
    ]);
  });

  it('reads the jumper alone, at every frame of the flights and at the pictures of the detector between them', () => {
    const { jobs, spans } = planOf(clip, boxes, still);
    expect(jobs.every((j) => j.box.x1 > 400)).toBe(true);
    expect(jobs.filter((j) => !j.guessed)).toHaveLength(boxes.length);
    expect(spans.length).toBeGreaterThanOrEqual(6);
    const frames = jobs.map((j) => j.frame);
    expect(frames).toEqual([...new Set(frames)].sort((a, b) => a - b));
    // The top of the first flight, frame by frame.
    for (let f = 10; f <= 20; f++) expect(frames).toContain(f);
  });

  it('reads nobody where there is nobody', () => {
    expect(
      planOf(
        clip,
        boxes.map(() => []),
        still,
      ),
    ).toEqual({ jobs: [], spans: [] });
  });

  it('makes a track the analysis counts the jumps of, and drops a guess that reads somebody outside its box', () => {
    const plan = planOf(clip, boxes, still);
    const read = plan.jobs.map(({ frame }) => {
      const body = standingPose(640, feet(frame / clip.fps));
      return HALPE26.map((k) => (k < 0 ? [0, 0, 0] : [body[k].x, body[k].y, 0.9]));
    });
    const wrong = plan.jobs.findIndex((j) => j.guessed);
    read[wrong] = read[wrong].map(([x, y, s]) => [x + 400, y, s]);
    const track = trackOf(clip, plan, read, 'test');
    expect(track.times).toHaveLength(clip.count / fine);
    expect(track.frames[plan.jobs[wrong].frame]).toBeNull();
    const { cycles } = computeAnalysis(track).jumps;
    expect(cycles.filter((c) => c.complete).length).toBeGreaterThanOrEqual(5);
  });

  it('finds the move of the camera on the background, whatever the people do', () => {
    const gray = { width: 160, height: 90 };
    const pictures = new Float32Array(3 * gray.width * gray.height);
    for (let i = 0; i < 3; i++)
      for (let y = 0; y < gray.height; y++)
        for (let x = 0; x < gray.width; x++)
          pictures[(i * gray.height + y) * gray.width + x] =
            0.5 + 0.2 * Math.sin((x - 2 * i) / 5) + 0.2 * Math.sin(y / 4 + (x - 2 * i) / 9);
    const path = cameraPath(pictures, gray, [[], [around(640, 500)], [around(640, 300)]], clip);
    expect(path[0]).toEqual({ x: 0, y: 0 });
    // Two gray pixels a picture, eight pixels of the clip each.
    expect(Math.abs(path[2].x - 32)).toBeLessThan(4);
    expect(Math.abs(path[2].y)).toBeLessThan(4);
  });
});

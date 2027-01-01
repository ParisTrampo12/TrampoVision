import { describe, expect, it } from 'vitest';
import { HALPE26 } from '../pose/onnx/keypointMaps';
import { computeAnalysis } from './computeAnalysis';
import type { PersonBox } from './jumperTracks';
import { betweenPictures, cameraFollower, gapsOf, planOf, stridesOf, trackOf, type Clip } from './nativeChain';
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

  it('reads the jumper alone, in the pictures of the detector', () => {
    const { jobs, spans } = planOf(clip, boxes, still);
    expect(jobs.every((j) => j.box.x1 > 400)).toBe(true);
    expect(jobs.filter((j) => !j.guessed)).toHaveLength(boxes.length);
    expect(spans.length).toBeGreaterThanOrEqual(6);
    const frames = jobs.map((j) => j.frame);
    expect(frames).toEqual(boxes.map((_, i) => i * first));
  });

  it('puts the people halfway in the pictures left out, and asks for none of them while the jumper is followed', () => {
    const { look, filled } = betweenPictures(
      clip,
      boxes.map((list, i) => (i % 2 ? null : list)),
      still,
    );
    // The last picture has nothing after it to be halfway to.
    expect(look).toEqual([]);
    expect(filled[4]).toEqual(boxes[4]);
    expect(filled[5]).toHaveLength(2);
    const jumper = filled[5].find((b) => b.x1 > 400)!;
    expect(jumper.y2).toBeCloseTo((boxes[4][1].y2 + boxes[6][1].y2) / 2);
    // The jumper is still read in every picture of every flight.
    const frames = new Set(planOf(clip, filled, still).jobs.map((j) => j.frame));
    for (let flight = 0; flight < 6; flight++)
      for (let f = Math.ceil((1.5 * flight + 0.2) * 25); f < (1.5 * flight + 1) * 25; f++)
        if (f % first === 0) expect(frames.has(f)).toBe(true);
  });

  it('asks for the pictures left out around the place where the jumper is lost, and all of them when nobody jumps', () => {
    const lost = boxes.map((list, i) => (i % 2 ? null : i === 20 ? [list[0]] : list));
    expect(betweenPictures(clip, lost, still).look).toEqual([19, 21]);
    const nobody = boxes.map((_, i) => (i % 2 ? null : []));
    expect(betweenPictures(clip, nobody, still).look).toEqual(boxes.flatMap((_, i) => (i % 2 ? [i] : [])));
  });

  it('takes for one gap the pictures where the detector lost the jumper, a lone sighting in them included', () => {
    // Lost in the pictures 4 to 8, but for a piece of the body in picture 6.
    const lost = boxes.map(([judge, jumper], i) => (i >= 4 && i <= 8 && i !== 6 ? [judge] : [judge, jumper]));
    const [gap, ...others] = gapsOf(clip, lost, still);
    expect(others).toEqual([]);
    // From one sighting before the last one to one after the first one, and what follows.
    expect(gap).toMatchObject({ from: 2 * first, to: 10 * first, before: boxes[2][1], after: boxes[10][1] });
    expect(gap.next[0]).toEqual({ frame: 11 * first, box: boxes[11][1] });
    expect(gap.next[gap.next.length - 1].frame - gap.to).toBeLessThanOrEqual(1.5 * clip.fps);
    expect(gapsOf(clip, boxes, still)).toEqual([]);
    expect(
      gapsOf(
        clip,
        boxes.map(() => []),
        still,
      ),
    ).toEqual([]);
  });

  it('leaves a gap longer than a flight: the jumper may have stopped', () => {
    const long = Math.ceil((2 * clip.fps) / first);
    const lost = boxes.map(([judge, jumper], i) => (i > 30 && i < 30 + long ? [judge] : [judge, jumper]));
    expect(gapsOf(clip, lost, still)).toEqual([]);
  });

  it('reads the frames where the jumper was followed in a gap in their own box, and finds the flight whole', () => {
    // The whole first flight but its two ends: seen from the pose alone.
    const lost = boxes.map(([judge, jumper], i) => (i >= 2 && i <= 8 ? [judge] : [judge, jumper]));
    const carried = Array.from({ length: 7 }, (_, k) => {
      const frame = (2 + k) * first;
      return { frame, box: around(640, feet(frame / clip.fps)) };
    });
    const { jobs, spans } = planOf(clip, lost, still, carried);
    for (const c of carried) expect(jobs).toContainEqual({ ...c, guessed: false });
    const whole = planOf(clip, boxes, still).spans;
    expect(spans[0][0]).toBeCloseTo(whole[0][0]);
    expect(spans[0][1]).toBeCloseTo(whole[0][1]);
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
    // One picture of a flight where the detector lost the jumper: the box there is a guess.
    const lost = boxes.map(([judge, jumper], i) => (i === 5 ? [judge] : [judge, jumper]));
    const plan = planOf(clip, lost, still);
    const read = plan.jobs.map(({ frame }) => {
      const body = standingPose(640, feet(frame / clip.fps));
      return HALPE26.map((k) => (k < 0 ? [0, 0, 0] : [body[k].x, body[k].y, 0.9]));
    });
    const wrong = plan.jobs.findIndex((j) => j.guessed);
    read[wrong] = read[wrong].map(([x, y, s]) => [x + 400, y, s]);
    const track = trackOf(clip, plan, read, 'test');
    expect(track.times).toHaveLength(clip.count / fine);
    expect(plan.jobs[wrong].frame).toBe(5 * first);
    expect(track.frames[5 * first]).toBeNull();
    // Between two pictures read, straight on.
    const [a, b, c] = [6 * first, 6 * first + 1, 7 * first].map((f) => track.frames[f]![0].y);
    expect(b).toBeCloseTo(a + (c - a) / first);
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
    const followed = (people: (PersonBox[] | null)[]) => {
      const camera = cameraFollower(gray, clip);
      const size = gray.width * gray.height;
      people.forEach((list, i) => camera.see(pictures.subarray(i * size, (i + 1) * size), list));
      return camera.path();
    };
    const path = followed([[], [around(640, 500)], [around(640, 300)]]);
    expect(path[0]).toEqual({ x: 0, y: 0 });
    // Two gray pixels a picture, eight pixels of the clip each.
    expect(Math.abs(path[2].x - 32)).toBeLessThan(4);
    expect(Math.abs(path[2].y)).toBeLessThan(4);
    // A picture the detector left out hides the people of the one before.
    expect(followed([[around(640, 500)], null, [around(640, 300)]])).toEqual(
      followed([[around(640, 500)], [around(640, 500)], [around(640, 300)]]),
    );
  });
});

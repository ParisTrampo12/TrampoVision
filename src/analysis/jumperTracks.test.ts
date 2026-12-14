import { describe, expect, it } from 'vitest';
import { LANDMARK_COUNT, LM } from '../pose/landmarks';
import type { Keypoint } from '../pose/types';
import {
  dropDoubles,
  hipCentre,
  inGym,
  linkTracks,
  pickByTouch,
  pickJumper,
  pickJumpers,
  smoothCamera,
  type Seen,
} from './jumperTracks';

/** A person standing, hips at (cx, cy), `size` pixels high (the same synthetic people as tools/reference/test_analyse.py). */
function person(cx: number, cy: number, size = 100): Seen {
  const points: Keypoint[] = Array.from({ length: LANDMARK_COUNT }, () => ({
    x: cx,
    y: cy - size * 0.3,
    visibility: 1,
  }));
  points[LM.L_HIP] = points[LM.R_HIP] = { x: cx, y: cy, visibility: 1 };
  return { box: { x1: cx - size / 4, y1: cy - size / 2, x2: cx + size / 4, y2: cy + size / 2 }, points };
}

/** The hips' y of `n` parabolic jumps in a row, `fps` frames a second (y down). */
function jumps(n: number, fps: number, height = 300, duration = 1.2): number[] {
  const out: number[] = [];
  for (let t = 0; t <= n * duration + 1e-9; t += 1 / fps) {
    const phase = (t % duration) / duration;
    out.push(500 - height * 4 * phase * (1 - phase));
  }
  return out;
}

const xOf = (s: Seen) => hipCentre(s).x;

describe.each([10, 30])('jumper tracks at %i fps', (fps) => {
  it('picks the jumper rather than the spotter beside the bed', () => {
    const frames = jumps(3, fps).map((y) => [person(200, 600), person(500, y)]);
    const jumper = pickJumper(linkTracks(frames, fps), null, 1000, fps);
    expect(jumper).not.toBeNull();
    expect([...jumper!.seen.values()].every((s) => xOf(s) === 500)).toBe(true);
    expect(jumper!.seen.size).toBe(frames.length);
  });

  it('does not take a spectator for the jumper when the camera follows the jumper', () => {
    const ys = jumps(3, fps);
    const cameraY = ys.map((y) => 500 - y);
    // In the picture the jumper barely moves and the spectator goes up and down.
    const frames = cameraY.map((c) => [person(200, 600 + c, 150), person(500, 500)]);
    const jumper = pickJumper(linkTracks(frames, fps), cameraY, 1000, fps);
    expect(xOf(jumper!.seen.values().next().value!)).toBe(500);
  });

  it('joins the pieces of a jumper lost for over a second, and not the spotter', () => {
    const ys = jumps(4, fps);
    const lost = (i: number) => i >= 1.5 * fps && i < 2.7 * fps;
    const frames = ys.map((y, i) => [person(200, 600), ...(lost(i) ? [] : [person(500, y)])]);
    const jumper = pickJumper(linkTracks(frames, fps), null, 1000, fps)!;
    expect(jumper.seen.size).toBe(ys.filter((_, i) => !lost(i)).length);
    expect([...jumper.seen.values()].every((s) => xOf(s) === 500)).toBe(true);
  });

  it('does not join someone who shows up far away after the jumper is gone', () => {
    const ys = jumps(4, fps);
    const frames = ys.map((y, i) => (i < 2.4 * fps ? [person(500, y)] : i < 3.2 * fps ? [] : [person(1500, 600)]));
    const jumper = pickJumper(linkTracks(frames, fps), null, 1000, fps)!;
    expect([...jumper.seen.values()].every((s) => xOf(s) === 500)).toBe(true);
  });

  it('does not let the shake of a tiny spectator beat a jump', () => {
    let seed = 1;
    const noise = () => ((seed = (seed * 16807) % 2147483647) / 2147483647) * 10 - 5;
    const frames = jumps(3, fps, 150).map((y) => [person(800, 900 + noise(), 10), person(500, y)]);
    const jumper = pickJumper(linkTracks(frames, fps), null, 1000, fps)!;
    expect(xOf(jumper.seen.values().next().value!)).toBe(500);
  });

  it('picks two jumpers side by side without sharing a person', () => {
    const ys = jumps(3, fps);
    const frames = ys.map((y, i) => [person(200, 600), person(500, y), person(900, ys[(i + 3) % ys.length])]);
    const [a, b, c] = pickJumpers(linkTracks(frames, fps), null, 1000, fps, 3);
    expect([xOf(a.seen.values().next().value!), xOf(b.seen.values().next().value!)].sort()).toEqual([500, 900]);
    // The spotter does not jump: no third jumper.
    expect(c).toBeUndefined();
  });

  it('joins a piece that starts on a second box of the jumper, and makes no second athlete of it', () => {
    const ys = jumps(4, fps);
    const cut = Math.round(2 * fps);
    // On one frame the detector boxes the jumper twice, a little apart; the second box goes on as the jumper, the first stops.
    // Taken once (dropDoubles), or joined if it was not, it is one jumper all along.
    const frames = ys.map((y, i) => {
      const spotter = person(200, 600);
      if (i < cut) return [spotter, person(500, y)];
      if (i === cut) return [spotter, person(500, y), person(510, y)];
      return [spotter, person(510, y)];
    });
    const tracks = linkTracks(frames, fps);
    const [jumper, second] = pickJumpers(tracks, null, 1000, fps, 3);
    expect(jumper.seen.size).toBe(frames.length);
    expect(second).toBeUndefined();
  });

  it('takes the person touched, and nobody where nobody is', () => {
    const frames = Array.from({ length: 10 }, () => [person(100, 500), person(600, 500)]);
    const tracks = linkTracks(frames, fps);
    const touched = pickByTouch(tracks, 3, { x: 600, y: 500 }, fps)!;
    expect(touched.seen.size).toBe(10);
    expect([...touched.seen.values()].every((s) => xOf(s) === 600)).toBe(true);
    expect(pickByTouch(tracks, 3, { x: 900, y: 100 }, fps)).toBeNull();
  });
});

describe('double boxes', () => {
  it('keeps the first of two boxes on one person, and two people side by side', () => {
    const a = person(500, 500);
    expect(dropDoubles([a, person(505, 502)])).toEqual([a]);
    expect(dropDoubles([a, person(560, 500)])).toHaveLength(2);
  });

  it("keeps a judge seated behind the bed whose box lies in the athlete's (factory experiment doublons-hanches)", () => {
    // The athlete on the bed, hips at 500, and a judge behind the bed, a box a third of the size, hips 80 px lower.
    const athlete = person(500, 500, 300);
    const judge = person(500, 580, 100);
    expect(dropDoubles([judge, athlete])).toEqual([judge, athlete]);
    expect(dropDoubles([athlete, judge])).toEqual([athlete, judge]);
  });

  it('still takes a small second box on the same person as a double', () => {
    // The detector boxes the upper body of the athlete as well: inside, smaller, hips read at the same place.
    const athlete = person(500, 500, 300);
    const part = person(505, 510, 100);
    expect(dropDoubles([athlete, part])).toEqual([athlete]);
    expect(dropDoubles([part, athlete])).toEqual([part]);
  });
});

describe('camera', () => {
  it('drops the outlying steps of the camera estimate', () => {
    const camera = [
      { x: 0, y: 0 },
      { x: 0, y: 5 },
      { x: 300, y: 5 },
      { x: 300, y: 10 },
    ];
    expect(smoothCamera(camera, 100)).toEqual([
      { x: 0, y: 0 },
      { x: 0, y: 5 },
      { x: 0, y: 5 },
      { x: 0, y: 10 },
    ]);
  });

  it('moves the people back by the camera', () => {
    const [[moved]] = inGym([[person(500, 500)]], [{ x: 10, y: -20 }]);
    expect(moved.box.x1).toBe(500 - 25 - 10);
    expect(hipCentre(moved)).toEqual({ x: 490, y: 520 });
  });
});

import { describe, expect, it } from 'vitest';
import { rotateAbout, standingPose } from '../analysis/testPose';
import type { Keypoint } from '../pose/types';
import type { FrameShape } from '../skills/frameShape';
import { flightTurns } from './flightTurn';

const FPS = 30;
const FRAMES = 60;
const HEIGHT = 175;
const TRUNK = 0.288 * HEIGHT;
const time = Array.from({ length: FRAMES }, (_, i) => i / FPS);
const jump = { takeoffS: 0.5, landingS: 1.5 };

/** A trunk that turns by `turns` from takeoff to landing, starting leant by `from` (turns). */
const flight = (turns: number, from = 0): (Keypoint[] | null)[] =>
  time.map((t) => {
    const done = Math.min(1, Math.max(0, t - jump.takeoffS));
    return rotateAbout(standingPose(500, 600, HEIGHT), { x: 500, y: 500 }, 360 * (from + turns * done));
  });
const votes = (of: (t: number) => number) => {
  const cue = Float64Array.from(time, of);
  return { faceVote: cue, kneeVote: cue, footVote: cue } as unknown as FrameShape;
};
const right = votes(() => 1);
const turnOf = (frames: (Keypoint[] | null)[], shape = right) =>
  flightTurns({ time: Float64Array.from(time) }, shape, frames, FPS, TRUNK, [jump])[0];

describe('the somersault read on the trunk', () => {
  it.each([0, 0.75, -1, 1.25, 2])('counts %f turns', (turns) => {
    const [from, to] = turnOf(flight(turns)).tronc!;
    expect(to - from).toBeCloseTo(turns, 1);
  });

  it('counts as well from the back', () => {
    const [from, to] = turnOf(flight(1.25, -0.25)).tronc!;
    expect(from).toBeCloseTo(-0.25, 1);
    expect(to).toBeCloseTo(1, 1);
  });

  it('goes over a short hole, and says nothing over a long one', () => {
    const without = (a: number, b: number) => flight(1).map((p, i) => (i >= a && i < b ? null : p));
    const [from, to] = turnOf(without(28, 33)).tronc!;
    expect(to - from).toBeCloseTo(1, 1);
    expect(turnOf(without(20, 40)).tronc).toBeNull();
    expect(turnOf(time.map(() => null)).tronc).toBeNull();
  });
});

describe('the facing at both ends of a flight', () => {
  it('changes with a half twist, not without', () => {
    const [takeoff, landing] = turnOf(
      flight(1),
      votes((t) => (t < 1 ? 1 : -1)),
    ).regards;
    expect(takeoff).toBeGreaterThan(1);
    expect(landing).toBeLessThan(-1);
    expect(turnOf(flight(1)).regards).toEqual([2, 2]);
  });

  it('is zero when nothing shows it, or when an end of the flight is not known', () => {
    expect(
      turnOf(
        flight(1),
        votes(() => NaN),
      ).regards,
    ).toEqual([0, 0]);
    const open = { takeoffS: null, landingS: 1 };
    expect(flightTurns({ time: Float64Array.from(time) }, right, flight(1), FPS, TRUNK, [open])).toEqual([
      { regards: [0, 0], tronc: null },
    ]);
  });
});

import { describe, expect, it } from 'vitest';
import { rotateAbout, standingPose } from '../analysis/testPose';
import { LM } from '../pose/landmarks';
import type { Keypoint } from '../pose/types';
import { bodyTurns, TURN_SIZE, TURN_STEPS } from './bodyTurn';

const FPS = 30;
const FRAMES = 40;
const HEIGHT = 175;
const TRUNK = 0.288 * HEIGHT;
const HALVES = 4 * TURN_STEPS;
const jump = { takeoffS: 0.05, landingS: (FRAMES - 1) / FPS - 0.05 };

/** The body seen after turning by `twist` around its length (0: facing the camera), then upside down by `somersault` in the picture. */
function body(twist: number, somersault: number): Keypoint[] {
  const flat = standingPose(500, 600, HEIGHT);
  const turned = flat.map((p) => ({ ...p, x: 500 - (p.x - 500) * Math.cos(twist) }));
  turned[LM.NOSE] = { ...turned[LM.NOSE], x: 500 + 0.12 * HEIGHT * Math.sin(twist) };
  return rotateAbout(turned, { x: 500, y: 600 - 0.53 * HEIGHT }, somersault);
}
const flight = (halves: number, saltos: number, from = Math.PI / 2) =>
  Array.from({ length: FRAMES }, (_, i) =>
    body(from + (Math.PI * halves * i) / (FRAMES - 1), (360 * saltos * i) / (FRAMES - 1)),
  );
const halvesOf = (frames: (Keypoint[] | null)[]) => bodyTurns(frames, FPS, TRUNK, [jump])[0][HALVES];

describe('the turn of the body around its length', () => {
  it.each([
    [0, 0],
    [0, 1],
    [1, 0],
    [1, 1],
    [2, 1],
    [3, 2],
  ])('counts %i half twists over %i somersaults', (halves, saltos) => {
    const counted = halvesOf(flight(halves, saltos));
    expect(counted).toBeGreaterThan(halves - 0.35);
    expect(counted).toBeLessThan(halves + 0.2);
  });

  it('is the same seen from the other side', () => {
    const [front] = bodyTurns(flight(1, 1, 0), FPS, TRUNK, [jump]);
    const [back] = bodyTurns(flight(1, 1, Math.PI), FPS, TRUNK, [jump]);
    expect(back[HALVES]).toBeCloseTo(front[HALVES]);
    expect(back[0]).toBeCloseTo(front[0]);
  });

  it('goes over a few frames that are not read, and says nothing of a flight cut or not seen', () => {
    const holes = flight(1, 1).map((p, i) => (i >= 15 && i < 19 ? null : p));
    expect(halvesOf(holes)).toBeCloseTo(halvesOf(flight(1, 1)), 0);
    const nothing = Array.from({ length: TURN_SIZE }, () => 0);
    expect(bodyTurns(holes, FPS, TRUNK, [{ takeoffS: null, landingS: 1 }])).toEqual([nothing]);
    expect(bodyTurns([], FPS, TRUNK, [jump])).toEqual([nothing]);
    const [unseen] = bodyTurns(
      holes.map(() => null),
      FPS,
      TRUNK,
      [jump],
    );
    expect(unseen).toHaveLength(TURN_SIZE);
    expect(unseen.every(Number.isFinite)).toBe(true);
    expect(unseen[HALVES]).toBe(0);
  });
});

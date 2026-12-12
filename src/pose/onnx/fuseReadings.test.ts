import { describe, expect, it } from 'vitest';
import { LANDMARK_COUNT, LM } from '../landmarks';
import type { Keypoint } from '../types';
import { fuseReadings } from './fuseReadings';

const SIZE = { width: 1000, height: 1000 };

/** An upright body, torso 0.2 tall (200 px): shoulders at y 0.3, hips at y 0.5, every point seen at `score`. */
function body(score = 0.8, dx = 0): Keypoint[] {
  const pose: Keypoint[] = Array.from({ length: LANDMARK_COUNT }, () => ({ x: 0, y: 0, visibility: 0 }));
  const at = (k: number, x: number, y: number) => (pose[k] = { x: x + dx, y, visibility: score });
  at(LM.NOSE, 0.5, 0.2);
  at(LM.L_SHOULDER, 0.45, 0.3);
  at(LM.R_SHOULDER, 0.55, 0.3);
  at(LM.L_HIP, 0.46, 0.5);
  at(LM.R_HIP, 0.54, 0.5);
  at(LM.L_KNEE, 0.46, 0.65);
  at(LM.R_KNEE, 0.54, 0.65);
  at(LM.L_ANKLE, 0.46, 0.8);
  at(LM.R_ANKLE, 0.54, 0.8);
  at(LM.L_HEEL, 0.45, 0.82);
  return pose;
}

describe('fuseReadings (three readings of one box, issue #34)', () => {
  it('averages the readings that agree', () => {
    const fused = fuseReadings([body(0.7), body(0.5, 0.01), body(0.5, 0.02)], SIZE);
    expect(fused[LM.NOSE].x).toBeCloseTo(0.51, 6);
    expect(fused[LM.NOSE].visibility).toBe(0.7);
  });

  it('leaves out a reading alone against two that agree, even the first one', () => {
    const flipped = body(0.9);
    flipped[LM.NOSE] = { x: 0.5, y: 0.8, visibility: 0.9 }; // the head where the feet are
    const fused = fuseReadings([flipped, body(0.3), body(0.3)], SIZE);
    expect(fused[LM.NOSE].y).toBeCloseTo(0.2, 6);
    expect(fused[LM.NOSE].visibility).toBe(0.9);
  });

  it('raises the score of a joint two models agree on to the agreed score', () => {
    const doubtful = body(0.3);
    doubtful[LM.L_KNEE] = { x: 0.2, y: 0.9, visibility: 0.3 };
    const fused = fuseReadings([doubtful, body(0.3), body(0.3)], SIZE);
    expect(fused[LM.L_KNEE]).toMatchObject({ x: 0.46, y: 0.65, visibility: 0.6 });
  });

  it('keeps the first reading where none agree', () => {
    const a = body();
    const b = body(0.8, 0.1);
    const c = body(0.8, 0.2);
    const fused = fuseReadings([a, b, c], SIZE);
    expect(fused[LM.L_HIP]).toEqual(a[LM.L_HIP]);
  });

  it('takes the heels and toes from the first reading only', () => {
    const others = body(0.8, 0.01);
    others[LM.L_HEEL] = { x: 0.9, y: 0.9, visibility: 0.9 };
    const fused = fuseReadings([body(), others, others], SIZE);
    expect(fused[LM.L_HEEL]).toEqual(body()[LM.L_HEEL]);
  });

  it('votes with the readings that saw the joint: two that agree, the third unseen', () => {
    const blind = body();
    blind[LM.R_ANKLE] = { x: 0, y: 0, visibility: 0 };
    const fused = fuseReadings([blind, body(0.5), body(0.5, 0.01)], SIZE);
    expect(fused[LM.R_ANKLE].x).toBeCloseTo(0.545, 6);
    expect(fused[LM.R_ANKLE].visibility).toBe(0.6);
  });

  it("leaves the heel and toe unseen when the first reading's ankle on that side was voted out", () => {
    const flipped = body(0.9);
    flipped[LM.L_ANKLE] = { x: 0.46, y: 0.2, visibility: 0.9 };
    flipped[LM.L_HEEL] = { x: 0.45, y: 0.18, visibility: 0.9 };
    const fused = fuseReadings([flipped, body(0.5), body(0.5)], SIZE);
    expect(fused[LM.L_ANKLE].y).toBeCloseTo(0.8, 6);
    expect(fused[LM.L_HEEL].visibility).toBe(0);
    expect(fused[LM.R_HEEL]).toEqual(flipped[LM.R_HEEL]);
  });

  it('does not let a joint read below the vote score vote', () => {
    const hidden = (pose: Keypoint[], x: number) => {
      pose[LM.R_KNEE] = { x, y: 0.5, visibility: 0.1 };
      return pose;
    };
    const fused = fuseReadings([hidden(body(), 0.3), hidden(body(), 0.7), hidden(body(), 0.7)], SIZE);
    expect(fused[LM.R_KNEE]).toEqual({ x: 0.3, y: 0.5, visibility: 0.1 });
  });

  it('returns the first reading when no torso is seen', () => {
    const noTorso = (dx: number) => {
      const pose = body(0.8, dx);
      pose[LM.L_SHOULDER] = { x: 0, y: 0, visibility: 0 };
      return pose;
    };
    expect(fuseReadings([noTorso(0), noTorso(0.001), noTorso(0.002)], SIZE)).toEqual(noTorso(0));
  });
});

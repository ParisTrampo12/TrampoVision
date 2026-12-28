import { describe, expect, it } from 'vitest';
import { rotateAbout, standingPose } from '../analysis/testPose';
import { LM } from '../pose/landmarks';
import type { Keypoint } from '../pose/types';
import { bedPostures, POSTURE_SIZE } from './bedPosture';

const FPS = 25;
const standing = standingPose(500, 600);
/** On the seat, facing right: the trunk up, the legs straight ahead. */
const seated = (() => {
  const hip = { x: 500, y: 600 - 0.53 * 175 };
  const legs = rotateAbout(standing, hip, -90);
  const low = new Set<number>([LM.L_KNEE, LM.R_KNEE, LM.L_ANKLE, LM.R_ANKLE]);
  return standing.map((p, k) => (low.has(k) ? legs[k] : p));
})();
const clip = (pose: Keypoint[] | null) => Array.from({ length: 50 }, (_, i) => (i < 25 ? standing : pose));
const jump = { takeoffS: 0.4, landingS: 1.4 };

describe('the postures around the contacts with the bed', () => {
  it('tell a landing on the seat from a landing on the feet by the legs, not by the trunk', () => {
    const [{ takeoff, landing }] = bedPostures(clip(seated), FPS, [jump]);
    expect(takeoff).toHaveLength(3);
    expect(landing!.every((p) => p.length === POSTURE_SIZE)).toBe(true);
    const [feet, seat] = [takeoff![1], landing![1]];
    // The trunk points up in both; the thighs down, then to the right.
    expect(feet[2]).toBeCloseTo(-1);
    expect(seat[2]).toBeCloseTo(-1);
    expect(feet[6]).toBeCloseTo(1);
    expect(seat[4]).toBeCloseTo(1);
    expect(seat[6]).toBeCloseTo(0);
    // The ankles are far below the hips, then at their height.
    expect(feet[12]).toBeGreaterThan(2);
    expect(seat[12]).toBeCloseTo(0);
  });

  it('are zeros but for the last number where nobody is read, all zeros past the end, and null without a contact', () => {
    const [gone, past, cut] = bedPostures(clip(null), FPS, [
      jump,
      { takeoffS: 0.4, landingS: 9 },
      { takeoffS: null, landingS: null },
    ]);
    expect(gone.landing![1]).toEqual([...Array.from({ length: POSTURE_SIZE - 1 }, () => 0), 1]);
    expect(past.landing![1]).toEqual(Array.from({ length: POSTURE_SIZE }, () => 0));
    expect(cut).toEqual({ takeoff: null, landing: null });
  });
});

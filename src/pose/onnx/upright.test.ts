import { describe, expect, it } from 'vitest';
import { LANDMARK_COUNT, LM } from '../landmarks';
import type { Keypoint } from '../types';
import { cropAround, turnedCropAround, turnedCropToImage, type Box } from './geometry';
import { coreScore, hipsInside, surer, turnToTry, TURN_FROM } from './upright';

const box = (x1: number, y1: number, x2: number, y2: number): Box => ({ x1, y1, x2, y2, score: 1 });

/** A body of 0 to 1 points: shoulders at `shoulders`, hips at `hips`, every core joint scored `score`. */
function body(shoulders: { x: number; y: number }, hips: { x: number; y: number }, score = 0.9): Keypoint[] {
  const pose: Keypoint[] = Array.from({ length: LANDMARK_COUNT }, () => ({ x: 0, y: 0, visibility: 0 }));
  for (const k of [LM.L_SHOULDER, LM.R_SHOULDER]) pose[k] = { ...shoulders, visibility: score };
  for (const k of [LM.L_HIP, LM.R_HIP, LM.L_KNEE, LM.R_KNEE, LM.L_ANKLE, LM.R_ANKLE])
    pose[k] = { ...hips, visibility: score };
  return pose;
}

describe('the turned crop', () => {
  it('is the usual crop when nothing is turned', () => {
    const b = box(100, 0, 200, 400);
    const { angle, ...crop } = turnedCropAround(b, 0, 0.75);
    expect(angle).toBe(0);
    const plain = cropAround(b, 0.75);
    expect(crop.cx).toBeCloseTo(plain.cx);
    expect(crop.cy).toBeCloseTo(plain.cy);
    expect(crop.w).toBeCloseTo(plain.w);
    expect(crop.h).toBeCloseTo(plain.h);
  });

  it('gives a body lying across a wide box a tall crop once upright', () => {
    const c = turnedCropAround(box(0, 100, 400, 200), 90, 0.75);
    expect(c.h).toBeCloseTo(500);
    expect(c.w).toBeCloseTo(375);
  });

  it('puts the head of a body lying head to the right at the top of the model input', () => {
    // Hips at (200, 150), head 150 px to the right: the trunk leans by 90°.
    const c = turnedCropAround(box(0, 100, 400, 200), 90, 0.75);
    // The top middle of the input is above the center once upright: to the right of it in the picture.
    const top = turnedCropToImage(c, 192, 256, 96, 0);
    expect(top.x).toBeCloseTo(c.cx + c.h / 2);
    expect(top.y).toBeCloseTo(c.cy);
  });

  it('takes the center of the input to the center of the box, at any angle', () => {
    for (const angle of [-135, -45, 30, 180]) {
      const c = turnedCropAround(box(10, 20, 110, 220), angle, 0.75);
      const p = turnedCropToImage(c, 192, 256, 96, 128);
      expect(p.x).toBeCloseTo(60);
      expect(p.y).toBeCloseTo(120);
    }
  });

  it('turns an upside-down body over: the top of the input is below the center in the picture', () => {
    const c = turnedCropAround(box(0, 0, 100, 200), 180, 0.75);
    const top = turnedCropToImage(c, 192, 256, 96, 0);
    expect(top.x).toBeCloseTo(c.cx);
    expect(top.y).toBeCloseTo(c.cy + c.h / 2);
  });
});

describe('reading upright', () => {
  // A 100 × 100 picture: 0.1 is 10 pixels, a trunk long enough to have a direction.
  const standing = body({ x: 0.5, y: 0.3 }, { x: 0.5, y: 0.5 });
  const lying = body({ x: 0.7, y: 0.5 }, { x: 0.5, y: 0.5 });

  it('leaves a body that stands, or leans a little, as it was read', () => {
    expect(turnToTry(standing, null, 100, 100)).toBeNull();
    const leaning = body({ x: 0.5 + 0.2 * Math.sin(0.5), y: 0.5 - 0.2 * Math.cos(0.5) }, { x: 0.5, y: 0.5 });
    expect(turnToTry(leaning, undefined, 100, 100)).toBeNull();
  });

  it('turns a body that lies by its own lean', () => {
    expect(turnToTry(lying, null, 100, 100)).toBeCloseTo(90);
  });

  it('takes the hint over the reading: upside down, the model can read the body standing with its head at the feet', () => {
    expect(turnToTry(standing, 170, 100, 100)).toBe(170);
    expect(turnToTry(lying, TURN_FROM - 1, 100, 100)).toBeCloseTo(90);
  });

  it('keeps the reading the model is surer of, the upright one when they tie', () => {
    const unsure = body({ x: 0.5, y: 0.3 }, { x: 0.5, y: 0.5 }, 0.4);
    const sure = body({ x: 0.5, y: 0.3 }, { x: 0.5, y: 0.5 }, 0.8);
    expect(coreScore(sure)).toBeCloseTo(0.8);
    expect(surer(unsure, sure, null, 100, 100)).toBe(sure);
    expect(surer(sure, unsure, null, 100, 100)).toBe(sure);
    expect(surer(sure, body({ x: 0.5, y: 0.3 }, { x: 0.5, y: 0.5 }, 0.8), null, 100, 100)).toBe(sure);
  });

  it('with a hint, drops a reading with the head at the feet, however sure the model is of it', () => {
    // Upside down (hint 175°): the upright crop read the body standing, sure of it; the turned crop read it upside down.
    const swapped = body({ x: 0.5, y: 0.3 }, { x: 0.5, y: 0.5 }, 0.82);
    const upsideDown = body({ x: 0.5, y: 0.7 }, { x: 0.5, y: 0.5 }, 0.8);
    expect(surer(swapped, upsideDown, 175, 100, 100)).toBe(upsideDown);
    // Both agree with the hint: the score decides.
    const alsoUpsideDown = body({ x: 0.52, y: 0.7 }, { x: 0.5, y: 0.5 }, 0.9);
    expect(surer(alsoUpsideDown, upsideDown, 175, 100, 100)).toBe(alsoUpsideDown);
  });

  it('tells whether the hips of a reading are in the box', () => {
    const pose = body({ x: 0.5, y: 0.3 }, { x: 0.5, y: 0.5 });
    expect(hipsInside(pose, box(40, 40, 60, 60), 100, 100)).toBe(true);
    expect(hipsInside(pose, box(60, 40, 80, 60), 100, 100)).toBe(false);
  });
});

import { describe, expect, it } from 'vitest';
import { computeAnalysis } from '../analysis/computeAnalysis';
import { rotateAbout, standingPose } from '../analysis/testPose';
import type { PoseTrack } from '../analysis/types';
import { readingOf, routineOfTrack, spansOf } from './fromTrack';
import { J } from './readPose';

const FPS = 25;

/** Someone who bounces, facing the camera: one flight of 1.2 s for each number of turns (clockwise), 0.3 s on the bed between them. */
function bouncing(turns: number[]): PoseTrack {
  const frames: PoseTrack['frames'] = [];
  const stand = () => {
    for (let i = 0; i < 8; i++) frames.push(standingPose(500, 900 + 25 * Math.sin((Math.PI * i) / 8)));
  };
  stand();
  for (const t of turns) {
    for (let i = 0; i < 30; i++) {
      const u = i / 30;
      const feet = 900 - 4 * 180 * u * (1 - u);
      frames.push(rotateAbout(standingPose(500, feet), { x: 500, y: feet - 93 }, 360 * t * u));
    }
    stand();
  }
  return {
    width: 1000,
    height: 1000,
    fps: FPS,
    sourceFps: FPS,
    times: frames.map((_, i) => i / FPS),
    frames,
    backend: 'test',
  };
}

describe('the routine decoder on a track of the app', () => {
  it('turns the landmarks into a reading, with the neck and the pelvis in the middle', () => {
    const { points, score } = readingOf(standingPose(500, 900));
    expect(points[3 * J.neck]).toBeCloseTo(500);
    expect(points[3 * J.pelvis]).toBeCloseTo(500);
    expect(points[3 * J.neck + 1]).toBeLessThan(points[3 * J.pelvis + 1]);
    expect(score).toBeCloseTo(1);
  });

  it('joins the flights at the middle of a short contact only, and leaves out a flight cut by the clip', () => {
    const jump = (takeoffTimeS: number | null, landingTimeS: number | null) => ({ takeoffTimeS, landingTimeS });
    expect(spansOf([jump(null, 0.5), jump(1, 2), jump(2.4, 3.4), jump(5, 6)], 10, 100)).toEqual([
      { from: 8, to: 22 },
      { from: 22, to: 36 },
      { from: 48, to: 62 },
    ]);
  });

  it('counts the somersaults of the flights the analysis found', () => {
    const track = bouncing([0, 1, 0]);
    const result = computeAnalysis(track);
    const routine = routineOfTrack(track, result);
    expect(routine?.flights.map((f) => f.movement.somersaults)).toEqual([0, 1, 0]);
  });

  it('says nothing when nobody was read', () => {
    const track = bouncing([0]);
    const result = computeAnalysis(track);
    expect(routineOfTrack({ ...track, frames: track.frames.map(() => null) }, result)).toBeNull();
  });
});

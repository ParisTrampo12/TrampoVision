import { describe, expect, it } from 'vitest';
import { computeAnalysis } from '../analysis/computeAnalysis';
import { standingPose } from '../analysis/testPose';
import { buildPoseSeriesSet, parsePoseSeries, toSeriesJson } from '../analysis/timeSeries';
import type { PoseTrack } from '../analysis/types';
import { jumpTraits, jumpTraitsBackwards, withTraits } from './jumpTraits';

const FPS = 25;

/** Three plain jumps of 1.2 s, 0.3 s on the bed between them, as a saved pose series. */
function series(): string {
  const frames: PoseTrack['frames'] = [];
  const stand = () => {
    for (let i = 0; i < 8; i++) frames.push(standingPose(500, 900 + 25 * Math.sin((Math.PI * i) / 8)));
  };
  stand();
  for (let jump = 0; jump < 3; jump++) {
    for (let i = 0; i < 30; i++) frames.push(standingPose(500, 900 - 4 * 180 * (i / 30) * (1 - i / 30)));
    stand();
  }
  const track: PoseTrack = {
    width: 1000,
    height: 1000,
    fps: FPS,
    sourceFps: FPS,
    times: frames.map((_, i) => i / FPS),
    frames,
    world: frames.map(() => null),
    backend: 'test',
  };
  const result = computeAnalysis(track, { athleteHeightM: 1.75, calibration: null, scaleSource: 'athlete' });
  const info = { fileName: '', stride: 1, minVisibility: 0.4, calibration: null };
  return toSeriesJson(buildPoseSeriesSet([{ result, track, videoId: 'v' }], info));
}

interface Jump {
  apexS: number;
  endroitS: number;
  vol: unknown;
  postures: { takeoff: number[][]; landing: number[][] };
}

describe('jumpTraits', () => {
  it('finds the same jumps backwards, the last one first, a takeoff where there was a landing', () => {
    const text = series();
    const there = jumpTraits(text, 'v') as unknown as Jump[];
    const back = (jumpTraitsBackwards(text, 'v') as unknown as Jump[]).reverse();
    expect(back).toHaveLength(there.length);
    back.forEach((jump, i) => {
      expect(jump.endroitS).toBeCloseTo(there[i].apexS, 1);
      expect(jump.vol).toBeNull();
    });
    expect(back[0].apexS).toBeGreaterThan(back[back.length - 1].apexS);
  });

  it('keeps with the poses what naming reads of them, and the poses as they were', () => {
    const text = series();
    const sauts = jumpTraits(text, 'v', false);
    expect(sauts.length).toBeGreaterThan(0);
    const both = withTraits(text, 'v', 'mark');
    const { nommage, ...poses } = JSON.parse(both);
    expect(poses).toEqual(JSON.parse(text));
    expect(nommage).toEqual({ empreinte: 'mark', sauts: JSON.parse(JSON.stringify(sauts)) });
    expect(parsePoseSeries(both).track).toEqual(parsePoseSeries(text).track);
    // Read again from the written file: the same.
    expect(jumpTraits(both, 'v', false)).toEqual(sauts);
  });
});

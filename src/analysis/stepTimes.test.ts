import { describe, expect, it, vi } from 'vitest';
import { startStepTimes, timeStep } from './stepTimes';

describe('step times', () => {
  it('starts empty, published on the page, the detector unknown', () => {
    const times = startStepTimes();
    expect(times).toEqual({ modele_s: 0, lecture_s: 0, detection_s: null, pose_s: 0, relecture_s: 0 });
    expect(globalThis.__trampovisionSteps).toBe(times);
  });

  it('adds up the seconds of each step, sync or async, and a step that fails', async () => {
    const now = vi.spyOn(performance, 'now');
    now.mockReturnValueOnce(1000).mockReturnValueOnce(1500); // 0.5 s
    now.mockReturnValueOnce(2000).mockReturnValueOnce(2250); // 0.25 s
    now.mockReturnValueOnce(3000).mockReturnValueOnce(4000); // 1 s, then it fails
    const times = startStepTimes();
    expect(await timeStep(times, 'pose_s', () => 7)).toBe(7);
    expect(await timeStep(times, 'pose_s', () => Promise.resolve('a'))).toBe('a');
    await expect(
      timeStep(times, 'detection_s', () => {
        throw new Error('boom');
      }),
    ).rejects.toThrow('boom');
    expect(times.pose_s).toBeCloseTo(0.75);
    expect(times.detection_s).toBeCloseTo(1);
    now.mockRestore();
  });
});

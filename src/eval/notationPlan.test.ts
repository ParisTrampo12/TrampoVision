import { describe, expect, it } from 'vitest';
import { matchJumps, planCounts, planNotation, type NewClip, type OnlineJump } from './notationPlan';

const clip = (videoId: string, apexS: number): NewClip => ({ videoId, apexS, file: `${videoId}-${apexS}.mp4` });
const jump = (videoId: string, apexS: number, notes = 0): OnlineJump => ({ videoId, apexS, notes });

describe('matchJumps', () => {
  it('pairs the nearest apexes of the same video, each clip once', () => {
    const m = matchJumps([jump('a', 1), jump('a', 1.3), jump('b', 1)], [clip('a', 1.25), clip('b', 2)], 0.35);
    expect([...m]).toEqual([[1, 0]]);
  });
});

describe('planNotation', () => {
  const reference = new Map([['a', [{ debut_s: 0.5, fin_s: 1.5 }]]]);

  it('never removes a rated jump, and does not add the same jump again', () => {
    const plan = planNotation([jump('a', 5, 2)], [clip('a', 5.1)], reference);
    expect(plan.keep.map((k) => k.why)).toEqual(['rated']);
    expect(plan.remove).toEqual([]);
    expect(plan.add).toEqual([]);
    expect(plan.skippedForRated).toHaveLength(1);
  });

  it('keeps an unrated jump found again, adds the new ones', () => {
    const plan = planNotation([jump('a', 1)], [clip('a', 1.2), clip('a', 3), clip('c', 1)], reference);
    expect(plan.keep.map((k) => k.why)).toEqual(['found-again']);
    expect(plan.add.map((c) => [c.videoId, c.apexS])).toEqual([
      ['a', 3],
      ['c', 1],
    ]);
  });

  it('removes an unrated jump not found again only outside every reference flight', () => {
    const plan = planNotation([jump('a', 1.6), jump('a', 4), jump('z', 4)], [], reference);
    expect(plan.keep.map((k) => [k.apexS, k.why])).toEqual([
      [1.6, 'in-reference-flight'],
      [4, 'no-reference'],
    ]);
    expect(plan.remove.map((r) => [r.videoId, r.apexS])).toEqual([['a', 4]]);
  });

  it('compares the videos by their stable name, and keeps the id a video has online', () => {
    const alias = (id: string) => ({ 'v-old': 'v001', 'v-new': 'v001' })[id] ?? id;
    const plan = planNotation(
      [jump('v-old', 1, 1), jump('v-old', 9)],
      [clip('v-new', 1.1), clip('v-new', 3)],
      new Map([['v001', [{ debut_s: 2.5, fin_s: 3.5 }]]]),
      { alias },
    );
    expect(plan.skippedForRated).toHaveLength(1);
    expect(plan.add.map((c) => [c.videoId, c.apexS, c.file])).toEqual([['v-old', 3, 'v-new-3.mp4']]);
    expect(plan.remove.map((r) => [r.videoId, r.apexS])).toEqual([['v-old', 9]]);
  });

  it('counts the page before and after', () => {
    const online = [jump('a', 1, 1), jump('a', 4), jump('b', 2)];
    const plan = planNotation(online, [clip('a', 1.1), clip('d', 1)], reference);
    expect(planCounts(online, plan)).toEqual({
      before: { jumps: 3, videos: 2, rated: 1 },
      after: { jumps: 3, videos: 3 },
      added: 1,
      removed: 1,
    });
  });
});

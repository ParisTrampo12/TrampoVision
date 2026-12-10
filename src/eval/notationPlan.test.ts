import { describe, expect, it } from 'vitest';
import { matchJumps, planCounts, planNotation, trustedReference, type NewClip, type OnlineJump } from './notationPlan';

const clip = (videoId: string, apexS: number): NewClip => ({ videoId, apexS, file: `${videoId}-${apexS}.mp4` });
const jump = (videoId: string, apexS: number, notes = 0): OnlineJump => ({ videoId, apexS, notes });

describe('matchJumps', () => {
  it('pairs the nearest apexes of the same video, each clip once', () => {
    const m = matchJumps([jump('a', 1), jump('a', 1.3), jump('b', 1)], [clip('a', 1.25), clip('b', 2)], 0.35);
    expect([...m]).toEqual([[1, 0]]);
  });
});

describe('planNotation', () => {
  const reference = new Map([['a', { flights: [{ debut_s: 0.5, fin_s: 1.5 }] }]]);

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
      new Map([['v001', { flights: [{ debut_s: 2.5, fin_s: 3.5 }] }]]),
      { alias },
    );
    expect(plan.skippedForRated).toHaveLength(1);
    expect(plan.add.map((c) => [c.videoId, c.apexS, c.file])).toEqual([['v-old', 3, 'v-new-3.mp4']]);
    expect(plan.remove.map((r) => [r.videoId, r.apexS])).toEqual([['v-old', 9]]);
  });

  it('does not judge a jump past the end of the reference', () => {
    const ref = new Map([['a', { flights: [{ debut_s: 0.5, fin_s: 1.5 }], untilS: 3 }]]);
    const plan = planNotation([jump('a', 2), jump('a', 2.5), jump('a', 4)], [], ref);
    expect(plan.remove.map((r) => r.apexS)).toEqual([2]);
    expect(plan.keep.map((k) => [k.apexS, k.why])).toEqual([
      [2.5, 'no-reference'],
      [4, 'no-reference'],
    ]);
  });

  it('does not judge a jump where the reference lost the jumper', () => {
    const ref = trustedReference(
      { vols: [{ debut_s: 0.5, fin_s: 1.5 }], sauteur_vu: 0.7, sauteur: [0, 0, null, 0, 0] },
      null,
      [2, 2.5, 3, 3.5, 4],
    )!;
    const plan = planNotation([jump('a', 2.6), jump('a', 3)], [], new Map([['a', ref]]));
    expect(plan.remove.map((r) => r.apexS)).toEqual([]);
    expect(plan.keep.map((k) => k.why)).toEqual(['no-reference', 'no-reference']);
    const all = trustedReference(
      { vols: [{ debut_s: 0.5, fin_s: 1.5 }], sauteur_vu: 1, sauteur: [0, 0, 0, 0] },
      null,
      [1.5, 2, 2.5, 5],
    )!;
    expect(planNotation([jump('a', 2)], [], new Map([['a', all]])).remove).toHaveLength(1);
  });

  it('never adds back a jump removed earlier', () => {
    const plan = planNotation([{ ...jump('a', 4), retire: true }], [clip('a', 4.1), clip('a', 6)], reference);
    expect(plan.skippedForRemoved.map((c) => c.apexS)).toEqual([4.1]);
    expect(plan.add.map((c) => c.apexS)).toEqual([6]);
    expect(planCounts([{ ...jump('a', 4), retire: true }], plan).before.jumps).toBe(0);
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

describe('trustedReference', () => {
  it('trusts a reference only when it saw the jumper and found flights', () => {
    const vols = [{ debut_s: 1, fin_s: 2 }];
    expect(trustedReference({ vols, sauteur_vu: 0.8 })).toEqual({ flights: vols, untilS: null });
    expect(trustedReference({ vols, sauteur_vu: 0.8 }, 60)?.untilS).toBe(60);
    expect(trustedReference({ vols, sauteur_vu: 0.8, sauteur: [0, 0] }, null, [0, 29.9])?.untilS).toBe(29.9);
    expect(trustedReference({ vols, sauteur_vu: 0.8, sauteur: [0, 0] }, 20, [0, 29.9])?.untilS).toBe(20);
    expect(trustedReference({ vols, sauteur_vu: 0.4 })).toBeUndefined();
    expect(trustedReference({ vols: [], sauteur_vu: 0.9 })).toBeUndefined();
  });
});

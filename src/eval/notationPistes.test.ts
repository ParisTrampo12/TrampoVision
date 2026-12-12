import { describe, expect, it } from 'vitest';
import type { JumpRecord } from '../dataset/types';
import { findPistes, hasPiste, propositionOf, type AnalyzedVideo } from './notationPistes';

/** A record with only what findPistes reads. */
const rec = (
  apexS: number,
  prediction: Record<string, unknown>,
  takeoffS: number | null = apexS - 0.7,
  landingS: number | null = apexS + 0.7,
): JumpRecord => ({ timestamps: { apexS, takeoffS, landingS }, prediction }) as unknown as JumpRecord;

const backTuck = {
  elementId: 'back-1s-0t-tuck',
  movement: { somersaults: 1, direction: 'back', twists: 0, position: 'tuck' },
};
const cutOff = { failure: { kind: 'cut-off' } };

describe('propositionOf', () => {
  it('writes the element and the movement as clips.json does, twists in half twists', () => {
    expect(propositionOf({ ...backTuck, movement: { ...backTuck.movement, twists: 1.5 } } as never)).toEqual({
      elementId: 'back-1s-0t-tuck',
      somersaults: 1,
      direction: 'back',
      halfTwists: 3,
      position: 'tuck',
    });
    expect(propositionOf({} as never)).toEqual({});
    expect(hasPiste({})).toBe(false);
    expect(hasPiste({ direction: 'back' })).toBe(false);
    expect(hasPiste({ somersaults: 0 })).toBe(true);
  });
});

describe('findPistes', () => {
  const video = (records: JumpRecord[], durationS = 20): AnalyzedVideo => ({ records, durationS });

  it('gives each wanted jump the proposition of the nearest jump of its video, each jump once', () => {
    const videos = new Map([['a', video([rec(5, backTuck), rec(5.25, {}), rec(9, backTuck)])]]);
    const r = findPistes(
      [
        { videoId: 'a', apexS: 5.1 },
        { videoId: 'a', apexS: 5.2 },
        { videoId: 'a', apexS: 7 },
      ],
      videos,
    );
    expect(r.pistes.map((p) => [p.apexS, p.foundApexS])).toEqual([[5.1, 5]]);
    expect(r.without.map((w) => [w.apexS, w.reason, w.foundApexS])).toEqual([
      [5.2, 'not-named', 5.25],
      [7, 'jump-not-found', null],
    ]);
  });

  it('says why a jump cut off has no piste: start or end of the video, or the jumper lost', () => {
    const videos = new Map([
      [
        'a',
        video([
          rec(0.5, cutOff, null),
          rec(19.6, cutOff, 19, null),
          rec(10, cutOff, null),
          rec(12, { failure: { kind: 'out-of-table' } }),
        ]),
      ],
    ]);
    const r = findPistes(
      [0.5, 19.6, 10, 12].map((apexS) => ({ videoId: 'a', apexS })),
      videos,
    );
    expect(r.without.map((w) => w.reason)).toEqual([
      'cut-at-start',
      'cut-at-end',
      'takeoff-or-landing-lost',
      'not-named',
    ]);
  });

  it('says when the video has no analysis', () => {
    expect(findPistes([{ videoId: 'z', apexS: 1 }], new Map()).without[0].reason).toBe('no-analysis');
  });
});

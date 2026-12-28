import { describe, expect, it } from 'vitest';
import { flight } from '../ultra/testRoutine';
import { namedByBoth } from './routineNames';

const back = { somersaults: 1, direction: 'back', halfTwists: 0, position: 'tuck' } as const;
const plain = { somersaults: 0, direction: null, halfTwists: 0, position: 'straight' } as const;
const move = (somersaults: number, direction: 'front' | 'back' | null, twists: number, position: 'tuck' | 'straight') =>
  ({ somersaults, direction, twists, position }) as const;

describe('the rules and the routine decoder together', () => {
  it('takes the way round and the half twists of a somersault from the routine, its count and its shape from the rules', () => {
    const f = flight(1, 2.4, move(2, 'front', 0.5, 'straight'));
    expect(namedByBoth(back, f)).toEqual([{ ...back, direction: 'front', halfTwists: 1 }, back]);
  });

  it('takes the shape of a plain jump from the routine, and its half twists when they are sure', () => {
    const f = flight(1, 2, move(0, null, 1, 'tuck'));
    expect(namedByBoth(plain, f)[0]).toEqual({ ...plain, position: 'tuck', halfTwists: 2 });
    const doubt = { ...f, parts: { ...f.parts, twists: 0.2 } };
    expect(namedByBoth(plain, doubt)[0]).toEqual({ ...plain, position: 'tuck' });
  });

  it('keeps the shape of the rules when the body was never read in the air', () => {
    const f = flight(1, 2, move(0, null, 1, 'straight'), { hip: NaN });
    expect(namedByBoth({ ...plain, position: 'tuck' }, f)[0]).toEqual({ ...plain, position: 'tuck', halfTwists: 2 });
  });

  it('keeps the rules alone without a flight, where the two disagree on the somersault, and where they say the same', () => {
    expect(namedByBoth(back, null)).toEqual([back]);
    expect(namedByBoth(back, flight(1, 2, move(0, null, 0, 'tuck')))).toEqual([back]);
    expect(namedByBoth(plain, flight(1, 2, move(0, null, 0, 'straight')))).toEqual([plain]);
  });
});

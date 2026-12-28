import { describe, expect, it } from 'vitest';
import { LANDMARK_COUNT, LM } from '../pose/landmarks';
import type { Keypoint } from '../pose/types';
import { bestChain, chooseJumper, stillPeople, travel } from './jumperChain';
import { hipCentre, linkTracks, pickJumper, type Seen, type Track } from './jumperTracks';

/** A person standing, hips at (cx, cy), `size` pixels high. */
function person(cx: number, cy: number, size = 100): Seen {
  const points: Keypoint[] = Array.from({ length: LANDMARK_COUNT }, () => ({ x: cx, y: cy, visibility: 1 }));
  points[LM.L_HIP] = points[LM.R_HIP] = { x: cx, y: cy, visibility: 1 };
  return { box: { x1: cx - size / 4, y1: cy - size / 2, x2: cx + size / 4, y2: cy + size / 2 }, points };
}

const HEIGHT = 1000;
const JUMP_S = 1.6;
/** The hips' height at time `t`, a jump of 400 px every 1.6 s from the bed at y = 700. */
const hipsAt = (t: number) => {
  const u = (t % JUMP_S) / JUMP_S;
  return 700 - 400 * 4 * u * (1 - u);
};
const times = (seconds: number, fps: number) => Array.from({ length: Math.round(seconds * fps) }, (_, i) => i / fps);
const share = (t: Track | null, frames: Seen[][], who: (s: Seen) => boolean) =>
  frames.filter((_, i) => t?.seen.has(i) && who(t.seen.get(i)!)).length / frames.length;

describe('a track and the sizes of people', () => {
  // The jumper leaves the picture when somebody small, far behind, walks past the same place.
  const frames = Array.from({ length: 20 }, (_, i) => [i < 10 ? person(500, 600, 200) : person(505, 640, 40)]);

  it('goes on with somebody much smaller only when no range of sizes is asked', () => {
    expect(linkTracks(frames, 10)).toHaveLength(1);
    expect(linkTracks(frames, 10, 3).map((t) => t.seen.size)).toEqual([10, 10]);
    // Folded, the same person is smaller for a while.
    const folds = frames.map((_, i) => [person(500, 600, i % 10 > 5 ? 90 : 200)]);
    expect(linkTracks(folds, 10, 3)).toHaveLength(1);
  });
});

describe.each([8, 10])('the jumper as a chain, at %i fps', (fps) => {
  // A competition: the judge sits behind the bed, and hides the athlete's box around each contact.
  const judge = () => person(505, 690, 80);
  const competition = times(16, fps).map((t) => {
    const y = hipsAt(t);
    return y > 560 ? [judge()] : [judge(), person(500, y)];
  });
  const isJudge = (s: Seen) => hipCentre(s).x === 505;

  it('sets the judge apart and not the athlete', () => {
    const still = stillPeople(competition, fps);
    competition.forEach((people, i) => people.forEach((s) => expect(still[i].has(s)).toBe(isJudge(s))));
  });

  it('follows the athlete from flight to flight, without the judge', () => {
    const jumper = chooseJumper(competition, linkTracks(competition, fps), HEIGHT, fps);
    const flying = competition.filter((people) => people.length === 2).length / competition.length;
    expect(share(jumper, competition, (s) => !isJudge(s))).toBeCloseTo(flying, 5);
    expect(travel(jumper!, HEIGHT, fps)).toBeGreaterThan(0);
  });

  it('keeps the first choice when the athlete is seen all along', () => {
    const club = times(10, fps).map((t) => [person(200, 650), person(500, hipsAt(t))]);
    const tracks = linkTracks(club, fps);
    const first = pickJumper(tracks, null, HEIGHT, fps)!;
    expect([...chooseJumper(club, tracks, HEIGHT, fps)!.seen]).toEqual([...first.seen]);
  });

  it('does not chain an athlete of the next trampoline', () => {
    const frames = times(12, fps).map((t) => (t < 6 ? [person(500, hipsAt(t))] : [person(900, hipsAt(t))]));
    const chain = bestChain(linkTracks(frames, fps), HEIGHT, fps)!;
    expect(new Set([...chain.seen.values()].map((s) => hipCentre(s).x)).size).toBe(1);
  });

  it('goes on when the track of the last flight overlaps the next one, or ends on a part of the body', () => {
    const track = (id: number, from: number, to: number, y: (t: number) => number, last?: Seen): Track => ({
      id,
      seen: new Map(
        times(12, fps).flatMap((t, i) =>
          t < from || t >= to ? [] : [[i, last && t + 1 / fps >= to ? last : person(500, y(t))] as [number, Seen]],
        ),
      ),
    });
    const end = (t: Track) => Math.max(...t.seen.keys()) / fps;
    // The first track stays half a second too long, on somebody who stands there.
    const slipped = track(1, 0, 6.5, (t) => (t < 6 ? hipsAt(t) : 690));
    const next = track(2, 6, 12, hipsAt);
    const chain = bestChain([slipped, next], HEIGHT, fps)!;
    expect(end(chain)).toBeGreaterThan(11.5);
    expect(Math.min(...chain.seen.keys())).toBe(0);
    // Only an arm is boxed before the loss.
    const arm = person(500, hipsAt(5.9), 20);
    const cut = bestChain([track(1, 0, 6, hipsAt, arm), track(2, 6.3, 12, hipsAt)], HEIGHT, fps)!;
    expect(end(cut)).toBeGreaterThan(11.5);
    expect(Math.min(...cut.seen.keys())).toBe(0);
  });

  it('prefers an athlete filmed from near, who rises by less than their size, to somebody who stands', () => {
    const near = times(12, fps).map((t) => [person(200, 700, 200), person(500, hipsAt(t), 440)]);
    const chain = bestChain(linkTracks(near, fps), HEIGHT, fps);
    expect(share(chain, near, (s) => hipCentre(s).x === 500)).toBe(1);
  });
});

it('finds no one in an empty clip', () => {
  expect(chooseJumper([], [], HEIGHT, 10)).toBeNull();
  expect(chooseJumper([[], []], [], HEIGHT, 10)).toBeNull();
});

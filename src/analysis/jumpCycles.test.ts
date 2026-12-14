import { describe, expect, it } from 'vitest';
import {
  DEFAULT_JUMP_OPTIONS,
  completeHalfFlights,
  detectJumps,
  extendEndsIntoGaps,
  GRAVITY,
  JUMP_PHASES,
  orientationAtEnd,
  PHASE,
  riseFromFlightTime,
  type JumpInput,
} from './jumpCycles';
import { localPolyFit, oddWindow } from './signal';
import { makeRng, syntheticRoutine, type RoutineOptions } from './testTracks';

/** Builds detector input from ground-truth pelvis motion, computing vy the same way the app does. */
function inputFrom(opts: RoutineOptions, noiseM = 0, seed = 5, crop?: [number, number]) {
  const { track, truth } = syntheticRoutine(opts);
  const fps = track.fps;
  const rnd = makeRng(seed);
  let height = Float64Array.from(truth.hipHeightM, (h) => h + noiseM * rnd());
  let x = Float64Array.from(truth.hipX, (px) => px / 100);
  let orientation = Float64Array.from(truth.angleDeg);
  let time = Float64Array.from(track.times);
  if (crop) {
    height = height.slice(crop[0], crop[1]);
    x = x.slice(crop[0], crop[1]);
    orientation = orientation.slice(crop[0], crop[1]);
    time = time.slice(crop[0], crop[1]);
  }
  const vy = localPolyFit(height, oddWindow(0.2, fps)).slope.map((s) => s * fps);
  const input: JumpInput = { fps, time, height, vy, x, orientation };
  return { input, truth, fps };
}

const near = (a: number | null, b: number, tol: number) => {
  expect(a).not.toBeNull();
  expect(Math.abs(a! - b)).toBeLessThanOrEqual(tol);
};

describe('detectJumps', () => {
  const routine: RoutineOptions = { jumps: [{ v0: 4 }, { v0: 5.5 }, { v0: 4.5 }] };

  it('finds every takeoff, apex and landing within a frame or two (30 fps)', () => {
    const { input, truth, fps } = inputFrom(routine);
    const { cycles } = detectJumps(input);
    expect(cycles).toHaveLength(3);
    const tol = 1.5 / fps; // 50 ms
    cycles.forEach((c, k) => {
      near(c.takeoffTimeS, truth.takeoff[k], tol);
      near(c.apexTimeS, truth.apex[k], 0.5 / fps);
      near(c.landingTimeS, truth.landing[k], tol);
      expect(c.complete).toBe(true);
    });
  });

  it('gives the same accuracy at 60 fps (the limit is the bed-contact model, not the frame rate)', () => {
    const { input, truth } = inputFrom({ ...routine, fps: 60 });
    const { cycles } = detectJumps(input);
    cycles.forEach((c, k) => {
      near(c.takeoffTimeS, truth.takeoff[k], 0.04);
      near(c.landingTimeS, truth.landing[k], 0.04);
    });
  });

  it('computes flight time, time to apex, height gained and velocity', () => {
    const { input, truth } = inputFrom(routine);
    const { cycles } = detectJumps(input);
    cycles.forEach((c, k) => {
      expect(Math.abs(c.flightTimeS! / truth.flight[k] - 1)).toBeLessThan(0.05);
      expect(Math.abs(c.timeToApexS! / (truth.flight[k] / 2) - 1)).toBeLessThan(0.1);
      expect(Math.abs(c.riseM! / truth.rise[k] - 1)).toBeLessThan(0.15);
      expect(Math.abs(c.apexHeightM - truth.rise[k])).toBeLessThan(0.04); // takeoff is at the standing level (0)
      const v0 = routine.jumps[k].v0;
      expect(Math.abs(c.ballisticTakeoffVyMps! / v0 - 1)).toBeLessThan(0.1);
      expect(c.takeoffVyMps!).toBeGreaterThan(v0 * 0.8);
      expect(c.takeoffVyMps!).toBeLessThan(v0 * 1.15);
      expect(c.landingVyMps!).toBeLessThan(-v0 * 0.8);
    });
  });

  it('the free-fall check reads ~9.81 when the scale is right', () => {
    const { input } = inputFrom(routine);
    for (const c of detectJumps(input).cycles) expect(Math.abs(c.impliedGravityMps2! / GRAVITY - 1)).toBeLessThan(0.03);
  });

  it('exposes a scale error through the free-fall check', () => {
    const { input } = inputFrom(routine);
    const stretched = { ...input, height: input.height.map((h) => h * 1.2), vy: input.vy.map((v) => v * 1.2) };
    for (const c of detectJumps(stretched).cycles)
      expect(Math.abs(c.impliedGravityMps2! / GRAVITY - 1.2)).toBeLessThan(0.04);
  });

  it('still works with 1.5 cm of noise on the height', () => {
    const { input, truth } = inputFrom(routine, 0.015);
    const { cycles } = detectJumps(input);
    expect(cycles).toHaveLength(3);
    cycles.forEach((c, k) => {
      near(c.takeoffTimeS, truth.takeoff[k], 0.07);
      near(c.landingTimeS, truth.landing[k], 0.07);
      expect(Math.abs(c.riseM! / truth.rise[k] - 1)).toBeLessThan(0.2);
      expect(Math.abs(c.flightTimeS! / truth.flight[k] - 1)).toBeLessThan(0.06);
    });
  });

  it('ignores small hops but keeps real jumps', () => {
    const { input } = inputFrom({ jumps: [{ v0: 1.6 }, { v0: 4.5 }, { v0: 1.6 }] });
    expect(detectJumps(input).cycles).toHaveLength(1);
  });

  it('labels every frame with exactly one takeoff, apex and landing per jump, in order', () => {
    const { input } = inputFrom(routine);
    const { phase, cycles, cycleIndex } = detectJumps(input);
    const count = (p: keyof typeof PHASE) => Array.from(phase).filter((v) => v === PHASE[p]).length;
    expect(count('takeoff')).toBe(3);
    expect(count('apex')).toBe(3);
    expect(count('landing')).toBe(3);
    const c = cycles[1];
    expect(JUMP_PHASES[phase[c.takeoff!]]).toBe('takeoff');
    expect(JUMP_PHASES[phase[c.takeoff! + 1]]).toBe('ascent');
    expect(JUMP_PHASES[phase[c.apex - 1]]).toBe('ascent');
    expect(JUMP_PHASES[phase[c.apex]]).toBe('apex');
    expect(JUMP_PHASES[phase[c.apex + 1]]).toBe('descent');
    expect(JUMP_PHASES[phase[c.landing!]]).toBe('landing');
    expect(JUMP_PHASES[phase[c.landing! + 1]]).toBe('ground');
    expect(JUMP_PHASES[phase[0]]).toBe('ground');
    expect(cycleIndex[c.apex]).toBe(1);
    expect(cycleIndex[0]).toBe(-1);
  });

  it('reports a jump that is cut off at the start or the end, without inventing events', () => {
    const { input, truth, fps } = inputFrom(routine);
    const midAscent = Math.round((truth.takeoff[0] + 0.1) * fps);
    const midDescent = Math.round((truth.apex[2] + 0.3) * fps);
    const cut = inputFrom(routine, 0, 5, [midAscent, midDescent]);
    const { cycles, phase } = detectJumps(cut.input);
    expect(cycles).toHaveLength(3);
    expect(cycles[0].takeoff).toBeNull();
    expect(cycles[0].complete).toBe(false);
    expect(cycles[0].flightTimeS).toBeNull();
    expect(cycles[2].landing).toBeNull();
    expect(cycles[2].horizontalDisplacementM).toBeNull();
    expect(JUMP_PHASES[phase[0]]).toBe('ascent');
    expect(JUMP_PHASES[phase[phase.length - 1]]).toBe('descent');
    expect(cycles[1].complete).toBe(true);
    void input;
  });

  describe('completeHalfFlights (factory issue #36)', () => {
    /** The routine's flights as read, with the second one's takeoff (or landing) lost, as when the athlete is missed near the bed. */
    function lost(end: 'takeoff' | 'landing') {
      const { input } = inputFrom(routine);
      const read = detectJumps(input, { completeHalfFlights: false }).cycles;
      const cycles = read.map((c) => ({ ...c }));
      cycles[1] = {
        ...cycles[1],
        [end]: null,
        [`${end}TimeS`]: null,
        [`${end}HeightM`]: null,
        flightTimeS: null,
        rotationDeg: null,
        turns: null,
        complete: false,
      };
      return { input, read, cycles };
    }

    it('gives a lost takeoff back, as far before the apex as the landing is after it', () => {
      const { input, read, cycles } = lost('takeoff');
      completeHalfFlights(cycles, input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      expect(cycles[1].complete).toBe(true);
      near(cycles[1].takeoffTimeS, read[1].takeoffTimeS!, 0.03);
      near(cycles[1].flightTimeS, read[1].flightTimeS!, 0.03);
      near(cycles[1].turns, read[1].turns!, 0.05);
      expect(cycles[1].takeoffHeightM).toBe(cycles[1].landingHeightM);
      expect(cycles[1].takeoff).toBeLessThan(cycles[1].apex);
    });

    it('gives a lost landing back the same way', () => {
      const { input, read, cycles } = lost('landing');
      completeHalfFlights(cycles, input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      expect(cycles[1].complete).toBe(true);
      near(cycles[1].landingTimeS, read[1].landingTimeS!, 0.03);
    });

    it('leaves the flight as it was when the new end would run into the jump next to it, or the flight would be too long, or the neighbour lacks its end, or the fit is not plausible', () => {
      const a = lost('takeoff');
      a.cycles[0] = { ...a.cycles[0], landingTimeS: a.read[1].takeoffTimeS! - 0.05 };
      completeHalfFlights(a.cycles, a.input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      expect(a.cycles[1].complete).toBe(false);
      const b = lost('takeoff');
      completeHalfFlights(b.cycles, b.input, 0.5);
      expect(b.cycles[1].complete).toBe(false);
      const c = lost('takeoff');
      c.cycles[0] = { ...c.cycles[0], landingTimeS: null };
      completeHalfFlights(c.cycles, c.input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      expect(c.cycles[1].complete).toBe(false);
      const d = lost('takeoff');
      d.cycles[1] = { ...d.cycles[1], impliedGravityMps2: 2 };
      completeHalfFlights(d.cycles, d.input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      expect(d.cycles[1].complete).toBe(false);
    });

    it('does not complete a flight cut off by the start or the end of the clip', () => {
      const { truth, fps } = inputFrom(routine);
      const cut = inputFrom(routine, 0, 5, [
        Math.round((truth.takeoff[0] + 0.1) * fps),
        Math.round((truth.apex[2] + 0.3) * fps),
      ]);
      const { cycles } = detectJumps(cut.input);
      expect(cycles[0].complete).toBe(false);
      expect(cycles[2].complete).toBe(false);
    });
  });

  describe('orientation at the ends of a flight (factory experiment tours-extremites)', () => {
    const t = Float64Array.from({ length: 31 }, (_, i) => i / 30); // 1 s at 30 fps
    const line = (i: number) => 100 + 600 * (i / 30); // 600 °/s
    const withGap = (from: number, to: number) =>
      Float64Array.from(t, (_, i) => (i >= from && i <= to ? NaN : line(i)));

    it('reads the orientation where it is known', () => {
      expect(orientationAtEnd(t, withGap(-1, -1), 0.5, 1, 0.3)).toBeCloseTo(400, 6);
    });

    it('carries the line read inside the flight to an end where the athlete was not read', () => {
      // Takeoff at 0.1 s, apex at 1 s, nothing read up to 0.2 s.
      near(orientationAtEnd(t, withGap(0, 6), 0.1, 1, 0.3), line(3), 1);
      // Landing at 0.9 s, apex at 0 s, nothing read after 0.8 s.
      near(orientationAtEnd(t, withGap(24, 30), 0.9, 0, 0.3), line(27), 1);
    });

    it('holds a near sample without enough for a line, and gives up beyond', () => {
      const one = Float64Array.from(t, (_, i) => (i === 5 ? line(5) : NaN));
      expect(orientationAtEnd(t, one, 0.1, 1, 0)).toBeNull(); // reach 0: unknown, as before
      expect(orientationAtEnd(t, one, 0.1, 1, 0.3)).toBe(line(5)); // 0.067 s away
      expect(orientationAtEnd(t, one, 0.02, 1, 0.3)).toBeNull(); // 0.15 s away
    });

    it('does not look past the reach, the apex, or at all when the reach is 0', () => {
      const far = Float64Array.from(t, (_, i) => (i >= 15 ? line(i) : NaN));
      expect(orientationAtEnd(t, far, 0.1, 1, 0.3)).toBeNull(); // first sample 0.4 s away
      expect(orientationAtEnd(t, withGap(0, 6), 0.1, 0.15, 0.3)).toBeNull(); // apex before any sample
      expect(orientationAtEnd(t, withGap(0, 6), 0.1, 1, 0)).toBeNull();
    });

    it('gives the turns of a somersault whose takeoff and landing were not read', () => {
      const flips: RoutineOptions = { jumps: [{ v0: 4 }, { v0: 5.5, turns: 1.25 }, { v0: 4.5 }] };
      const { input, truth } = inputFrom(flips);
      const orientation = Float64Array.from(input.orientation);
      for (const end of [truth.takeoff[1], truth.landing[1]])
        input.time.forEach((tt, i) => {
          if (Math.abs(tt - end) <= 0.12) orientation[i] = NaN;
        });
      const lostEnds = { ...input, orientation };
      expect(detectJumps(lostEnds, { endOrientationReachS: 0 }).cycles[1].turns).toBeNull();
      near(detectJumps(lostEnds).cycles[1].turns, 1.25, 0.1);
      near(detectJumps(input).cycles[1].turns, 1.25, 0.05);
    });
  });

  describe('ends carried down the parabola to the bed (factory experiment extremites-parabole)', () => {
    const four: RoutineOptions = { jumps: [{ v0: 7 }, { v0: 7.5 }, { v0: 7.5 }, { v0: 7 }] };
    const five: RoutineOptions = { jumps: [{ v0: 7 }, { v0: 7.5 }, { v0: 8 }, { v0: 7.5 }, { v0: 7 }] };

    /** The routine with the athlete lost from `before` s before the landing of flight `k` to `after` s after the next takeoff. */
    function lostAround(k: number, before = 0.3, after = 0.3, keep?: (t: number) => boolean) {
      const { input, truth, fps } = inputFrom(four);
      const from = truth.landing[k] - before;
      const to = truth.takeoff[k + 1] + after;
      const height = Float64Array.from(input.height, (h, i) =>
        input.time[i] >= from && input.time[i] <= to && !keep?.(input.time[i]) ? NaN : h,
      );
      const vy = localPolyFit(height, oddWindow(0.2, fps)).slope.map((v) => v * fps);
      return { input: { ...input, height, vy }, truth };
    }

    it('gives back a flight whose two bed contacts were missed, and the time lost next to them', () => {
      const { input, truth, fps } = inputFrom(five);
      const lost = (t: number) => [1, 2].some((k) => t >= truth.landing[k] - 0.3 && t <= truth.takeoff[k + 1] + 0.3);
      const height = Float64Array.from(input.height, (h, i) => (lost(input.time[i]) ? NaN : h));
      const vy = localPolyFit(height, oddWindow(0.2, fps)).slope.map((v) => v * fps);
      const gappy = { ...input, height, vy };
      const before = detectJumps(gappy, { extendEndsIntoGaps: false }).cycles;
      const after = detectJumps(gappy).cycles;
      // Without it, the middle flight runs from the first sample seen to the last: 0.6 s short.
      expect(before[2].flightTimeS!).toBeLessThan(truth.flight[2] - 0.4);
      for (const k of [1, 2, 3]) {
        near(after[k].takeoffTimeS, truth.takeoff[k], 0.06);
        near(after[k].landingTimeS, truth.landing[k], 0.06);
      }
      // The ends whose contact was seen do not move.
      expect(after[0].flightTimeS).toBe(before[0].flightTimeS);
      expect(after[4].flightTimeS).toBe(before[4].flightTimeS);
      for (const k of [1, 2]) expect(after[k].landingTimeS!).toBeLessThan(after[k + 1].takeoffTimeS!);
    });

    it('gives both ends to a flight found from its apex only', () => {
      const { input, truth } = lostAround(1);
      const cycles = detectJumps(input, { extendEndsIntoGaps: false }).cycles;
      cycles[2] = {
        ...cycles[2],
        takeoff: null,
        landing: null,
        takeoffTimeS: null,
        landingTimeS: null,
        flightTimeS: null,
        turns: null,
        rotationDeg: null,
        complete: false,
      };
      extendEndsIntoGaps(cycles, input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      expect(cycles[2].complete).toBe(true);
      near(cycles[2].takeoffTimeS, truth.takeoff[2], 0.06);
      near(cycles[2].flightTimeS, truth.flight[2], 0.1);
      expect(cycles[2].takeoff).toBeLessThan(cycles[2].apex);
      expect(cycles[2].landing).toBeGreaterThan(cycles[2].apex);
    });

    it('carries a lost end that was read too high in the air back down to the bed', () => {
      const { input, truth } = lostAround(1);
      const cycles = detectJumps(input, { extendEndsIntoGaps: false }).cycles;
      // As read in competition shots: the landing put at the last sample seen, 0.25 s before the bed.
      cycles[1] = { ...cycles[1], landingTimeS: truth.landing[1] - 0.25, flightTimeS: truth.flight[1] - 0.25 };
      extendEndsIntoGaps(cycles, input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      near(cycles[1].landingTimeS, truth.landing[1], 0.06);
      near(cycles[1].flightTimeS, truth.flight[1], 0.08);
      expect(cycles[1].landingTimeS!).toBeLessThan(cycles[2].takeoffTimeS!);
    });

    it('changes nothing on a clip read through', () => {
      const { input } = inputFrom(four);
      const a = detectJumps(input, { extendEndsIntoGaps: false }).cycles;
      const b = detectJumps(input).cycles;
      expect(b.map((c) => [c.takeoffTimeS, c.landingTimeS])).toEqual(a.map((c) => [c.takeoffTimeS, c.landingTimeS]));
    });

    it('does nothing without enough ends whose contact was seen', () => {
      const { input } = lostAround(1);
      const cycles = detectJumps(input, { extendEndsIntoGaps: false }).cycles.slice(1, 3);
      const copy = cycles.map((c) => ({ ...c }));
      extendEndsIntoGaps(cycles, input, DEFAULT_JUMP_OPTIONS.maxFlightS);
      expect(cycles).toEqual(copy);
    });

    it('never carries an end past the athlete read on the bed', () => {
      const { truth } = lostAround(1);
      const bottom = (truth.landing[1] + truth.takeoff[2]) / 2;
      const { input } = lostAround(1, 0.3, 0.3, (t) => Math.abs(t - bottom) < 0.02);
      const after = detectJumps(input).cycles;
      expect(after[1].landingTimeS!).toBeLessThanOrEqual(bottom + 1e-9);
      expect(after[2].takeoffTimeS!).toBeGreaterThanOrEqual(bottom - 1e-9);
    });
  });

  it('reports nothing for a clip without jumps', () => {
    const { input } = inputFrom({ jumps: [] });
    const r = detectJumps(input);
    expect(r.cycles).toHaveLength(0);
    expect(Array.from(r.phase).every((p) => p === PHASE.ground)).toBe(true);
  });

  it('measures horizontal displacement between takeoff and landing', () => {
    const { input } = inputFrom({
      jumps: [
        { v0: 5, driftM: 0.8 },
        { v0: 5, driftM: -0.5 },
      ],
    });
    const { cycles } = detectJumps(input);
    near(cycles[0].horizontalDisplacementM, 0.8, 0.08);
    near(cycles[1].horizontalDisplacementM, -0.5, 0.08);
  });

  it('counts somersaults from the continuous orientation, to the nearest quarter turn', () => {
    const { input } = inputFrom({
      jumps: [
        { v0: 5, turns: 2 },
        { v0: 5, turns: 1.5 },
        { v0: 5, turns: -1 },
        { v0: 5, turns: 0.9 },
        { v0: 5, turns: 0.5 },
      ],
    });
    const { cycles } = detectJumps(input);
    expect(cycles).toHaveLength(5);
    expect(cycles.map((c) => c.quarterTurns)).toEqual([8, 6, -4, 4, 2]);
    expect(cycles.map((c) => c.completedRotations)).toEqual([2, 1, -1, 1, 0]);
    near(cycles[0].turns, 2, 0.1);
  });

  it('runs a live rotation counter that resets at takeoff and freezes at landing', () => {
    const { input } = inputFrom({
      jumps: [
        { v0: 5, turns: 1 },
        { v0: 5, turns: 2 },
      ],
    });
    const r = detectJumps(input);
    const [a, b] = r.cycles;
    expect(r.turnsSinceTakeoff[a.apex]).toBeGreaterThan(0.4);
    expect(r.turnsSinceTakeoff[a.apex]).toBeLessThan(0.6);
    expect(r.completedRotations[a.landing!]).toBe(1);
    expect(r.turnsSinceTakeoff[a.landing! + 3]).toBeCloseTo(r.turnsSinceTakeoff[a.landing!], 9); // frozen after landing
    expect(Math.abs(r.turnsSinceTakeoff[b.takeoff!])).toBeLessThan(0.05); // reset
    expect(r.completedRotations[b.landing!]).toBe(2);
    expect(Number.isNaN(r.turnsSinceTakeoff[0])).toBe(true); // before any takeoff
  });
});

describe('the longest flight', () => {
  it('does not make one flight of two jumps when the athlete is lost high in the first', () => {
    // Three high jumps. The first one's top half is lost (a broadcast camera, a pose model that drops the athlete upside down), and
    // so is the bottom of the bed contact after it: the lowest point before the second apex is then the push-off of the first jump.
    const { input, truth, fps } = inputFrom({ jumps: [{ v0: 7.5 }, { v0: 7 }, { v0: 6.5 }] });
    const lose = (from: number, to: number) => {
      for (const s of [input.height, input.vy]) s.fill(NaN, Math.round(from * fps), Math.round(to * fps));
    };
    lose(truth.takeoff[0] + 0.3, truth.landing[0] - 0.3);
    lose(truth.landing[0] + 0.05, truth.takeoff[1] - 0.03);
    // Without a limit, the second jump's takeoff is looked for back to the first one's: a flight of over 3 s.
    const unlimited = detectJumps(input, { maxFlightS: Infinity }).cycles;
    expect(unlimited).toHaveLength(2);
    expect(unlimited[0].flightTimeS!).toBeGreaterThan(3);
    // With it, the second jump is found alone, and the first one, whose apex was never seen, is not made up.
    const { cycles } = detectJumps(input);
    expect(cycles).toHaveLength(2);
    near(cycles[0].takeoffTimeS, truth.takeoff[1], 0.05);
    near(cycles[0].landingTimeS, truth.landing[1], 0.05);
    expect(cycles[1].flightTimeS).toBe(unlimited[1].flightTimeS);
  });

  it('drops a flight longer than the limit when no bed contact lies near its apex', () => {
    // The limit set below the middle jump (1.12 s): its takeoff and landing are further from the apex than half of it.
    const { input, truth } = inputFrom({ jumps: [{ v0: 4 }, { v0: 5.5 }, { v0: 4.5 }] });
    const { cycles, cycleIndex } = detectJumps(input, { maxFlightS: 1 });
    expect(cycles.map((c) => c.index)).toEqual([0, 1]);
    near(cycles[1].apexTimeS, truth.apex[2], 0.02);
    expect(Math.max(...cycleIndex)).toBe(1);
  });

  it('leaves a slow-motion clip played at normal speed alone: all its flights are long', () => {
    // Filmed at 120 fps, played at 30: every flight lasts four times longer than it did.
    const { input } = inputFrom({ jumps: [{ v0: 4 }, { v0: 5.5 }, { v0: 4.5 }], fps: 120 });
    const slowed: JumpInput = {
      ...input,
      fps: 30,
      time: input.time.map((t) => 4 * t),
      vy: input.vy.map((v) => v / 4),
    };
    const { cycles } = detectJumps(slowed);
    expect(cycles).toHaveLength(3);
    expect(cycles.every((c) => c.flightTimeS! > DEFAULT_JUMP_OPTIONS.maxFlightS)).toBe(true);
    expect(cycles).toEqual(detectJumps(slowed, { maxFlightS: Infinity }).cycles);
  });
});

describe('riseFromFlightTime', () => {
  it('is g T² / 8: the climb takes half of the flight', () => {
    expect(riseFromFlightTime(1.6)).toBeCloseTo((GRAVITY * 1.6 ** 2) / 8, 9);
    expect(riseFromFlightTime(1)).toBeCloseTo(1.226, 3);
    expect(riseFromFlightTime(2)).toBeCloseTo(4.905, 3);
  });
  it('follows the gravity it is given', () => {
    expect(riseFromFlightTime(2, 10)).toBeCloseTo(5, 9);
  });
  it('is null when there is no flight time to go on', () => {
    expect(riseFromFlightTime(null)).toBeNull();
    expect(riseFromFlightTime(undefined)).toBeNull();
    expect(riseFromFlightTime(NaN)).toBeNull();
    expect(riseFromFlightTime(0)).toBeNull();
    expect(riseFromFlightTime(-1)).toBeNull();
  });
  it('matches the rise of the simulated jumps', () => {
    const { input, truth } = inputFrom({ jumps: [{ v0: 4 }, { v0: 5.5 }, { v0: 4.5 }] });
    detectJumps(input).cycles.forEach((c, k) => {
      if (c.flightTimeS !== null)
        expect(Math.abs(riseFromFlightTime(c.flightTimeS)! / truth.rise[k] - 1)).toBeLessThan(0.1);
    });
  });
});

import { describe, expect, it } from 'vitest';
import { boxAt, flightWindows, inSpans, jumperSeries, type Sighting } from './flightReread';
import type { Seen } from './jumperTracks';

/** Hips at `y` (pixels, y down) in a box 100 px tall. */
const seen = (y: number, x = 100): Seen => {
  const points = Array.from({ length: 33 }, () => ({ x, y, visibility: 1 }));
  return { box: { x1: x - 30, y1: y - 50, x2: x + 30, y2: y + 50 }, points };
};

describe('flightWindows', () => {
  // 10 samples a second: on the bed (y = 500) for 0.5 s, then up to 0.6 heights above it and down again, twice.
  const times = Array.from({ length: 40 }, (_, i) => i / 10);
  const height = (t: number) => {
    const u = t % 2;
    return u < 0.5 ? 0 : Math.max(0, 60 * Math.sin(((u - 0.5) / 1.5) * Math.PI));
  };
  const hips = times.map((t) => 500 - height(t));
  const boxes = times.map(() => 100);

  it('finds each flight, widened by a sample on both sides', () => {
    const spans = flightWindows(times, hips, boxes);
    expect(spans).toHaveLength(2);
    // Airborne (above 15 px) from the sample at 0.7 s to the one at 1.8 s; the span takes one sample more on both sides.
    expect(spans[0][0]).toBeCloseTo(0.6, 5);
    expect(spans[0][1]).toBeCloseTo(1.9, 5);
    expect(spans[1][0]).toBeCloseTo(2.6, 5);
    expect(inSpans(spans, 1.2)).toBe(true);
    expect(inSpans(spans, 0.2)).toBe(false);
  });

  it('finds nothing on a jumper who stays on the bed, or without sightings', () => {
    expect(
      flightWindows(
        times,
        times.map(() => 500),
        boxes,
      ),
    ).toEqual([]);
    expect(
      flightWindows(
        times,
        times.map(() => null),
        [],
      ),
    ).toEqual([]);
  });

  it('ignores the frames where the jumper was not seen', () => {
    const holes = hips.map((y, i) => (i % 3 === 0 ? null : y));
    expect(flightWindows(times, holes, boxes)).toHaveLength(2);
  });
});

describe('boxAt', () => {
  const sightings: Sighting[] = [
    { t: 0, box: { x1: 400, y1: 400, x2: 500, y2: 600 } },
    { t: 0.1, box: { x1: 500, y1: 400, x2: 600, y2: 600 } },
    { t: 1, box: { x1: 500, y1: 400, x2: 600, y2: 600 } },
  ];

  it('interpolates between the sightings around the time and makes a square of the larger side', () => {
    const box = boxAt(sightings, 0.05, 1000, 1000)!;
    expect((box.x1 + box.x2) / 2).toBeCloseTo(500, 5);
    expect((box.y1 + box.y2) / 2).toBeCloseTo(500, 5);
    expect(box.x2 - box.x1).toBeCloseTo(box.y2 - box.y1, 5);
    expect(box.y2 - box.y1).toBeGreaterThan(200);
  });

  it('keeps the box inside the picture', () => {
    const box = boxAt(sightings, 0, 520, 560)!;
    expect(box.x1).toBeGreaterThan(300);
    expect(box.x2).toBe(520);
    expect(box.y2).toBe(560);
  });

  it('gives nothing across a long gap or past the last sighting', () => {
    expect(boxAt(sightings, 0.5, 1000, 1000)).toBeNull();
    expect(boxAt(sightings, 1.5, 1000, 1000)).toBeNull();
  });
});

describe('jumperSeries', () => {
  it('takes the boxes from the picture and the hips from the gym', () => {
    const gym = seen(400);
    const picture = seen(420, 300);
    const series = jumperSeries(new Map([[1, gym]]), new Map([[gym, picture]]), [0, 0.1, 0.2]);
    expect(series.hips).toEqual([null, 400, null]);
    expect(series.sightings).toEqual([{ t: 0.1, box: picture.box }]);
    expect(series.boxHeights).toEqual([100]);
  });
});

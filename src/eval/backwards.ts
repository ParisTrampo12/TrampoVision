import type { PoseSeries } from '../analysis/timeSeries';

/**
 * A saved pose series played from its end to its beginning (tools/nommage, what the coaches' notes teach twice): a flight is the same
 * parabola both ways, a back somersault becomes a front one, and going down to the seat becomes getting up from it. Only what reading it
 * again takes is kept: the poses, their times and the settings. A time `t` of the original is `ends - t` here.
 */
export function backwards(text: string): { series: string; ends: number } {
  const { schema, version, source, settings, calibration, frames, raw } = JSON.parse(text) as PoseSeries;
  const ends = frames.length ? frames[0].t + frames[frames.length - 1].t : 0;
  const series = JSON.stringify({
    schema,
    version,
    source,
    settings,
    calibration,
    frames: frames.map(({ t }) => ({ t: ends - t })).reverse(),
    raw: [...raw].reverse(),
  });
  return { series, ends };
}

import { seriesRecords } from '../dataset/seriesRecords';
import { flightAt } from '../ultra/classifier';
import { routineOfTrack } from '../ultra/fromTrack';
import { backwards } from './backwards';
import { bedPostures, trunkOf } from './bedPosture';
import { bodyTurns } from './bodyTurn';
import { flightTurns } from './flightTurn';
import { hasPiste, propositionOf } from './notationPistes';
import { namedByBoth } from './routineNames';

/**
 * What the app measures of every jump of a saved pose series (issue #53, E2), for the classifier of tools/nommage/classifieur.py. `whole`: with
 * the whole routine read by the ultra mode, which takes most of the time; without it, `vol` is null.
 */
export function jumpTraits(series: string, videoId: string, whole = true): { apexS: number }[] {
  const { records, track, result, shape } = seriesRecords(series, videoId, true);
  const routine = whole ? routineOfTrack(track, result) : null;
  const jumps = records.map((r) => r.timestamps);
  const postures = bedPostures(track.frames, track.fps, jumps);
  const trunk = trunkOf(track.frames);
  const vrilles = bodyTurns(track.frames, track.fps, trunk, jumps);
  const tours = flightTurns(result, shape, track.frames, track.fps, trunk, jumps);
  return records.map((r, i) => {
    const { elementId: _, ...regles } = propositionOf(r.prediction);
    const { apexS } = r.timestamps;
    const vol = routine && flightAt(routine, apexS);
    return {
      apexS,
      regles,
      ensemble: hasPiste(regles) ? namedByBoth(regles, vol) : [],
      vol,
      traits: r.features,
      suite: r.sequence,
      postures: postures[i],
      vrille: vrilles[i],
      tour: tours[i],
    };
  });
}

/** The same with the series played backwards, without the whole routine, and the apex of each jump in the series as it is (`endroitS`). */
export function jumpTraitsBackwards(text: string, videoId: string): object[] {
  const { series, ends } = backwards(text);
  return jumpTraits(series, videoId, false).map((jump) => ({ ...jump, endroitS: ends - jump.apexS }));
}

/**
 * The traits written at the end of the series they were read from, without the whole routine: `mark` is the code that read them, so that no
 * other takes them for its own.
 */
export function withTraits(series: string, videoId: string, mark: string): string {
  const end = series.lastIndexOf('}');
  return `${series.slice(0, end)},"nommage":${JSON.stringify({ empreinte: mark, sauts: jumpTraits(series, videoId, false) })}}`;
}

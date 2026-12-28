import { seriesRecords } from '../dataset/seriesRecords';
import { flightAt } from '../ultra/classifier';
import { routineOfTrack } from '../ultra/fromTrack';
import { bedPostures } from './bedPosture';
import { hasPiste, propositionOf } from './notationPistes';
import { namedByBoth } from './routineNames';

/** What the app measures of every jump of a saved pose series (issue #53, E2), for the classifier of tools/nommage/classifieur.py. */
export function jumpTraits(series: string, videoId: string): object[] {
  const { records, track, result } = seriesRecords(series, videoId);
  const routine = routineOfTrack(track, result);
  const postures = bedPostures(
    track.frames,
    track.fps,
    records.map((r) => r.timestamps),
  );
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
    };
  });
}

/** The traits written at the end of the series they were read from: `mark` is the code that read them, so that no other takes them for its own. */
export function withTraits(series: string, videoId: string, mark: string): string {
  const end = series.lastIndexOf('}');
  return `${series.slice(0, end)},"nommage":${JSON.stringify({ empreinte: mark, sauts: jumpTraits(series, videoId) })}}`;
}

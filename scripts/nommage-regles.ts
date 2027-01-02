/**
 * The jumps of the asked videos for the factory (issue #53, tools/nommage/README.md): the current rules of the app on the pose
 * series, and the routine decoder of the ultra mode on the same poses, which reads all the flights together (issue #54, src/eval/routineNames.ts).
 * Called by tools/nommage/nommer.py, not by hand:
 *   npx vite-node scripts/nommage-regles.ts --demande demande.json --sortie predictions.json
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { seriesRecords } from '../src/dataset/seriesRecords';
import { hasPiste, propositionOf } from '../src/eval/notationPistes';
import { namedByBoth } from '../src/eval/routineNames';
import { flightAt } from '../src/ultra/classifier';
import { routineOfTrack } from '../src/ultra/fromTrack';

const args = process.argv.slice(2);
const flag = (name: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const demande = flag('--demande');
const sortie = flag('--sortie');
if (!demande || !sortie) {
  console.error('usage: nommage-regles --demande demande.json --sortie predictions.json');
  process.exit(2);
}

const { videos } = JSON.parse(readFileSync(demande, 'utf8')) as { videos: { videoId: string; poses: string }[] };
const out: Record<string, { sauts: { apexS: number; propositions: object[] }[] }> = {};
for (const { videoId, poses } of videos) {
  try {
    const { records, track, result } = seriesRecords(readFileSync(poses, 'utf8'), videoId, true);
    const routine = routineOfTrack(track, result);
    out[videoId] = {
      sauts: records.map((r) => {
        const { elementId: _, ...rules } = propositionOf(r.prediction);
        const { apexS } = r.timestamps;
        return { apexS, propositions: hasPiste(rules) ? namedByBoth(rules, routine && flightAt(routine, apexS)) : [] };
      }),
    };
  } catch (e) {
    // Left out: the judge counts the video as not analyzed.
    console.error(`${videoId}: not read (${e instanceof Error ? e.message : String(e)})`);
  }
}
writeFileSync(sortie, JSON.stringify({ videos: out }) + '\n');

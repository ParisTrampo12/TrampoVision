/**
 * The current rules of the app as the factory's starting point (issue #53, tools/nommage/README.md): reads the pose series of
 * the asked videos again with the current code and writes every jump found with its proposed skill. Called by
 * tools/nommage/nommer.py, not by hand:
 *   npx vite-node scripts/nommage-regles.ts --demande demande.json --sortie predictions.json
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { seriesRecords } from '../src/dataset/seriesRecords';
import { hasPiste, propositionOf } from '../src/eval/notationPistes';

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
    const { records } = seriesRecords(readFileSync(poses, 'utf8'), videoId);
    out[videoId] = {
      sauts: records.map((r) => {
        const { elementId: _, ...fields } = propositionOf(r.prediction);
        return { apexS: r.timestamps.apexS, propositions: hasPiste(fields) ? [fields] : [] };
      }),
    };
  } catch (e) {
    // Left out: the judge counts the video as not analyzed.
    console.error(`${videoId}: not read (${e instanceof Error ? e.message : String(e)})`);
  }
}
if (videos.length > 0 && Object.keys(out).length === 0) {
  console.error('no pose series could be read');
  process.exit(1);
}
writeFileSync(sortie, JSON.stringify({ videos: out }) + '\n');

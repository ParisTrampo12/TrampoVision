/**
 * What the app measures of every jump of the given videos (issue #53, E2), for the classifier that learns from the coaches' notes
 * (tools/nommage/classifieur.py). Called by tools/nommage/nommer.py, not by hand:
 *   npx vite-node scripts/nommage-traits.ts --demande demande.json --sortie traits.json
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { seriesRecords } from '../src/dataset/seriesRecords';
import { propositionOf } from '../src/eval/notationPistes';

const args = process.argv.slice(2);
const flag = (name: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const demande = flag('--demande');
const sortie = flag('--sortie');
if (!demande || !sortie) {
  console.error('usage: nommage-traits --demande demande.json --sortie traits.json');
  process.exit(2);
}

interface Video {
  videoId: string;
  poses: string;
}
const { videos, apprentissage } = JSON.parse(readFileSync(demande, 'utf8')) as {
  videos: Video[];
  apprentissage?: Video[];
};
const out: Record<string, object[]> = {};
for (const { videoId, poses } of [...videos, ...(apprentissage ?? [])]) {
  try {
    const { records } = seriesRecords(readFileSync(poses, 'utf8'), videoId);
    out[videoId] = records.map((r) => {
      const { elementId: _, ...regles } = propositionOf(r.prediction);
      return { apexS: r.timestamps.apexS, regles, traits: r.features, suite: r.sequence };
    });
  } catch (e) {
    // Left out: nothing to learn from it, and the judge counts an asked video as not analyzed.
    console.error(`${videoId}: not read (${e instanceof Error ? e.message : String(e)})`);
  }
}
writeFileSync(sortie, JSON.stringify(out));

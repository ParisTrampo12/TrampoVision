/**
 * What the app measures of every jump of the given videos (issue #53, E2), for the classifier that learns from the coaches' notes
 * (tools/nommage/classifieur.py). Called by tools/nommage/nommer.py, not by hand:
 *   node <bundle>/traits.mjs --demande demande.json --sortie traits.json
 * `sansEnchainement`: the jumps alone, without the whole routine as the ultra mode reads it (`vol` is null), which takes most of the time.
 * A video with `envers` is read from its end to its beginning: its jumps are timed that way, and `endroitS` is their apex in the video.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { jumpTraits, jumpTraitsBackwards } from '../src/eval/jumpTraits';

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
  sansEnchainement?: boolean;
  envers?: boolean;
}
const { videos, apprentissage } = JSON.parse(readFileSync(demande, 'utf8')) as {
  videos: Video[];
  apprentissage?: Video[];
};
const out: Record<string, object[]> = {};
for (const { videoId, poses, sansEnchainement, envers } of [...videos, ...(apprentissage ?? [])]) {
  try {
    const series = readFileSync(poses, 'utf8');
    out[videoId] = envers ? jumpTraitsBackwards(series, videoId) : jumpTraits(series, videoId, !sansEnchainement);
  } catch (e) {
    // Left out: nothing to learn from it, and the judge counts an asked video as not analyzed.
    console.error(`${videoId}: not read (${e instanceof Error ? e.message : String(e)})`);
  }
}
writeFileSync(sortie, JSON.stringify(out));

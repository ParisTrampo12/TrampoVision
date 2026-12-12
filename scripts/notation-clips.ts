/**
 * Cuts one short clip per jump, for the jump rating page of the Paris Trampo 12 coach area (website issue #173):
 *   make notation-clips FILE=eval/x.dataset.json VIDEO=clip.mp4 [OUT=eval/notation-clips] [DRY_RUN=1]
 *
 * FILE can also be a pose series (`Save analysis`, or what `make base-eval` files in base/resultats/): it is analyzed again with
 * the current code, as `make eval-consistency` does, and its jumps are cut the same way.
 *
 * For every jump of the dataset (or review export) whose video is given, it writes `<out>/<videoId>-<jumpId>.mp4`: from a little
 * before takeoff to a little after landing (apex ± 1 s when they are unknown), H.264, at most 720 px high, no sound, a few seconds.
 * It also writes `<out>/clips.json`, the list the site's upload tool (`outils/notation-envoi.py` in the website repo) reads:
 *   {"clips": [{"videoId", "apexS", "jumpId", "file", "proposition": {"elementId", "somersaults", "direction", "halfTwists", "position"}}]}
 * The proposition is the app's own guess, shown to a rater only after they answered. Nothing about the athlete goes in: the video
 * is known by its anonymous id only. The clips are data: never commit them (the default output is under eval/, ignored).
 */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { basename } from 'node:path';
import { SERIES_SCHEMA } from '../src/analysis/timeSeries';
import { seriesRecords } from '../src/dataset/seriesRecords';
import { propositionOf } from '../src/eval/notationPistes';
import { parseLabelled } from '../src/eval/replay';

const MARGIN_S = 0.4;
const HALF_S = 1;

const args = process.argv.slice(2);
const valued = new Set(['--video', '--out']);
const flag = (name: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const files = args.filter((a, i) => !a.startsWith('--') && !valued.has(args[i - 1] ?? ''));
const video = flag('--video');
const outDir = flag('--out') ?? 'eval/notation-clips';
const dryRun = args.includes('--dry-run');
if (!files.length || !video) {
  console.error(
    'usage: notation-clips <dataset.json | export.ndjson | pose-series.json>... --video file.mp4 [--out eval/notation-clips] [--dry-run]',
  );
  process.exit(2);
}

function isSeries(text: string): boolean {
  try {
    return (JSON.parse(text) as { schema?: string }).schema === SERIES_SCHEMA;
  } catch {
    return false; // an ndjson export is not one JSON document
  }
}

const records = files.flatMap((f) => {
  const text = readFileSync(f, 'utf8');
  return isSeries(text)
    ? seriesRecords(text, basename(f).replace(/\.pose\.json$|\.json$/, '')).records
    : parseLabelled(text).map((j) => j.record);
});
const videoIds = [...new Set(records.map((r) => r.videoId))];
// One video file for a dataset of one video is that video; with several, the jumps of the video whose file name matches.
const mine = records.filter((r) => videoIds.length === 1 || r.source.fileName === basename(video));
if (!mine.length) {
  console.error(`No jump of ${basename(video)} in the given files.`);
  process.exit(1);
}
mkdirSync(outDir, { recursive: true });
const listPath = `${outDir}/clips.json`;
const list: { clips: Record<string, unknown>[] } = existsSync(listPath)
  ? JSON.parse(readFileSync(listPath, 'utf8'))
  : { clips: [] };
const safe = (s: string) => s.replace(/[^\w.-]/g, '_');

for (const r of mine) {
  const t = r.timestamps;
  const start = Math.max(0, (t.takeoffS ?? t.apexS - HALF_S) - MARGIN_S);
  const end = (t.landingS ?? t.apexS + HALF_S) + MARGIN_S;
  const file = `${safe(r.videoId)}-${r.jumpId}.mp4`;
  const ffmpeg = [
    '-y',
    '-v',
    'error',
    '-ss',
    start.toFixed(3),
    '-i',
    video,
    '-t',
    (end - start).toFixed(3),
    '-an',
    '-vf',
    "scale=-2:'min(720,ih)'",
    '-c:v',
    'libx264',
    '-preset',
    'slow',
    '-crf',
    '26',
    '-pix_fmt',
    'yuv420p',
    '-movflags',
    '+faststart',
    `${outDir}/${file}`,
  ];
  console.log(`${file}: ${start.toFixed(2)}–${end.toFixed(2)} s`);
  if (dryRun) continue;
  execFileSync('ffmpeg', ffmpeg, { stdio: 'inherit' });
  const entry = {
    videoId: r.videoId,
    apexS: t.apexS,
    jumpId: r.jumpId,
    file,
    proposition: propositionOf(r.prediction),
  };
  list.clips = [...list.clips.filter((c) => c.file !== file), entry];
}
if (!dryRun) writeFileSync(listPath, JSON.stringify(list, null, 2) + '\n');
console.log(dryRun ? 'Dry run: nothing written.' : `${mine.length} clip(s) in ${outDir}, list in ${listPath}.`);

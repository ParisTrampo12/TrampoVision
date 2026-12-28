/**
 * Runs the analysis, locally, over clips of the local test base and files what comes out in
 * <base>/base/resultats/<date>/: per clip the analysis the app saves (<id>.pose.json) and its label-free rotation check
 * (`make eval-consistency`: <id>.consistency.txt and .json), plus temps.csv (seconds spent per step) and resume.md.
 * The analysis is split into the steps of the pose reading the page times (src/analysis/stepTimes.ts: model, seeking, detector,
 * pose model, reread of the flights; issue #25): what is left of `analyse_s` (page and file loading, the choice of the jumper,
 * the jumps, the export) is the rest. `detection_s` is empty when the engine runs its detector inside the pose model (MediaPipe).
 *   make base-eval BASE=<folder>                       the first 5 usable clips of the manifest ("oui", then "partiel")
 *   make base-eval BASE=<folder> IDS=v012,v300          these clips
 *   make base-eval BASE=<folder> COUNT=3 MAX=20         3 clips, their first 20 s only
 *   make base-eval BASE=<folder> ENGINE=rtmpose          with another pose model (src/pose/engines.ts); SECOND=on adds the second look
 *   make base-eval BASE=<folder> ENGINE=rtmpose-humanart REREAD=on   reads the jumper again during the flights at the clip's rate
 *   make base-eval BASE=<folder> OUT=<folder>            the results in this folder instead of a new one under resultats/ (banc.py)
 * Each clip is re-encoded to H.264 in a temporary folder (deleted afterwards), opened in the real app in a headless Chromium
 * (advanced mode, Export > Save analysis), as scripts/precompute-samples.mjs does. Nothing leaves the machine: the app runs
 * without the review service and the asset host, and the browser refuses every request that is not to the local server.
 * Needs ffmpeg, `npm i --no-save playwright-core`, and Chrome or Edge (CHROME_PATH to point at another Chromium).
 */
import { spawn, spawnSync, type ChildProcess } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseManifest, pickForEval } from '../src/eval/videoBase';
import { FLIGHT_REREAD, rereadsFlights, type FlightRereadSetting } from '../src/analysis/flightReread';
import { POSE_ENGINES } from '../src/pose/engines';
import type { StepTimes } from '../src/analysis/stepTimes';
import type { PoseEngineId } from '../src/pose/types';
import { chromePath, viteCommand } from './local-browser';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const flag = (name: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const baseDir = flag('--base') ?? process.env.TRAMPOVISION_BASE;
if (!baseDir) {
  console.error(
    'usage: base-eval --base <folder> [--ids v001,v002] [--count n] [--max seconds] [--engine rtmpose] [--second on] [--reread auto|on|off] [--out <folder>] [--port 5191]   (or TRAMPOVISION_BASE=<folder>)',
  );
  process.exit(2);
}
const manifestPath = join(resolve(baseDir), 'base', 'manifeste.csv');
if (!existsSync(manifestPath)) {
  console.error(`[base-eval] no manifest at ${manifestPath}`);
  process.exit(1);
}
const ids = flag('--ids')
  ?.split(',')
  .map((s) => s.trim())
  .filter(Boolean);
const count = flag('--count') ? Number(flag('--count')) : undefined;
const maxS = flag('--max') ? Number(flag('--max')) : undefined;
const engine = flag('--engine') ?? 'mediapipe';
if (!(POSE_ENGINES as readonly string[]).includes(engine)) {
  console.error(`[base-eval] unknown engine ${engine} (${POSE_ENGINES.join(', ')})`);
  process.exit(2);
}
const second = flag('--second') ?? 'off';
if (second !== 'on' && second !== 'off') {
  console.error('[base-eval] --second on|off');
  process.exit(2);
}
// The app's default (`auto`): the flights are reread with rtmpose-humanart only (src/analysis/flightReread.ts).
const reread = flag('--reread') ?? 'auto';
if (!(FLIGHT_REREAD as readonly string[]).includes(reread)) {
  console.error('[base-eval] --reread auto|on|off');
  process.exit(2);
}
const port = flag('--port') ? Number(flag('--port')) : 5191;
if (!Number.isInteger(port) || port <= 0 || port >= 65536) {
  console.error(`[base-eval] --port ${flag('--port')}: a port number from 1 to 65535`);
  process.exit(2);
}
const origin = `http://localhost:${port}`;
const answers = () =>
  fetch(origin).then(
    (r) => r.ok,
    () => false,
  );
// A server already on the port (another session's, another worktree) would answer instead of ours: its code would be measured.
if (await answers()) {
  console.error(`[base-eval] port ${port} is taken by another server: give another one (--port, or PORT= to make)`);
  process.exit(1);
}

type Chromium = typeof import('playwright-core').chromium;
let chromium: Chromium;
try {
  ({ chromium } = await import('playwright-core'));
} catch {
  console.error('[base-eval] playwright-core is missing: run `npm i --no-save playwright-core`');
  process.exit(1);
}

const clips = pickForEval(parseManifest(readFileSync(manifestPath, 'utf8')).rows, { ids, count });
if (!clips.length) {
  console.error(
    '[base-eval] no clip to analyze (none marked "oui" or "partiel" in the manifest: give IDS; make base-add gives ids to rows without one)',
  );
  process.exit(1);
}
const commit = spawnSync('git', ['rev-parse', '--short', 'HEAD'], { cwd: root, encoding: 'utf8' }).stdout?.trim() ?? '';
// One folder per run, in local time and with the commit: two runs of one day (two versions of the code) stay side by side.
const now = new Date();
const day = now.toLocaleDateString('sv-SE'); // AAAA-MM-JJ
const run = `${day}_${now.toLocaleTimeString('sv-SE').replace(/:/g, '')}${commit ? `_${commit}` : ''}${engine === 'mediapipe' ? '' : `_${engine}`}${second === 'on' ? '_second' : ''}${rereadsFlights(reread as FlightRereadSetting, engine as PoseEngineId) ? '_reread' : ''}`;
const outDir = flag('--out') ? resolve(flag('--out')!) : join(resolve(baseDir), 'base', 'resultats', run);
mkdirSync(outDir, { recursive: true });
const work = mkdtempSync(join(tmpdir(), 'trampovision-base-'));
/** The seconds of video the analysis sees: the clip's length, or MAX when shorter; empty when the manifest does not say. */
const analyzedSeconds = (duree: string) => {
  const full = Number(duree);
  if (!duree || !Number.isFinite(full) || full <= 0) return maxS ? `${maxS} au plus` : '';
  return String(maxS ? Math.min(full, maxS) : full);
};
const secondsSince = (t: number) => Math.round((performance.now() - t) / 100) / 10;

// The app without the review service and the asset host: the models come from public/.
let server: ChildProcess | undefined;
const stop = () => {
  server?.kill();
  rmSync(work, { recursive: true, force: true });
};
process.on('exit', stop);
// Ctrl+C or a kill do not emit 'exit' by themselves: without this, the re-encoded clip would stay in the temporary folder.
for (const signal of ['SIGINT', 'SIGTERM', 'SIGHUP'] as const) process.on(signal, () => process.exit(130));
server = spawn(...viteCommand(root, port), {
  cwd: root,
  env: {
    ...process.env,
    VITE_REVIEW_API_URL: '',
    VITE_REVIEW_INGEST_TOKEN: '',
    VITE_ASSET_BASE_URL: '',
    VITE_JEV_API_URL: '',
  },
  stdio: 'ignore',
});
for (let i = 0; ; i++) {
  if (await answers()) break;
  if (i > 60) {
    console.error('[base-eval] the dev server did not start');
    process.exit(1);
  }
  await new Promise((r) => setTimeout(r, 500));
}

// The video is decoded in software: hardware decoding is not allowed on the club's server (#81).
const browser = await chromium.launch({
  executablePath: chromePath('base-eval'),
  headless: true,
  args: ['--disable-accelerated-video-decode'],
});
interface Timing {
  id: string;
  video_s: string;
  conversion_s: number;
  analyse_s: number;
  modele_s: number | '';
  lecture_s: number | '';
  detection_s: number | '';
  pose_s: number | '';
  relecture_s: number | '';
  consistance_s: number;
  statut: string;
  detail: string;
}
const timings: Timing[] = [];
const reports: string[] = [];

for (const clip of clips) {
  const t: Timing = {
    id: clip.id,
    video_s: analyzedSeconds(clip.duree_s),
    conversion_s: 0,
    analyse_s: 0,
    modele_s: '',
    lecture_s: '',
    detection_s: '',
    pose_s: '',
    relecture_s: '',
    consistance_s: 0,
    statut: 'ok',
    detail: '',
  };
  timings.push(t);
  console.log(`[base-eval] ${clip.id} (${clip.duree_s} s, ${clip.angle || 'angle ?'}): converting...`);
  const mp4 = join(work, `${clip.id}.mp4`);
  let start = performance.now();
  const ffmpeg = spawnSync(
    'ffmpeg',
    [
      '-v',
      'error',
      '-y',
      '-i',
      clip.chemin,
      ...(maxS ? ['-t', String(maxS)] : []),
      ...['-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-g', '15', '-an', '-movflags', '+faststart', mp4],
    ],
    { encoding: 'utf8' },
  );
  t.conversion_s = secondsSince(start);
  if (ffmpeg.status !== 0) {
    t.statut = 'échec conversion';
    t.detail = (ffmpeg.stderr || ffmpeg.error?.message || '').split('\n')[0];
    console.error(`[base-eval] ${clip.id}: ${t.statut}: ${t.detail}`);
    continue;
  }

  console.log(`[base-eval] ${clip.id}: analyzing...`);
  const pose = join(outDir, `${clip.id}.pose.json`);
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, locale: 'en-US' });
  // The page's errors and warnings (a model that falls back, a crash) go to the log, under the clip's name.
  page.on('console', (m) => {
    if (m.type() === 'error' || m.type() === 'warning')
      console.error(`[base-eval] ${clip.id} page ${m.type()}: ${m.text()}`);
  });
  page.on('pageerror', (e) => console.error(`[base-eval] ${clip.id} page error: ${e.message}`));
  let refused = 0;
  // Only the local server: a request elsewhere is refused and counted, so a leak shows instead of happening.
  await page.route(
    (url) => url.origin !== origin && url.protocol !== 'blob:' && url.protocol !== 'data:',
    (route) => {
      refused++;
      return route.abort();
    },
  );
  start = performance.now();
  try {
    await page.addInitScript(
      ([engine, second, reread]) => {
        localStorage.setItem('trampovision.language', 'en');
        localStorage.setItem('trampovision.advanced', 'on');
        localStorage.setItem('trampovision.reviewSync', 'off');
        localStorage.setItem('trampovision.engine', engine);
        localStorage.setItem('trampovision.second', second);
        localStorage.setItem('trampovision.flightReread', reread);
      },
      [engine, second, reread],
    );
    await page.goto(origin);
    await page.locator('input[type=file]:not([capture])').first().setInputFiles(mp4);
    await page.getByRole('button', { name: 'Analyze video' }).click({ timeout: 60_000 });
    const exportMenu = page.getByRole('button', { name: 'Export' });
    await exportMenu.waitFor({ timeout: 30 * 60_000 });
    await exportMenu.click();
    const download = page.waitForEvent('download');
    await page.getByRole('menuitem', { name: /Save analysis \(JSON\)/ }).click();
    await (await download).saveAs(pose);
    t.analyse_s = secondsSince(start);
    const steps = await page.evaluate(() => globalThis.__trampovisionSteps ?? null);
    if (steps) {
      const round = (s: number | null) => (s === null ? '' : Math.round(s * 10) / 10);
      for (const k of ['modele_s', 'lecture_s', 'detection_s', 'pose_s', 'relecture_s'] as const)
        t[k] = round((steps as StepTimes)[k]);
    }
  } catch (err) {
    t.analyse_s = secondsSince(start);
    t.statut = 'échec analyse';
    t.detail = err instanceof Error ? err.message.split('\n')[0] : String(err);
  } finally {
    await page.close();
    rmSync(mp4, { force: true });
  }
  if (refused) t.detail = `${t.detail ? `${t.detail}; ` : ''}${refused} requête(s) hors du serveur local refusée(s)`;
  if (t.statut !== 'ok') {
    console.error(`[base-eval] ${clip.id}: ${t.statut}: ${t.detail}`);
    continue;
  }

  console.log(`[base-eval] ${clip.id}: consistency...`);
  start = performance.now();
  const consistency = spawnSync(
    process.execPath,
    [
      join(root, 'node_modules', 'vite-node', 'dist', 'cli.mjs'),
      'scripts/consistency.ts',
      pose,
      '--json',
      join(outDir, `${clip.id}.consistency.json`),
    ],
    { cwd: root, encoding: 'utf8' },
  );
  t.consistance_s = secondsSince(start);
  writeFileSync(join(outDir, `${clip.id}.consistency.txt`), consistency.stdout + consistency.stderr);
  if (consistency.status !== 0) {
    t.statut = 'échec consistance';
    t.detail = consistency.stderr.split('\n').find(Boolean) ?? '';
  }
  reports.push(
    `## ${clip.id} (${clip.duree_s} s, ${clip.angle || '?'}, ${clip.personnes || '?'})\n\n\`\`\`\n${consistency.stdout.trim()}\n\`\`\``,
  );
  console.log(`[base-eval] ${clip.id}: ${t.statut} (analysis ${t.analyse_s} s for ${t.video_s || '?'} s of video)`);
}
await browser.close();

const cols = [
  'id',
  'video_s',
  'conversion_s',
  'analyse_s',
  'modele_s',
  'lecture_s',
  'detection_s',
  'pose_s',
  'relecture_s',
  'consistance_s',
  'statut',
  'detail',
] as const;
writeFileSync(
  join(outDir, 'temps.csv'),
  '\uFEFF' +
    [cols.join(';'), ...timings.map((t) => cols.map((c) => String(t[c]).replace(/;/g, ',')).join(';'))].join('\r\n') +
    '\r\n',
);
const ok = timings.filter((t) => t.statut === 'ok');
// Only the clips whose analyzed length is known count in the mean.
const timed = ok.filter((t) => Number(t.video_s) > 0);
const perVideoSecond = timed.length
  ? timed.reduce((s, t) => s + t.analyse_s, 0) / timed.reduce((s, t) => s + Number(t.video_s), 0)
  : 0;
writeFileSync(
  join(outDir, 'resume.md'),
  [
    `# Évaluation locale du ${day} (${run})`,
    '',
    `Code : commit ${commit || '?'}${maxS ? `, ${maxS} premières secondes de chaque clip` : ''}. ${ok.length}/${timings.length} clip(s) analysé(s).`,
    timed.length ? `Analyse : ${perVideoSecond.toFixed(1)} s de calcul par seconde de vidéo analysée en moyenne.` : '',
    '',
    '| id | vidéo (s) | conversion (s) | analyse (s) | dont modèle | lecture | détection | pose | relecture | consistance (s) | statut |',
    '|---|---|---|---|---|---|---|---|---|---|---|',
    ...timings.map(
      (t) =>
        `| ${t.id} | ${t.video_s} | ${t.conversion_s} | ${t.analyse_s} | ${t.modele_s} | ${t.lecture_s} | ${t.detection_s} | ${t.pose_s} | ${t.relecture_s} | ${t.consistance_s} | ${t.statut}${t.detail ? ` (${t.detail})` : ''} |`,
    ),
    '',
    ...reports,
    '',
  ].join('\n'),
);
console.log(`[base-eval] ${ok.length}/${timings.length} clip(s) analyzed, results in ${outDir}`);
process.exit(ok.length === timings.length ? 0 : 1);

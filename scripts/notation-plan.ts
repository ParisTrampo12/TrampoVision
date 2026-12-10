/**
 * Plans the replacement of the clips of the PT12 jump rating page after a new cut (website issue #181), without losing a
 * rating (rules in src/eval/notationPlan.ts):
 *   make notation-plan ONLINE=online.json CLIPS=<folder of make notation-clips> RESULTS=<folder> [REFERENCE=<folder>] [WRITE=1]
 *
 * ONLINE: the jumps online with their number of ratings (`python outils/notation-envoi.py --clips > online.json`, website repo).
 * RESULTS: folders searched (recursively, comma-separated) for analyses (`<id>.pose.json`, as `make base-eval` files them),
 * old and new: they give each video id its manifest id, the stable name of the video (the ids of `make base-eval` change
 * from one run to the next). REFERENCE: the RTMPose-x reference (`<id>.vols.json`), which says whether an unrated jump not
 * found again is wrong (`trustedReference`). It prints the page before and after; with WRITE=1 it puts the clips to add in
 * `<CLIPS>/a-envoyer/` (copies and their `clips.json`: what `notation-envoi.py <CLIPS>/a-envoyer --envoyer` uploads) and
 * writes `<CLIPS>/retirer.json` (what `notation-envoi.py --retirer` takes); `<CLIPS>/clips.json` is left as it is.
 * It stops when a jump online or a new clip has no analysis in RESULTS, or when one video has clips of two cuts. Cut each
 * run into its own new folder: notation-clips adds to an existing clips.json, and old clips of the same id would stay. Data stays out of the repository (the default places are under eval/, ignored).
 */
import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import {
  planCounts,
  planNotation,
  trustedReference,
  type Flight,
  type NewClip,
  type OnlineJump,
  type ReferenceVideo,
} from '../src/eval/notationPlan';

const args = process.argv.slice(2);
const flag = (name: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const onlinePath = flag('--online');
const clipsDir = flag('--clips');
const results = flag('--results');
const referenceDir = flag('--reference');
const write = args.includes('--write');
if (!onlinePath || !clipsDir || !results) {
  console.error(
    'usage: notation-plan --online online.json --clips <folder> --results <folder>[,<folder>] [--reference <folder>] [--write]',
  );
  process.exit(2);
}

function* files(dir: string): Generator<string> {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else yield path;
  }
}

// Video id → manifest id, from the analyses. Two manifest ids for one video id would make the matching wrong: stop.
const manifestId = new Map<string, string>();
for (const dir of results.split(',')) {
  for (const f of files(dir)) {
    if (!f.endsWith('.pose.json')) continue;
    let videoId: string | undefined;
    try {
      videoId = (JSON.parse(readFileSync(f, 'utf8')) as { source?: { videoId?: string } }).source?.videoId;
    } catch {
      continue;
    }
    const id = basename(f).replace(/\.pose\.json$/, '');
    if (!videoId) continue;
    if (manifestId.has(videoId) && manifestId.get(videoId) !== id) {
      console.error(`${videoId} is both ${manifestId.get(videoId)} and ${id}: fix the results folders.`);
      process.exit(1);
    }
    manifestId.set(videoId, id);
  }
}
const alias = (videoId: string) => manifestId.get(videoId) ?? videoId;

const online = (JSON.parse(readFileSync(onlinePath, 'utf8')) as { clips: OnlineJump[] }).clips;
const fresh = (JSON.parse(readFileSync(join(clipsDir, 'clips.json'), 'utf8')) as { clips: NewClip[] }).clips;

// Every new clip must be known by its manifest id, and one video must come from one cut only.
const noAnalysis = [...new Set(fresh.map((n) => n.videoId).filter((v) => !manifestId.has(v)))];
if (noAnalysis.length) {
  console.error(`No analysis in RESULTS for the new clips of ${noAnalysis.join(', ')}: add the folder of their run.`);
  process.exit(1);
}
const cuts = new Map<string, Set<string>>();
for (const n of fresh) cuts.set(alias(n.videoId), (cuts.get(alias(n.videoId)) ?? new Set()).add(n.videoId));
const mixed = [...cuts].filter(([, ids]) => ids.size > 1).map(([id]) => id);
if (mixed.length) {
  console.error(`Clips of two cuts for ${mixed.join(', ')} in ${clipsDir}: cut each run into its own folder.`);
  process.exit(1);
}

const reference = new Map<string, ReferenceVideo>();
if (referenceDir) {
  // Only the RTMPose-x reference (tools/reference, model "reference"), with its reference.json (where it stops, image times).
  let untrusted = 0;
  for (const name of readdirSync(referenceDir)) {
    if (!name.endsWith('.vols.json')) continue;
    const id = name.replace(/\.vols\.json$/, '');
    const refPath = join(referenceDir, `${id}.reference.json`);
    const meta = existsSync(refPath)
      ? (JSON.parse(readFileSync(refPath, 'utf8')) as {
          modele?: string;
          max_s?: number | null;
          images?: { t: number }[];
        })
      : undefined;
    const vols = JSON.parse(readFileSync(join(referenceDir, name), 'utf8')) as {
      vols?: Flight[];
      sauteur_vu?: number;
      sauteur?: (number | null)[];
    };
    const ref =
      meta && /^RTMPose-x/.test(meta.modele ?? '')
        ? trustedReference(
            vols,
            meta.max_s,
            meta.images?.map((im) => im.t),
          )
        : undefined;
    if (ref) reference.set(id, ref);
    else untrusted++;
  }
  if (untrusted)
    console.warn(
      `${untrusted} reference(s) not trusted (no reference.json, not RTMPose-x, no flight, or jumper seen under half the time).`,
    );
}

const unknown = [...new Set(online.filter((o) => !o.retire && !manifestId.has(o.videoId)).map((o) => o.videoId))];
if (unknown.length) {
  console.error(
    `No analysis in RESULTS for ${unknown.length} video(s) online (${unknown.join(', ')}): add their old run.`,
  );
  process.exit(1);
}
const plan = planNotation(online, fresh, reference, { alias });
const counts = planCounts(online, plan);
const why = Object.fromEntries(
  ['rated', 'found-again', 'in-reference-flight', 'no-reference'].map((w) => [
    w,
    plan.keep.filter((k) => k.why === w).length,
  ]),
);
const summary = {
  ...counts,
  kept: why,
  skippedForRated: plan.skippedForRated.length,
  skippedForRemoved: plan.skippedForRemoved.length,
  videosAdded: [...new Set(plan.add.map((c) => alias(c.videoId)))].sort(),
};
console.log(JSON.stringify(summary, null, 2));
if (write) {
  const sendDir = join(clipsDir, 'a-envoyer');
  mkdirSync(sendDir, { recursive: true });
  for (const c of plan.add) copyFileSync(join(clipsDir, c.file), join(sendDir, c.file));
  writeFileSync(join(sendDir, 'clips.json'), JSON.stringify({ clips: plan.add }, null, 2) + '\n');
  writeFileSync(
    join(clipsDir, 'retirer.json'),
    JSON.stringify({ retirer: plan.remove.map(({ videoId, apexS }) => ({ videoId, apexS })) }, null, 2) + '\n',
  );
  console.log(`Written: ${sendDir} (${plan.add.length} clip(s) to add), retirer.json (${plan.remove.length}).`);
} else console.log('Nothing written (WRITE=1 to write).');

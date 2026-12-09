/**
 * Adds the videos dropped in <base>/a-deposer/ to the manifest of the local test base, <base>/base/manifeste.csv (made when
 * missing). The videos stay where they are: the manifest points at them. A video already in the manifest (same path) is
 * skipped, so the command can run again after each drop.
 *   make base-add BASE=<folder>              (or TRAMPOVISION_BASE=<folder> make base-add)
 *   make base-add BASE=<folder> DRY_RUN=1    says what it would add
 * The technical columns come from ffprobe; angle, people, context and "utilisable" are left to fill in ("à estimer").
 * The base holds videos of real people, often minors: it stays out of the repository, which never names its folder.
 */
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, renameSync, statSync, writeFileSync } from 'node:fs';
import { extname, join, resolve } from 'node:path';
import {
  blankRow,
  emptyManifest,
  fillIds,
  formatManifest,
  nextId,
  parseManifest,
  technicalColumns,
  type FfprobeJson,
  type ManifestRow,
} from '../src/eval/videoBase';

const args = process.argv.slice(2);
const baseFlag = args.indexOf('--base');
const baseDir = (baseFlag >= 0 ? args[baseFlag + 1] : undefined) ?? process.env.TRAMPOVISION_BASE;
const dryRun = args.includes('--dry-run');
if (!baseDir) {
  console.error('usage: base-add --base <folder> [--dry-run]   (or TRAMPOVISION_BASE=<folder>)');
  process.exit(2);
}
const dropDir = join(resolve(baseDir), 'a-deposer');
const manifestPath = join(resolve(baseDir), 'base', 'manifeste.csv');
if (!existsSync(dropDir)) {
  console.error(`[base-add] no drop folder at ${dropDir}`);
  process.exit(1);
}

const VIDEO = new Set(['.mp4', '.mov', '.m4v', '.avi', '.mts', '.mkv', '.3gp', '.webm']);
function videosIn(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true })
    .flatMap((e) =>
      e.isDirectory()
        ? videosIn(join(dir, e.name))
        : VIDEO.has(extname(e.name).toLowerCase())
          ? [join(dir, e.name)]
          : [],
    )
    .sort();
}

const readManifest = () =>
  existsSync(manifestPath) ? parseManifest(readFileSync(manifestPath, 'utf8')) : emptyManifest();
// Windows paths compare without case: the same file dropped twice is one video.
const key = (p: string) => (process.platform === 'win32' ? resolve(p).toLowerCase() : resolve(p));
const seen = readManifest().rows;
// Rows another import added without an id get one, so that base-eval can name them.
const idsMissing = seen.filter((r) => !r.id).length;
const known = new Set(seen.map((r) => key(r.chemin)));
const today = new Date().toLocaleDateString('sv-SE'); // local date, AAAA-MM-JJ

/** The new rows, without an id yet: ids are given at writing time, against the file as it is then. */
const fresh: ManifestRow[] = [];
for (const path of videosIn(dropDir)) {
  if (known.has(key(path))) continue;
  let probe: FfprobeJson;
  try {
    probe = JSON.parse(
      execFileSync('ffprobe', [
        '-v',
        'error',
        '-print_format',
        'json',
        '-show_format',
        '-show_streams',
        path,
      ]).toString(),
    ) as FfprobeJson;
  } catch (err) {
    console.error(`[base-add] ffprobe failed on ${path}: ${err instanceof Error ? err.message.split('\n')[0] : err}`);
    continue;
  }
  const technical = technicalColumns(probe);
  if (!technical) {
    console.error(`[base-add] no video stream in ${path}, skipped`);
    continue;
  }
  const row = blankRow();
  Object.assign(row, technical, {
    chemin: path,
    utilisable: 'à estimer',
    indice: 'déposé dans a-deposer',
    ajoute_le: today,
  });
  fresh.push(row);
  known.add(key(path));
  console.log(
    `[base-add] ${path} (${row.duree_s} s, ${row.largeur}x${row.hauteur} ${row.fps} fps ${row.codec}, ${row.orientation}, ${(statSync(path).size / 1e6).toFixed(0)} Mo)`,
  );
}

if (!fresh.length && !idsMissing) console.log('[base-add] nothing new in the drop folder');
else if (dryRun)
  console.log(
    `[base-add] ${fresh.length} video(s) would be added, ${idsMissing} id(s) given (dry run, manifest unchanged)`,
  );
else {
  mkdirSync(join(resolve(baseDir), 'base'), { recursive: true });
  // Read again just before writing, and write that file plus our rows: what another import added or changed meanwhile
  // (rows, edits, columns) is kept as it is now, never replaced by an older copy.
  const manifest = readManifest();
  const given = fillIds(manifest.rows);
  const present = new Set(manifest.rows.map((r) => key(r.chemin)));
  for (const row of fresh) {
    if (present.has(key(row.chemin))) continue;
    row.id = nextId(manifest.rows);
    manifest.rows.push(row);
    console.log(`[base-add] ${row.id} ${row.chemin}`);
  }
  // Written next to it, then renamed: a run that fails halfway leaves the old manifest whole.
  const tmp = `${manifestPath}.tmp`;
  writeFileSync(tmp, formatManifest(manifest));
  try {
    renameSync(tmp, manifestPath);
  } catch (err) {
    console.error(
      `[base-add] could not replace ${manifestPath} (open in Excel?): ${err instanceof Error ? err.message : err}; the new manifest is in ${tmp}`,
    );
    process.exit(1);
  }
  console.log(
    `[base-add] ${fresh.length} video(s) added, ${given} id(s) given, in ${manifestPath} (${manifest.rows.length} in all)`,
  );
}

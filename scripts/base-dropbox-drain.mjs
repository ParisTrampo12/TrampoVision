// Empties a synced drop folder (a Dropbox "file request" folder, for instance) into the local test base: each video
// whose upload is complete is copied into <dest>/depots/<AAAA-MM-JJ>/, the copy is checked (size and SHA-256), a row is
// appended to the manifest (same rules as base-drive-import.mjs: the file is read again just before), and only then is
// the original deleted from the drop folder. Meant to run every hour from a scheduled task
// (scripts/base-dropbox-drain-task.ps1), so a small Dropbox account never fills up.
//
// Nothing about the base lives in this repository: every path comes from the command line or the environment.
//
//   node scripts/base-dropbox-drain.mjs --inbox <drop folder> --dest <local video folder> --manifest <csv>
//        --state <json> [--log <file>] [--stable-minutes 10] [--dry-run]
//
// Environment (instead of the options): TRAMPOVISION_INBOX, TRAMPOVISION_VIDEOS_DIR, TRAMPOVISION_MANIFEST,
// TRAMPOVISION_DRAIN_STATE, TRAMPOVISION_DRAIN_LOG.
//
// "Complete" means: size and modification time unchanged since a sighting at least --stable-minutes old. The sightings
// are kept in the --state file between runs, so with an hourly task a video is taken on the first run at least that
// long after it stopped changing.
//
// The videos show club members, often minors: the log and the console never name a file. A video is designated by the
// start of its SHA-256 (also in the manifest's empreinte column) and the drop folder by a count.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  closeSync,
  copyFileSync,
  createReadStream,
  existsSync,
  mkdirSync,
  openSync,
  readFileSync,
  readdirSync,
  renameSync,
  rmSync,
  rmdirSync,
  statSync,
  writeFileSync,
  appendFileSync,
} from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { parseArgs } from 'node:util';
import {
  DEFAULT_COLUMNS,
  decodeManifest,
  describeProbe,
  detectSeparator,
  ensureColumns,
  freeName,
  isVideo,
  knownEntries,
  nextId,
  parseCsv,
  safeName,
  settledFiles,
  toRow,
  writeCsv,
} from './base-manifest.mjs';

const env = process.env;
const { values: opts } = parseArgs({
  options: {
    inbox: { type: 'string', default: env.TRAMPOVISION_INBOX },
    dest: { type: 'string', default: env.TRAMPOVISION_VIDEOS_DIR },
    manifest: { type: 'string', default: env.TRAMPOVISION_MANIFEST },
    state: { type: 'string', default: env.TRAMPOVISION_DRAIN_STATE },
    log: { type: 'string', default: env.TRAMPOVISION_DRAIN_LOG },
    'stable-minutes': { type: 'string', default: '10' },
    'dry-run': { type: 'boolean', default: false },
  },
});
const stableMinutes = Number(opts['stable-minutes']);
if (!opts.inbox || !opts.dest || !opts.manifest || !opts.state || !(stableMinutes >= 0)) {
  console.error(
    'usage: node scripts/base-dropbox-drain.mjs --inbox <dir> --dest <dir> --manifest <csv> --state <json> [--log <file>] [--stable-minutes 10] [--dry-run]',
  );
  process.exit(2);
}
const inbox = resolve(opts.inbox);
const dest = resolve(opts.dest);
const manifestPath = resolve(opts.manifest);
const statePath = resolve(opts.state);
const dryRun = opts['dry-run'];

/** One line to the console and, with --log, to the log file (never a file name: see the header). */
function log(message) {
  const line = `${new Date().toISOString()} ${dryRun ? '[dry-run] ' : ''}${message}`;
  console.log(line);
  if (opts.log) {
    mkdirSync(dirname(resolve(opts.log)), { recursive: true });
    appendFileSync(resolve(opts.log), line + '\r\n', 'utf8');
  }
}
const short = (hash) => hash.slice(0, 12);
const mb = (bytes) => `${(bytes / 1e6).toFixed(1)} Mo`;

if (!existsSync(inbox)) {
  log('drop folder not found, nothing done');
  process.exit(1);
}

// One run at a time (a manual run during the scheduled one, or a run longer than the hour). A lock older than 6 h is
// from a run that died: taken over.
const lockPath = `${statePath}.lock`;
mkdirSync(dirname(statePath), { recursive: true });
let lock;
try {
  lock = openSync(lockPath, 'wx');
} catch {
  if (Date.now() - statSync(lockPath).mtimeMs < 6 * 3600e3) {
    log('another run is in progress, nothing done');
    process.exit(0);
  }
  rmSync(lockPath, { force: true });
  lock = openSync(lockPath, 'wx');
}
const unlock = () => {
  try {
    closeSync(lock);
    rmSync(lockPath, { force: true });
  } catch {}
};
process.on('exit', unlock);
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => process.exit(130));

/** Every file under `dir` (Dropbox's own hidden files and our .part files left aside), as paths relative to `dir`. */
function filesIn(dir, prefix = '') {
  return readdirSync(join(dir, prefix), { withFileTypes: true }).flatMap((e) => {
    if (e.name.startsWith('.') || e.name.startsWith('~') || e.name.toLowerCase() === 'desktop.ini') return [];
    const rel = join(prefix, e.name);
    return e.isDirectory() ? filesIn(dir, rel) : e.isFile() ? [rel] : [];
  });
}

function sha256(path) {
  return new Promise((ok, fail) => {
    const hash = createHash('sha256');
    createReadStream(path)
      .on('data', (chunk) => hash.update(chunk))
      .on('error', fail)
      .on('end', () => ok(hash.digest('hex')));
  });
}

/** ffprobe's view of a video, or null when ffprobe is missing or cannot read it (the row then waits for a person). */
function probe(path) {
  try {
    const out = execFileSync(
      'ffprobe',
      ['-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', path],
      { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024, stdio: ['ignore', 'pipe', 'ignore'] },
    );
    return JSON.parse(out);
  } catch {
    return null;
  }
}

/** As in base-drive-import.mjs: header, rows and separator of the manifest as it is on disk now. */
function readManifest(path) {
  if (!existsSync(path)) return { header: DEFAULT_COLUMNS, rows: [], sep: ',' };
  const text = decodeManifest(readFileSync(path));
  const sep = detectSeparator(text);
  const [header = DEFAULT_COLUMNS, ...rows] = parseCsv(text, sep);
  // Without these columns, a rerun could neither recognize nor locate the videos it added.
  return { ...ensureColumns(header, rows, ['chemin', 'empreinte']), sep };
}

/** Replaces `path` by `tmp`, retrying while a synced folder or Excel briefly locks it. */
async function replace(tmp, path) {
  for (let attempt = 0; ; attempt++) {
    try {
      renameSync(tmp, path);
      return;
    } catch (err) {
      if (attempt >= 10 || !['EPERM', 'EBUSY', 'EACCES'].includes(err.code)) {
        rmSync(tmp, { force: true });
        throw err;
      }
      await new Promise((r) => setTimeout(r, 500 * (attempt + 1)));
    }
  }
}

/**
 * Appends one video to the manifest, read again just before (other tools write it too), through a temporary file.
 * Returns false when a row with this content hash is already there.
 */
async function appendToManifest(record) {
  const { header, rows, sep } = readManifest(manifestPath);
  if (knownEntries(header, rows).hashes.has(record.empreinte)) return false;
  // The id is given against the file as it is now, like base-add.ts does.
  rows.push(toRow(header, { ...record, id: nextId(header, rows) }));
  mkdirSync(dirname(manifestPath), { recursive: true });
  const tmp = `${manifestPath}.tmp`;
  writeFileSync(tmp, '﻿' + writeCsv([header, ...rows], sep), 'utf8');
  await replace(tmp, manifestPath);
  return true;
}

/** Copies `source` to `target` through a .part file, checks size and SHA-256 against `expected`, then renames. */
async function copyChecked(source, target, expected) {
  mkdirSync(dirname(target), { recursive: true });
  const part = `${target}.part`;
  copyFileSync(source, part);
  const size = statSync(part).size;
  const hash = await sha256(part);
  if (size !== expected.size || hash !== expected.hash) {
    rmSync(part, { force: true });
    throw new Error(`copy differs from the original (${mb(size)}, ${short(hash)})`);
  }
  renameSync(part, target);
}

// ---- What is in the drop folder, and what has stopped changing.
const files = filesIn(inbox);
const videos = files.filter((rel) => isVideo({ name: rel }));
const current = {};
for (const rel of videos) {
  const s = statSync(join(inbox, rel));
  // Keyed by a hash of the path, so the state file names no one either.
  const key = createHash('sha256').update(rel.toLowerCase()).digest('hex').slice(0, 16);
  current[key] = { size: s.size, mtimeMs: s.mtimeMs, rel };
}
let previous = {};
try {
  previous = JSON.parse(readFileSync(statePath, 'utf8'));
} catch {}
const now = Date.now();
const { ready, state } = settledFiles(previous, current, now, stableMinutes * 60e3);
if (!dryRun) writeFileSync(statePath, JSON.stringify(state, null, 1), 'utf8');
log(
  `drop folder: ${videos.length} video(s), ${ready.length} complete, ${files.length - videos.length} other file(s) left in place`,
);

// ---- Each complete video: copy, check, manifest, then delete the original.
const day = new Date().toLocaleDateString('sv-SE'); // local date, AAAA-MM-JJ
let start;
try {
  start = readManifest(manifestPath);
} catch (err) {
  log(`manifest unreadable, nothing moved: ${err.code ?? err.message}`);
  process.exit(1);
}
const known = knownEntries(start.header, start.rows);
let moved = 0;
let duplicates = 0;
const failed = [];
for (const key of ready) {
  const source = join(inbox, current[key].rel);
  let hash = '';
  try {
    const size = statSync(source).size;
    if (size !== current[key].size) throw new Error('changed since the listing, left for the next run');
    hash = await sha256(source);
    const already = known.hashes.get(hash);
    if (already && existsSync(already) && statSync(already).size === size) {
      // Same content already in the base (dropped twice): the original can go.
      if (!dryRun) rmSync(source);
      duplicates++;
      log(`${short(hash)}: already in the base, removed from the drop folder (${mb(size)})`);
      continue;
    }
    const folder = join(dest, 'depots', day);
    const target = join(
      folder,
      freeName(safeName(current[key].rel.split(/[\\/]/).pop()), (n) => existsSync(join(folder, n))),
    );
    if (dryRun) {
      log(`${short(hash)}: would be copied to depots/${day} and removed (${mb(size)})`);
      continue;
    }
    await copyChecked(source, target, { size, hash });
    const tech = describeProbe(probe(target) ?? {});
    try {
      await appendToManifest({
        chemin: target,
        source: 'depot-dropbox',
        empreinte: hash,
        ...(tech ?? {}),
        utilisable: 'a evaluer',
        indice: 'depot Dropbox',
        ajoute_le: new Date().toLocaleDateString('sv-SE'), // local date, AAAA-MM-JJ
        raison: tech ? 'depot Dropbox, pas encore regarde' : 'depot Dropbox, ffprobe ne lit pas le fichier',
      });
    } catch (err) {
      // Not in the manifest: the copy goes, the original stays for the next run.
      rmSync(target, { force: true });
      throw err;
    }
    known.hashes.set(hash, target);
    // Checked again just before deleting: the copy is still there, whole.
    if (statSync(target).size !== size) throw new Error('copy changed before the deletion');
    rmSync(source);
    moved++;
    log(
      `${short(hash)}: copied to depots/${day}, checked, in the manifest, removed from the drop folder (${mb(size)})`,
    );
  } catch (err) {
    failed.push(key);
    log(`${hash ? short(hash) : 'a video'}: failed, left in the drop folder: ${err.code ?? err.message}`);
  }
}

// Empty subfolders left behind (a file request may make one per sender) go too.
if (!dryRun)
  for (const dir of [...new Set(ready.map((k) => dirname(join(inbox, current[k].rel))))].sort().reverse()) {
    for (let d = dir; d !== inbox && relative(inbox, d) && !relative(inbox, d).startsWith('..'); d = dirname(d)) {
      try {
        if (readdirSync(d).length) break;
        rmdirSync(d);
      } catch {
        break;
      }
    }
  }

log(`done: ${moved} moved, ${duplicates} duplicate(s) removed, ${failed.length} failed`);
if (failed.length) process.exit(1);

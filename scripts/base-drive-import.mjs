// Adds the videos of a Google Drive folder to the local test base: downloads each new video to a local folder
// (outside the repository), reads its technical metadata with ffprobe, and appends a row to the manifest CSV.
// Read only on Drive: nothing there is moved, renamed or deleted. Videos already in the manifest (by Drive id or
// local path) are skipped, so the script can run again whenever new videos arrive.
//
// Nothing about the base lives in this repository: folder id, paths and credentials come from the command line or
// the environment.
//
//   node scripts/base-drive-import.mjs --folder <drive folder id> --dest <local video folder> --manifest <csv>
//        [--dry-run] [--no-recursive]
//
// Environment (instead of the options): TRAMPOVISION_DRIVE_FOLDER, TRAMPOVISION_VIDEOS_DIR, TRAMPOVISION_MANIFEST.
// Credentials (scope drive.readonly or wider): GOOGLE_ACCESS_TOKEN, or GOOGLE_REFRESH_TOKEN + GOOGLE_CLIENT_ID +
// GOOGLE_CLIENT_SECRET (renewed by the script when a run lasts longer than the token).
//
// The descriptive columns (view angle, people, competition or training, usable) are left for a person to fill:
// a new row is marked "a evaluer".
import { execFileSync } from 'node:child_process';
import {
  createWriteStream,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { createHash } from 'node:crypto';
import { dirname, join, resolve } from 'node:path';
import { Readable } from 'node:stream';
import { pipeline } from 'node:stream/promises';
import { parseArgs } from 'node:util';
import {
  DEFAULT_COLUMNS,
  decodeManifest,
  describeProbe,
  ensureColumns,
  detectSeparator,
  isVideo,
  knownEntries,
  parseCsv,
  safeName,
  toRow,
  withId,
  writeCsv,
} from './base-manifest.mjs';

const API = 'https://www.googleapis.com/drive/v3';
const FOLDER_MIME = 'application/vnd.google-apps.folder';

const { values: opts } = parseArgs({
  options: {
    folder: { type: 'string', default: process.env.TRAMPOVISION_DRIVE_FOLDER },
    dest: { type: 'string', default: process.env.TRAMPOVISION_VIDEOS_DIR },
    manifest: { type: 'string', default: process.env.TRAMPOVISION_MANIFEST },
    'dry-run': { type: 'boolean', default: false },
    'no-recursive': { type: 'boolean', default: false },
  },
});
if (!opts.folder || !opts.dest || !opts.manifest) {
  console.error('usage: node scripts/base-drive-import.mjs --folder <id> --dest <dir> --manifest <csv> [--dry-run]');
  process.exit(2);
}

let token = process.env.GOOGLE_ACCESS_TOKEN ?? '';
async function refreshToken() {
  const { GOOGLE_REFRESH_TOKEN: refresh, GOOGLE_CLIENT_ID: id, GOOGLE_CLIENT_SECRET: secret } = process.env;
  if (!refresh || !id || !secret) throw new Error('no Google credentials (see the header of this script)');
  const r = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST',
    body: new URLSearchParams({
      grant_type: 'refresh_token',
      refresh_token: refresh,
      client_id: id,
      client_secret: secret,
    }),
  });
  if (!r.ok) throw new Error(`token refresh failed: HTTP ${r.status}`);
  token = (await r.json()).access_token;
}

/** GET on the Drive API, renewing the access token once on a 401. */
async function drive(path, params = {}) {
  const url = `${API}${path}?${new URLSearchParams({ supportsAllDrives: 'true', ...params })}`;
  for (let attempt = 0; ; attempt++) {
    if (!token) await refreshToken();
    const r = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
    if (r.status === 401 && attempt === 0 && process.env.GOOGLE_REFRESH_TOKEN) {
      token = '';
      continue;
    }
    if (!r.ok) throw new Error(`Drive ${path}: HTTP ${r.status} ${(await r.text()).slice(0, 200)}`);
    return r;
  }
}

/** Every file under the folder, with its path relative to it (subfolders followed unless --no-recursive). */
async function listFolder(folderId, prefix = '') {
  const files = [];
  let pageToken;
  do {
    const r = await drive('/files', {
      q: `'${folderId}' in parents and trashed = false`,
      fields: 'nextPageToken, files(id, name, mimeType, size, md5Checksum, createdTime, videoMediaMetadata)',
      pageSize: '1000',
      includeItemsFromAllDrives: 'true',
      ...(pageToken ? { pageToken } : {}),
    });
    const page = await r.json();
    for (const f of page.files ?? []) {
      if (f.mimeType === FOLDER_MIME) {
        if (!opts['no-recursive']) files.push(...(await listFolder(f.id, join(prefix, safeName(f.name)))));
      } else files.push({ ...f, dir: prefix });
    }
    pageToken = page.nextPageToken;
  } while (pageToken);
  return files;
}

/** Downloads into a .part file, checks size and MD5 against Drive, then renames into place. */
async function download(file, target) {
  mkdirSync(dirname(target), { recursive: true });
  const part = `${target}.part`;
  const r = await drive(`/files/${file.id}`, { alt: 'media' });
  const hash = createHash('md5');
  const body = Readable.fromWeb(r.body);
  body.on('data', (chunk) => hash.update(chunk));
  await pipeline(body, createWriteStream(part));
  const size = statSync(part).size;
  if (file.size && size !== Number(file.size)) {
    rmSync(part, { force: true });
    throw new Error(`size ${size} instead of ${file.size}`);
  }
  if (file.md5Checksum && hash.digest('hex') !== file.md5Checksum) {
    rmSync(part, { force: true });
    throw new Error('MD5 mismatch');
  }
  renameSync(part, target);
}

function probe(path) {
  const out = execFileSync('ffprobe', ['-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', path], {
    encoding: 'utf8',
    maxBuffer: 16 * 1024 * 1024,
  });
  return JSON.parse(out);
}

/** Header, rows and separator of the manifest as it is on disk now (a new manifest when there is none yet). */
function readManifest(path) {
  if (!existsSync(path)) return { header: DEFAULT_COLUMNS, rows: [], sep: ',' };
  const text = decodeManifest(readFileSync(path));
  const sep = detectSeparator(text);
  const [header = DEFAULT_COLUMNS, ...rows] = parseCsv(text, sep);
  // Without these two columns, a rerun could neither recognize nor locate the videos it added.
  return { ...ensureColumns(header, rows, ['chemin', 'drive_id']), sep };
}

/**
 * Appends one video to the manifest. The file is read again just before, and the row follows the header found
 * there: other tools write this manifest too, so a copy kept in memory since the start of the run would erase
 * what they wrote meanwhile. Written through a temporary file, so a crash never leaves it half written.
 * Returns false when the video is already there (added by someone else meanwhile).
 */
async function appendToManifest(path, record) {
  const { header, rows, sep } = readManifest(path);
  if (knownEntries(header, rows).ids.has(record.drive_id)) return false;
  rows.push(toRow(header, record));
  mkdirSync(dirname(path), { recursive: true });
  const tmp = `${path}.tmp`;
  writeFileSync(tmp, '﻿' + writeCsv([header, ...rows], sep), 'utf8');
  // A synced folder (Dropbox) briefly locks the file while it uploads it: retry the rename for a few seconds.
  for (let attempt = 0; ; attempt++) {
    try {
      renameSync(tmp, path);
      return true;
    } catch (err) {
      if (attempt >= 10 || !['EPERM', 'EBUSY', 'EACCES'].includes(err.code)) {
        rmSync(tmp, { force: true });
        throw err;
      }
      await new Promise((r) => setTimeout(r, 500 * (attempt + 1)));
    }
  }
}

const manifestPath = resolve(opts.manifest);
const dest = resolve(opts.dest);
const start = readManifest(manifestPath);
const known = knownEntries(start.header, start.rows);

const all = await listFolder(opts.folder);
const videos = all.filter(isVideo);
console.log(`${all.length} file(s) in the Drive folder, ${videos.length} video(s)`);

let added = 0;
let skipped = 0;
const failed = [];
for (const file of videos) {
  if (known.ids.has(file.id)) {
    skipped++;
    continue;
  }
  // Drive allows two files with one name (and safeName can merge two names): the second gets its id in its name.
  let target = join(dest, file.dir, safeName(file.name));
  if (known.paths.has(target.toLowerCase())) target = join(dest, file.dir, withId(safeName(file.name), file.id));
  const mb = file.size ? `${(Number(file.size) / 1e6).toFixed(0)} MB` : '? MB';
  if (opts['dry-run']) {
    console.log(`would add: ${join(file.dir, file.name)} (${mb})`);
    continue;
  }
  try {
    const present = existsSync(target) && (!file.size || statSync(target).size === Number(file.size));
    if (!present) {
      const t0 = Date.now();
      await download(file, target);
      console.log(`downloaded: ${join(file.dir, file.name)} (${mb}, ${((Date.now() - t0) / 1000).toFixed(0)} s)`);
    }
    const tech = describeProbe(probe(target), file.videoMediaMetadata?.creationTime ?? file.createdTime ?? '');
    if (!tech) throw new Error('no video stream');
    // Saved after each video: an interrupted run keeps what it already added.
    const fresh = await appendToManifest(manifestPath, {
      chemin: target,
      source: 'google-drive',
      drive_id: file.id,
      ...tech,
      utilisable: 'a evaluer',
      raison: 'ajout depuis Drive, pas encore regarde',
    });
    known.ids.add(file.id);
    known.paths.add(target.toLowerCase());
    if (fresh) added++;
    else skipped++;
  } catch (err) {
    failed.push(file.name);
    console.error(`failed: ${join(file.dir, file.name)}: ${err.message}`);
  }
}

console.log(`added ${added}, already in the manifest ${skipped}, failed ${failed.length}`);
if (failed.length) process.exit(1);

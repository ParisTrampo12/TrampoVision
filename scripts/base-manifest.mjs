// Pure helpers for the local test base manifest (a CSV kept outside the repository): parse and write the CSV,
// map our fields onto whatever header an existing manifest already has, and describe a video from ffprobe's JSON.
// No I/O here, so the import script stays thin and these rules are unit-tested.

/** Columns of a new manifest. An existing manifest keeps its own header; these fields are matched by alias. */
export const DEFAULT_COLUMNS = [
  'chemin',
  'source',
  'drive_id',
  'empreinte',
  'date',
  'duree_s',
  'resolution',
  'fps',
  'codec',
  'orientation',
  'angle',
  'personnes',
  'contexte',
  'utilisable',
  'raison',
];

// Accepted header spellings for each field (compared after normalize()).
const ALIASES = {
  chemin: ['chemin', 'chemin_origine', 'chemin_d_origine', 'path', 'fichier'],
  source: ['source', 'origine'],
  drive_id: ['drive_id', 'id_drive', 'google_drive_id'],
  empreinte: ['empreinte', 'sha256', 'hash'],
  date: ['date', 'date_prise', 'date_video'],
  duree_s: ['duree_s', 'duree', 'duree_sec', 'duration'],
  resolution: ['resolution'],
  fps: ['fps', 'images_s', 'frame_rate'],
  codec: ['codec'],
  orientation: ['orientation'],
  angle: ['angle', 'angle_de_vue', 'angle_vue'],
  personnes: ['personnes', 'nb_personnes', 'nombre_de_personnes'],
  contexte: ['contexte', 'competition_ou_entrainement', 'type'],
  utilisable: ['utilisable'],
  raison: ['raison', 'pourquoi', 'commentaire', 'remarque'],
  // Columns that base-add.ts (src/eval/videoBase.ts) fills: a row without its id is not named by base-eval.
  id: ['id'],
  largeur: ['largeur', 'width'],
  hauteur: ['hauteur', 'height'],
  indice: ['indice'],
  ajoute_le: ['ajoute_le', 'date_ajout'],
};

/** Lowercase, strip accents and punctuation: "Chemin d'origine" -> "chemin_d_origine". */
export function normalize(name) {
  return name
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_|_$/g, '');
}

/** For each of our fields, the index of its column in `header`, or -1 when the manifest has no such column. */
export function columnIndex(header) {
  const norm = header.map(normalize);
  const index = {};
  for (const [field, names] of Object.entries(ALIASES)) {
    index[field] = norm.findIndex((h) => names.includes(h));
  }
  return index;
}

/** Separator of a CSV text: ';' when the first line has more of them than commas (Excel in French). */
export function detectSeparator(text) {
  const first = text.split(/\r?\n/, 1)[0] ?? '';
  return (first.match(/;/g)?.length ?? 0) > (first.match(/,/g)?.length ?? 0) ? ';' : ',';
}

/** RFC 4180 parse (quoted fields, doubled quotes, newlines inside quotes). Drops a leading BOM and blank lines. */
export function parseCsv(text, sep = detectSeparator(text)) {
  const rows = [];
  let row = [];
  let field = '';
  let quoted = false;
  const s = text.replace(/^﻿/, '');
  for (let i = 0; i < s.length; i++) {
    const c = s[i];
    if (quoted) {
      if (c === '"' && s[i + 1] === '"') {
        field += '"';
        i++;
      } else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"') quoted = true;
    else if (c === sep) {
      row.push(field);
      field = '';
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && s[i + 1] === '\n') i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else field += c;
  }
  if (field !== '' || row.length) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((r) => r.some((v) => v !== ''));
}

function quote(value, sep) {
  const v = value == null ? '' : String(value);
  return /["\r\n]/.test(v) || v.includes(sep) ? `"${v.replace(/"/g, '""')}"` : v;
}

/** CSV text with CRLF line ends (the manifest is opened in Excel on Windows). */
export function writeCsv(rows, sep = ',') {
  return rows.map((r) => r.map((v) => quote(v, sep)).join(sep)).join('\r\n') + '\r\n';
}

/** A manifest row in `header`'s order from a { field: value } record; fields without a column are dropped. */
export function toRow(header, record) {
  const index = columnIndex(header);
  const row = header.map(() => '');
  for (const [field, value] of Object.entries(record)) {
    if (index[field] >= 0) row[index[field]] = value == null ? '' : String(value);
  }
  return row;
}

/**
 * The id of a new row, as base-add.ts gives it (src/eval/videoBase.ts nextId): v + one more than the highest vNNN of the
 * id column, on three digits at least. Empty when the manifest has no id column.
 */
export function nextId(header, rows) {
  const i = columnIndex(header).id;
  if (i < 0) return '';
  const max = rows.reduce((m, r) => Math.max(m, Number(/^v(\d+)$/.exec(r[i] ?? '')?.[1] ?? 0)), 0);
  return `v${String(max + 1).padStart(3, '0')}`;
}

/** Drive ids, paths and content hashes already in the manifest, to skip videos imported before. */
export function knownEntries(header, rows) {
  const index = columnIndex(header);
  const ids = new Set();
  const paths = new Set();
  const hashes = new Map(); // sha256 -> chemin
  for (const r of rows) {
    if (index.drive_id >= 0 && r[index.drive_id]) ids.add(r[index.drive_id]);
    if (index.chemin >= 0 && r[index.chemin]) paths.add(r[index.chemin].toLowerCase());
    if (index.empreinte >= 0 && r[index.empreinte])
      hashes.set(r[index.empreinte].toLowerCase(), index.chemin >= 0 ? r[index.chemin] : '');
  }
  return { ids, paths, hashes };
}

/**
 * Which files of a synced drop folder are complete, from what an earlier run saw. A file is ready when its size and
 * modification time are the same as at a sighting at least `stableMs` old (a file still arriving keeps changing).
 * `previous` and `current` map a file key to { size, mtimeMs } (and `since`, ms, in `previous`); returns the files
 * ready and the state to keep for the next run (files gone are dropped, files that changed start over at `now`).
 */
export function settledFiles(previous, current, now, stableMs) {
  const ready = [];
  const state = {};
  for (const [key, seen] of Object.entries(current)) {
    const before = previous[key];
    const same = before && before.size === seen.size && before.mtimeMs === seen.mtimeMs;
    const since = same ? before.since : now;
    state[key] = { size: seen.size, mtimeMs: seen.mtimeMs, since };
    if (same && now - since >= stableMs) ready.push(key);
  }
  return { ready, state };
}

/** `name` with ` (2)`, ` (3)`… before its extension, the first that `taken` does not hold. */
export function freeName(name, taken) {
  if (!taken(name)) return name;
  const dot = name.lastIndexOf('.');
  const [stem, ext] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, ''];
  for (let n = 2; ; n++) if (!taken(`${stem} (${n})${ext}`)) return `${stem} (${n})${ext}`;
}

function rate(fraction) {
  const [n, d] = String(fraction ?? '')
    .split('/')
    .map(Number);
  if (!n || !d) return '';
  return String(Math.round((n / d) * 100) / 100);
}

/** Rotation in degrees of a video stream: display matrix side data (recent ffmpeg) or the old "rotate" tag. */
function rotation(stream) {
  const side = (stream.side_data_list ?? []).find((d) => d.rotation != null);
  const deg = Number(side?.rotation ?? stream.tags?.rotate ?? 0);
  return ((Math.round(deg) % 360) + 360) % 360;
}

/**
 * The technical fields of a manifest row, from `ffprobe -print_format json -show_format -show_streams`.
 * Resolution is the displayed one (width and height swapped for a quarter turn), so orientation matches what is seen.
 * `fallbackDate` (ISO) is used when the file carries no creation time.
 */
export function describeProbe(probe, fallbackDate = '') {
  const video = (probe.streams ?? []).find((s) => s.codec_type === 'video');
  if (!video) return null;
  const turned = rotation(video) % 180 === 90;
  const width = turned ? video.height : video.width;
  const height = turned ? video.width : video.height;
  const created = probe.format?.tags?.creation_time ?? video.tags?.creation_time ?? fallbackDate;
  const duration = Number(probe.format?.duration ?? video.duration);
  return {
    date: created ? String(created).slice(0, 10) : '',
    duree_s: Number.isFinite(duration) ? duration.toFixed(1) : '',
    resolution: width && height ? `${width}x${height}` : '',
    largeur: width ? String(width) : '',
    hauteur: height ? String(height) : '',
    fps: rate(video.avg_frame_rate) || rate(video.r_frame_rate),
    codec: video.codec_name ?? '',
    orientation: !width || !height ? '' : width > height ? 'paysage' : width < height ? 'portrait' : 'carre',
  };
}

const VIDEO_EXT = /\.(mp4|mov|m4v|avi|mkv|webm|mts|m2ts|3gp)$/i;

/** True for a Drive file that is a video (by MIME type, or by extension when Drive does not know the type). */
export function isVideo(file) {
  const mime = file.mimeType ?? '';
  // Shortcuts and other Google-native files have no content to download, whatever their name says.
  if (mime.startsWith('application/vnd.google-apps.')) return false;
  return mime.startsWith('video/') || VIDEO_EXT.test(file.name ?? '');
}

/** `name` with `-<id>` before its extension: the local name of a video whose plain name is already taken. */
export function withId(name, id) {
  const dot = name.lastIndexOf('.');
  return dot > 0 ? `${name.slice(0, dot)}-${id}${name.slice(dot)}` : `${name}-${id}`;
}

/**
 * Text of a manifest file: UTF-8 when it decodes as such, else Windows-1252 (a CSV saved by Excel in French
 * as "CSV (separateur: point-virgule)"), so accented values survive the rewrite.
 */
export function decodeManifest(bytes) {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  } catch {
    return new TextDecoder('windows-1252').decode(bytes);
  }
}

/**
 * Adds the columns of `fields` the header lacks (under their default name), padding the existing rows, so that
 * every row the script adds can be recognized on the next run. Returns the new header and rows.
 */
export function ensureColumns(header, rows, fields) {
  const index = columnIndex(header);
  const missing = fields.filter((f) => index[f] < 0);
  if (!missing.length) return { header, rows };
  return {
    header: [...header, ...missing],
    rows: rows.map((r) => [...r, ...header.slice(r.length).map(() => ''), ...missing.map(() => '')]),
  };
}

/** A file name safe on Windows: reserved characters replaced, no trailing dot or space. */
export function safeName(name) {
  const cleaned = [...name]
    .map((c) => (c.charCodeAt(0) < 32 || '<>:"/\\|?*'.includes(c) ? '_' : c))
    .join('')
    .replace(/[. ]+$/, '');
  return cleaned || 'video';
}

/**
 * The local base of real test videos: a manifest (CSV) that points at videos where they already are, never copied, with what
 * one needs to pick clips for an evaluation (size, frame rate, angle of view, people in the frame, usable or not).
 * The manifest and the results live outside the repository (the videos show real people, often minors): this module only
 * reads and writes the format. The scripts are scripts/base-add.ts (adds the videos of a drop folder) and
 * scripts/base-eval.ts (analyzes a selection locally).
 *
 * Format: UTF-8 with a BOM, `;` or `,` between fields (a new manifest takes `;`, what a French Excel opens without a
 * wizard; an existing one keeps its own), a field quoted when it holds the separator, `"` or a line break.
 */

/** The columns, in order. French names: the manifest is read and filled by the club. */
export const MANIFEST_COLUMNS = [
  'id', // v001, v002…: stable, the name of the results
  'chemin', // absolute path of the original
  'date', // recording date, as the file says it
  'duree_s',
  'largeur', // as shown (a phone clip stored sideways is turned)
  'hauteur',
  'fps',
  'codec',
  'orientation', // paysage | portrait
  'angle', // profil | face | 3/4 | plongée | autre: estimated from one key frame
  'personnes', // 1 | 1 + pareur | 2 (synchro) | plusieurs
  'contexte', // entraînement | compétition | stage | autre
  'utilisable', // oui | partiel | non | à estimer
  'raison', // why, in a few words
  'indice', // how the video was found
  'ajoute_le', // date it entered the manifest
] as const;

export type ManifestColumn = (typeof MANIFEST_COLUMNS)[number];
/** A row: every column of the file (its own, kept as they are, and ours, blank when the file lacks them). */
export type ManifestRow = Record<ManifestColumn, string> & Record<string, string>;
/** A manifest as read: its header and separator are kept, so a file made by another tool comes back in its own shape. */
export interface Manifest {
  header: string[];
  sep: ',' | ';';
  rows: ManifestRow[];
}

const BOM = '\uFEFF';

/** The separator of a CSV text: `;` when its first line has more of them than commas (Excel in French), else `,`. */
export function detectSeparator(text: string): ',' | ';' {
  const first = text.replace(/^\uFEFF/, '').split(/\r?\n/, 1)[0] ?? '';
  return (first.match(/;/g)?.length ?? 0) > (first.match(/,/g)?.length ?? 0) ? ';' : ',';
}

/** One CSV text into rows of fields; quoted fields may hold the separator, quotes (doubled) and line breaks. */
export function parseCsv(text: string, sep: string = detectSeparator(text)): string[][] {
  const src = text.startsWith(BOM) ? text.slice(1) : text;
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let quoted = false;
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (quoted) {
      if (c === '"' && src[i + 1] === '"') {
        field += '"';
        i++;
      } else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"') quoted = true;
    else if (c === sep) {
      row.push(field);
      field = '';
    } else if (c === '\n' || c === '\r') {
      if (c === '\r' && src[i + 1] === '\n') i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = '';
    } else field += c;
  }
  if (field || row.length) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((r) => r.some((f) => f !== ''));
}

/** An empty row with our columns. */
export function blankRow(): ManifestRow {
  return Object.fromEntries(MANIFEST_COLUMNS.map((c) => [c, ''])) as ManifestRow;
}

/** A new, empty manifest in our shape. */
export function emptyManifest(): Manifest {
  return { header: [...MANIFEST_COLUMNS], sep: ';', rows: [] };
}

/**
 * The manifest of a CSV text, `,` or `;`. Columns are found by their header name; the file's other columns (added by hand
 * or by another import) are kept, and written back where they were.
 */
export function parseManifest(text: string): Manifest {
  const sep = detectSeparator(text);
  const [rawHeader, ...lines] = parseCsv(text, sep);
  if (!rawHeader) return { ...emptyManifest(), sep };
  const header = rawHeader.map((h) => h.trim());
  if (!header.includes('chemin')) throw new Error('not a manifest: no chemin column');
  const rows = lines.map((fields) => {
    const row = blankRow();
    header.forEach((h, i) => (row[h] = (fields[i] ?? '').trim()));
    return row;
  });
  return { header, sep, rows };
}

const quote = (v: string, sep: string) => (/["\r\n]/.test(v) || v.includes(sep) ? `"${v.replace(/"/g, '""')}"` : v);

/** The manifest's text: BOM, the file's own columns then ours it lacked, one line per row, CRLF (Excel's line end). */
export function formatManifest(manifest: Manifest): string {
  const header = [...manifest.header, ...MANIFEST_COLUMNS.filter((c) => !manifest.header.includes(c))];
  const lines = [header, ...manifest.rows.map((r) => header.map((c) => r[c] ?? ''))].map((fields) =>
    fields.map((f) => quote(f, manifest.sep)).join(manifest.sep),
  );
  return BOM + lines.join('\r\n') + '\r\n';
}

/** The id after the highest one in the manifest: v001 for an empty one. */
export function nextId(rows: ManifestRow[]): string {
  const max = rows.reduce((m, r) => Math.max(m, Number(/^v(\d+)$/.exec(r.id)?.[1] ?? 0)), 0);
  return `v${String(max + 1).padStart(3, '0')}`;
}

/**
 * Gives an id to the rows without one (a row another import added) and a new one to a row whose id an earlier row already
 * has (two tools numbering at once), in file order; returns how many it gave. Results are named by id: two rows, one id
 * would overwrite each other.
 */
export function fillIds(rows: ManifestRow[]): number {
  let given = 0;
  const used = new Set<string>();
  for (const r of rows) {
    if (!r.id || used.has(r.id)) {
      r.id = nextId(rows);
      given++;
    }
    used.add(r.id);
  }
  return given;
}

/** What `ffprobe -print_format json -show_format -show_streams` says of a file, the part used here. */
export interface FfprobeJson {
  streams?: {
    codec_type?: string;
    codec_name?: string;
    width?: number;
    height?: number;
    avg_frame_rate?: string;
    r_frame_rate?: string;
    tags?: Record<string, string>;
    side_data_list?: { rotation?: number }[];
  }[];
  format?: { duration?: string; tags?: Record<string, string> };
}

const rate = (r?: string) => {
  const [num, den] = (r ?? '0/1').split('/').map(Number);
  return den ? num / den : 0;
};

/**
 * A date tag as it is when it looks like a date, else empty: the tag is whatever the file's maker wrote, and a value such as
 * `=HYPERLINK(…)` would become a live formula in the manifest opened in Excel.
 */
const dateOnly = (tag?: string) => (tag && /^[0-9][0-9TZ:.+\- ]*$/.test(tag) ? tag : '');

/** The technical columns of a video from its ffprobe output; null when the file has no video stream. */
export function technicalColumns(
  probe: FfprobeJson,
): Pick<ManifestRow, 'date' | 'duree_s' | 'largeur' | 'hauteur' | 'fps' | 'codec' | 'orientation'> | null {
  const video = probe.streams?.find((s) => s.codec_type === 'video');
  if (!video) return null;
  const rotation = Math.abs(
    Number(video.side_data_list?.find((d) => d.rotation !== undefined)?.rotation ?? video.tags?.rotate ?? 0),
  );
  const sideways = rotation % 180 === 90;
  const width = (sideways ? video.height : video.width) ?? 0;
  const height = (sideways ? video.width : video.height) ?? 0;
  const tags = probe.format?.tags ?? {};
  const fps = rate(video.avg_frame_rate) || rate(video.r_frame_rate);
  return {
    date: dateOnly(tags['com.apple.quicktime.creationdate'] ?? tags.creation_time ?? video.tags?.creation_time),
    duree_s: (Math.round(Number(probe.format?.duration ?? 0) * 10) / 10).toString(),
    largeur: String(width),
    hauteur: String(height),
    fps: (Math.round(fps * 100) / 100).toString(),
    codec: video.codec_name ?? '',
    orientation: width >= height ? 'paysage' : 'portrait',
  };
}

/**
 * The given ids, in that order; else the usable rows ("oui", then "partiel") that have an id, in the manifest's order, `count`
 * of them (5). A row without an id (another import added it; `make base-add` numbers it) cannot be named, so it is left out.
 */
export function pickForEval(rows: ManifestRow[], options: { ids?: string[]; count?: number }): ManifestRow[] {
  if (options.ids?.length) {
    const byId = new Map(rows.map((r) => [r.id, r]));
    const unknown = options.ids.filter((id) => !byId.has(id));
    if (unknown.length) throw new Error(`not in the manifest: ${unknown.join(', ')}`);
    return options.ids.map((id) => byId.get(id)!);
  }
  const rank = (r: ManifestRow) => (r.utilisable === 'oui' ? 0 : r.utilisable === 'partiel' ? 1 : 2);
  return rows
    .filter((r) => r.id && rank(r) < 2)
    .sort((a, b) => rank(a) - rank(b))
    .slice(0, options.count ?? 5);
}

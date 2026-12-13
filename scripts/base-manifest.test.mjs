import { describe, expect, it } from 'vitest';
import {
  columnIndex,
  decodeManifest,
  describeProbe,
  ensureColumns,
  detectSeparator,
  freeName,
  isVideo,
  knownEntries,
  nextId,
  parseCsv,
  safeName,
  settledFiles,
  toRow,
  withId,
  writeCsv,
} from './base-manifest.mjs';

describe('CSV', () => {
  it('round-trips quotes, separators and newlines', () => {
    const rows = [
      ['a', 'b;c', 'd'],
      ['say "hi"', 'two\nlines', ''],
    ];
    expect(parseCsv(writeCsv(rows, ';'), ';')).toEqual(rows);
    expect(parseCsv(writeCsv(rows, ','), ',')).toEqual(rows);
  });

  it('drops a BOM and blank lines, detects the separator', () => {
    const text = '\uFEFFchemin;date\r\n\r\nx;2026-01-01\r\n';
    expect(detectSeparator(text)).toBe(';');
    expect(parseCsv(text)).toEqual([
      ['chemin', 'date'],
      ['x', '2026-01-01'],
    ]);
    expect(detectSeparator('a,b\n')).toBe(',');
  });
});

describe('manifest columns', () => {
  it('maps fields onto an existing header by alias, ignoring accents and case', () => {
    const header = ["Chemin d'origine", 'Durée', 'Angle de vue', 'Notes'];
    expect(columnIndex(header)).toMatchObject({ chemin: 0, duree_s: 1, angle: 2, drive_id: -1 });
    expect(toRow(header, { chemin: 'p', duree_s: '3.0', drive_id: 'x' })).toEqual(['p', '3.0', '', '']);
  });

  it('fills the columns base-add.ts fills: id, width, height, hint, date added', () => {
    const header = ['id', 'chemin', 'largeur', 'hauteur', 'indice', 'ajoute_le'];
    const row = { id: 'v010', chemin: 'p', largeur: '1080', hauteur: '1920', indice: 'depot', ajoute_le: '2026-12-14' };
    expect(toRow(header, row)).toEqual(['v010', 'p', '1080', '1920', 'depot', '2026-12-14']);
  });

  it('gives the next vNNN id, and none without an id column', () => {
    const header = ['chemin', 'id'];
    expect(nextId(header, [])).toBe('v001');
    expect(
      nextId(header, [
        ['a', 'v009'],
        ['b', ''],
        ['c', 'x12'],
        ['d', 'v539'],
      ]),
    ).toBe('v540');
    expect(nextId(['chemin'], [['a']])).toBe('');
  });

  it('knows the videos already listed, by Drive id or by path (case-insensitive)', () => {
    const header = ['chemin', 'drive_id'];
    const { ids, paths } = knownEntries(header, [
      ['C:\\V\\A.mp4', 'id1'],
      ['C:\\V\\b.mov', ''],
    ]);
    expect(ids.has('id1')).toBe(true);
    expect(ids.size).toBe(1);
    expect(paths.has('c:\\v\\a.mp4')).toBe(true);
  });
});

describe('existing manifests', () => {
  it('reads UTF-8, and Windows-1252 from Excel, keeping accents', () => {
    expect(decodeManifest(new TextEncoder().encode('Entraînement'))).toBe('Entraînement');
    expect(
      decodeManifest(Uint8Array.from([0x45, 0x6e, 0x74, 0x72, 0x61, 0xee, 0x6e, 0x65, 0x6d, 0x65, 0x6e, 0x74])),
    ).toBe('Entraînement');
  });

  it('adds the missing identifying columns and pads the rows', () => {
    const { header, rows } = ensureColumns(['Fichier vidéo', 'Durée'], [['x'], ['y', '3']], ['chemin', 'drive_id']);
    expect(header).toEqual(['Fichier vidéo', 'Durée', 'chemin', 'drive_id']);
    expect(rows).toEqual([
      ['x', '', '', ''],
      ['y', '3', '', ''],
    ]);
    const same = { header: ['chemin', 'drive_id'], rows: [['a', 'b']] };
    expect(ensureColumns(same.header, same.rows, ['chemin', 'drive_id'])).toEqual(same);
  });
});

describe('describeProbe', () => {
  const base = {
    format: { duration: '12.345', tags: { creation_time: '2026-11-30T18:02:00.000000Z' } },
    streams: [
      { codec_type: 'audio', codec_name: 'aac' },
      { codec_type: 'video', codec_name: 'hevc', width: 1920, height: 1080, avg_frame_rate: '30000/1001' },
    ],
  };

  it('reads date, duration, resolution, fps, codec and orientation', () => {
    expect(describeProbe(base)).toEqual({
      date: '2026-11-30',
      duree_s: '12.3',
      resolution: '1920x1080',
      largeur: '1920',
      hauteur: '1080',
      fps: '29.97',
      codec: 'hevc',
      orientation: 'paysage',
    });
  });

  it('swaps width and height for a phone video turned a quarter', () => {
    const turned = structuredClone(base);
    turned.streams[1].side_data_list = [{ rotation: -90 }];
    expect(describeProbe(turned)).toMatchObject({
      resolution: '1080x1920',
      largeur: '1080',
      hauteur: '1920',
      orientation: 'portrait',
    });
    const tagged = structuredClone(base);
    tagged.streams[1].tags = { rotate: '270' };
    expect(describeProbe(tagged)).toMatchObject({ orientation: 'portrait' });
  });

  it('falls back on the given date, and returns null without a video stream', () => {
    const undated = structuredClone(base);
    delete undated.format.tags;
    expect(describeProbe(undated, '2025-05-01T10:00:00Z').date).toBe('2025-05-01');
    expect(describeProbe({ streams: [{ codec_type: 'audio' }] })).toBeNull();
  });
});

describe('files', () => {
  it('recognizes videos by MIME type or extension', () => {
    expect(isVideo({ name: 'x.bin', mimeType: 'video/mp4' })).toBe(true);
    expect(isVideo({ name: 'IMG_1.MOV', mimeType: 'application/octet-stream' })).toBe(true);
    expect(isVideo({ name: 'notes.pdf', mimeType: 'application/pdf' })).toBe(false);
    expect(isVideo({ name: 'IMG_2.MOV', mimeType: 'application/vnd.google-apps.shortcut' })).toBe(false);
  });

  it('makes Windows-safe names', () => {
    expect(safeName('a:b/c?.mp4')).toBe('a_b_c_.mp4');
    expect(safeName('clip. ')).toBe('clip');
    expect(safeName('...')).toBe('video');
    expect(withId('IMG_1.MOV', 'abc')).toBe('IMG_1-abc.MOV');
    expect(withId('clip', 'abc')).toBe('clip-abc');
  });
});

describe('drop folder', () => {
  it('takes a file once its size and time have not moved for the delay', () => {
    const t = 1_000_000;
    const a = { size: 10, mtimeMs: 5 };
    // First sighting: never ready, whatever the delay.
    let run = settledFiles({}, { a }, t, 0);
    expect(run.ready).toEqual([]);
    expect(run.state.a.since).toBe(t);
    // Unchanged but not long enough, then long enough.
    expect(settledFiles(run.state, { a }, t + 9 * 60e3, 10 * 60e3).ready).toEqual([]);
    run = settledFiles(run.state, { a }, t + 10 * 60e3, 10 * 60e3);
    expect(run.ready).toEqual(['a']);
    expect(run.state.a.since).toBe(t);
  });

  it('starts over when a file grows, and forgets files gone', () => {
    const before = { a: { size: 10, mtimeMs: 5, since: 0 }, gone: { size: 1, mtimeMs: 1, since: 0 } };
    const run = settledFiles(before, { a: { size: 20, mtimeMs: 6 } }, 100, 10);
    expect(run.ready).toEqual([]);
    expect(run.state).toEqual({ a: { size: 20, mtimeMs: 6, since: 100 } });
  });

  it('finds a free name', () => {
    const taken = new Set(['clip.mp4', 'clip (2).mp4']);
    expect(freeName('new.mp4', (n) => taken.has(n))).toBe('new.mp4');
    expect(freeName('clip.mp4', (n) => taken.has(n))).toBe('clip (3).mp4');
  });

  it('knows the content hashes of the manifest', () => {
    const header = ['chemin', 'empreinte'];
    const { hashes } = knownEntries(header, [
      ['C:/v/a.mp4', 'ABC'],
      ['C:/v/b.mp4', ''],
    ]);
    expect([...hashes]).toEqual([['abc', 'C:/v/a.mp4']]);
  });
});

import { describe, expect, it } from 'vitest';
import {
  MANIFEST_COLUMNS,
  blankRow,
  detectSeparator,
  emptyManifest,
  fillIds,
  formatManifest,
  nextId,
  parseCsv,
  parseManifest,
  pickForEval,
  technicalColumns,
  type ManifestRow,
} from './videoBase';

const row = (over: Partial<ManifestRow>): ManifestRow => ({ ...blankRow(), ...over }) as ManifestRow;

describe('manifest CSV', () => {
  it('reads quoted fields with separators, quotes and line breaks', () => {
    expect(parseCsv('a;"b;c";"d ""e"""\r\n"f\ng";h\n')).toEqual([
      ['a', 'b;c', 'd "e"'],
      ['f\ng', 'h'],
    ]);
  });

  it('tells the separator from the header', () => {
    expect(detectSeparator('\uFEFFid;chemin;raison\r\nv1;a,b;c')).toBe(';');
    expect(detectSeparator('chemin,source,drive_id\n')).toBe(',');
  });

  it('gives back what it wrote, BOM and all', () => {
    const manifest = emptyManifest();
    manifest.rows = [
      row({ id: 'v001', chemin: 'D:\\videos\\a;b.mov', raison: 'il dit "non"', utilisable: 'non' }),
      row({ id: 'v002', chemin: '/videos/c.mp4', raison: 'deux\nlignes', fps: '29.97' }),
    ];
    const text = formatManifest(manifest);
    expect(text.startsWith('\uFEFFid;chemin;')).toBe(true);
    expect(parseManifest(text)).toEqual(manifest);
  });

  it("keeps another tool's file as it is: separator, its own columns, their order; ours go after", () => {
    const text = 'chemin,drive_id,utilisable,notes\r\n/x.mp4,1AbC,a evaluer,"vu, à revoir"\r\n';
    const manifest = parseManifest(text);
    expect(manifest.sep).toBe(',');
    const [r] = manifest.rows;
    expect(r.chemin).toBe('/x.mp4');
    expect(r.drive_id).toBe('1AbC');
    expect(r.notes).toBe('vu, à revoir');
    expect(r.id).toBe('');
    expect(fillIds(manifest.rows)).toBe(1);
    const back = formatManifest(manifest).split('\r\n');
    expect(back[0]).toBe(
      `\uFEFFchemin,drive_id,utilisable,notes,${MANIFEST_COLUMNS.filter((c) => !['chemin', 'utilisable'].includes(c)).join(',')}`,
    );
    expect(back[1].startsWith('/x.mp4,1AbC,a evaluer,"vu, à revoir",v001,')).toBe(true);
  });

  it('refuses a file that is not a manifest', () => {
    expect(() => parseManifest('a;b\r\n1;2\r\n')).toThrow(/chemin/);
  });

  it('numbers after the highest id, and fills the missing ones in file order', () => {
    expect(nextId([])).toBe('v001');
    expect(nextId([row({ id: 'v009' }), row({ id: 'v120' }), row({ id: 'x' })])).toBe('v121');
    const rows = [row({ id: '' }), row({ id: 'v005' }), row({ id: '' })];
    expect(fillIds(rows)).toBe(2);
    expect(rows.map((r) => r.id)).toEqual(['v006', 'v005', 'v007']);
  });

  it('renumbers the second of two rows with the same id', () => {
    const rows = [row({ id: 'v006' }), row({ id: 'v005' }), row({ id: 'v006' })];
    expect(fillIds(rows)).toBe(1);
    expect(rows.map((r) => r.id)).toEqual(['v006', 'v005', 'v007']);
  });
});

describe('technicalColumns', () => {
  it('turns a phone clip stored sideways and reads its Apple date', () => {
    const cols = technicalColumns({
      streams: [
        { codec_type: 'audio', codec_name: 'aac' },
        {
          codec_type: 'video',
          codec_name: 'hevc',
          width: 1920,
          height: 1080,
          avg_frame_rate: '30000/1001',
          side_data_list: [{ rotation: -90 }],
        },
      ],
      format: { duration: '12.345', tags: { 'com.apple.quicktime.creationdate': '2024-06-05T21:12:00+0200' } },
    });
    expect(cols).toEqual({
      date: '2024-06-05T21:12:00+0200',
      duree_s: '12.3',
      largeur: '1080',
      hauteur: '1920',
      fps: '29.97',
      codec: 'hevc',
      orientation: 'portrait',
    });
  });

  it('falls back on r_frame_rate and creation_time, and gives null without a video stream', () => {
    const cols = technicalColumns({
      streams: [
        {
          codec_type: 'video',
          codec_name: 'h264',
          width: 1280,
          height: 720,
          avg_frame_rate: '0/0',
          r_frame_rate: '25/1',
        },
      ],
      format: { duration: '3', tags: { creation_time: '2022-04-03T10:35:46.000000Z' } },
    });
    expect(cols?.fps).toBe('25');
    expect(cols?.date).toBe('2022-04-03T10:35:46.000000Z');
    expect(cols?.orientation).toBe('paysage');
    expect(technicalColumns({ streams: [{ codec_type: 'audio' }] })).toBeNull();
  });

  it('leaves out a date tag that is not a date (it could be a formula in Excel)', () => {
    const cols = technicalColumns({
      streams: [{ codec_type: 'video', width: 10, height: 10, avg_frame_rate: '25/1' }],
      format: { tags: { 'com.apple.quicktime.creationdate': '=HYPERLINK("http://x","clic")' } },
    });
    expect(cols?.date).toBe('');
  });
});

describe('pickForEval', () => {
  const rows = [
    row({ id: 'v001', utilisable: 'partiel' }),
    row({ id: 'v002', utilisable: 'non' }),
    row({ id: 'v003', utilisable: 'oui' }),
    row({ id: 'v004', utilisable: 'à estimer' }),
    row({ id: 'v005', utilisable: 'oui' }),
    row({ id: '', utilisable: 'oui' }),
  ];

  it('takes the usable ones first, then the partly usable, in the manifest order, never one without an id', () => {
    expect(pickForEval(rows, { count: 3 }).map((r) => r.id)).toEqual(['v003', 'v005', 'v001']);
    expect(pickForEval(rows, { count: 10 }).map((r) => r.id)).toEqual(['v003', 'v005', 'v001']);
  });

  it('takes the given ids as they are, and names the unknown ones', () => {
    expect(pickForEval(rows, { ids: ['v002', 'v001'] }).map((r) => r.id)).toEqual(['v002', 'v001']);
    expect(() => pickForEval(rows, { ids: ['v001', 'v999'] })).toThrow(/v999/);
  });
});

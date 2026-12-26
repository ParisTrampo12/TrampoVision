import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { notationClipArgs } from './notationClip';

const installed = (tool: string) => spawnSync(tool, ['-version']).status === 0;

describe('notationClipArgs', () => {
  it('cuts the window and drops the metadata of the source', () => {
    const args = notationClipArgs('in.mp4', 1.25, 3.5, 'out.mp4');
    const after = (name: string) => args[args.indexOf(name) + 1];
    expect(after('-ss')).toBe('1.250');
    expect(after('-t')).toBe('2.250');
    // Output options: before `-i` they would not apply to the clip.
    expect(args.indexOf('-map_metadata')).toBeGreaterThan(args.indexOf('-i'));
    expect(after('-map_metadata')).toBe('-1');
    expect(after('-map_chapters')).toBe('-1');
    expect(args.at(-1)).toBe('out.mp4');
  });

  // The real thing, where ffmpeg is installed (made-up position, in the middle of the sea).
  it.skipIf(!installed('ffmpeg') || !installed('ffprobe'))(
    'leaves no position, date or device in the clip',
    () => {
      const dir = mkdtempSync(join(tmpdir(), 'notation-clip-'));
      const tags = (file: string) =>
        execFileSync('ffprobe', [
          '-v',
          'error',
          '-show_entries',
          'format_tags:stream_tags',
          '-of',
          'json',
          file,
        ]).toString();
      try {
        const [source, clip] = [join(dir, 'source.mp4'), join(dir, 'clip.mp4')];
        const made = ['location=+00.0000-030.0000/', 'creation_time=2020-01-02T03:04:05Z', 'title=phone'];
        execFileSync('ffmpeg', [
          ...['-v', 'error', '-f', 'lavfi', '-i', 'testsrc=size=64x64:rate=10:duration=2'],
          ...made.flatMap((m) => ['-metadata', m]),
          ...['-metadata:s:v', 'creation_time=2020-01-02T03:04:05Z', '-pix_fmt', 'yuv420p', source],
        ]);
        expect(tags(source)).toContain('creation_time');
        expect(tags(source)).toContain('-030.0000');
        execFileSync('ffmpeg', notationClipArgs(source, 0.5, 1.5, clip));
        expect(tags(clip)).not.toMatch(/location|creation_time|title|-030\.0000|2020/);
      } finally {
        rmSync(dir, { recursive: true, force: true });
      }
    },
    30_000,
  );
});

/**
 * Pistes for the jumps of the PT12 rating page that were cut without a proposition (website issue #199):
 *   make notation-pistes JUMPS=jumps.json RESULTS=<folder>[,<folder>] [OUT=eval/notation-pistes]
 *
 * JUMPS: the jumps to fill, {"jumps": [{"videoId", "apexS"}]} (a list under "clips" is read too). RESULTS: folders searched
 * (recursively, comma-separated) for analyses (`<id>.pose.json`, as `make base-eval` files them), known by the video id they
 * carry; when two analyses carry the same video id, the last folder given wins (give the newest run last). Each analysis is
 * read again with the current code, and each jump gets the proposition of the jump at the nearest apex (0.3 s at most), as
 * `make notation-clips` would have written it.
 * Writes `<OUT>/pistes.json` ({"pistes": [{"videoId", "apexS", "proposition"}]}: what `notation-envoi.py --pistes` of the
 * website repo uploads; the site never replaces a piste already online) and `<OUT>/sans-piste.json` (each jump left
 * without one, and why: src/eval/notationPistes.ts). Data stays out of the repository (the default place is under eval/).
 */
import { mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { seriesRecords } from '../src/dataset/seriesRecords';
import { findPistes, type AnalyzedVideo, type WantedJump } from '../src/eval/notationPistes';

const args = process.argv.slice(2);
const flag = (name: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const jumpsPath = flag('--jumps');
const results = flag('--results');
const outDir = flag('--out') ?? 'eval/notation-pistes';
if (!jumpsPath || !results) {
  console.error('usage: notation-pistes --jumps jumps.json --results <folder>[,<folder>] [--out eval/notation-pistes]');
  process.exit(2);
}

function* files(dir: string): Generator<string> {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else yield path;
  }
}

const list = JSON.parse(readFileSync(jumpsPath, 'utf8')) as { jumps?: WantedJump[]; clips?: WantedJump[] };
const wanted = (list.jumps ?? list.clips ?? []).map(({ videoId, apexS }) => ({ videoId, apexS }));
if (!wanted.length || wanted.some((w) => typeof w.videoId !== 'string' || typeof w.apexS !== 'number')) {
  console.error(`${jumpsPath}: a list "jumps" of {videoId, apexS} expected.`);
  process.exit(1);
}
const needed = new Set(wanted.map((w) => w.videoId));

// Video id → analysis file; the last folder given wins.
const analysis = new Map<string, string>();
for (const dir of results.split(',')) {
  for (const f of files(dir)) {
    if (!f.endsWith('.pose.json')) continue;
    let videoId: string | undefined;
    try {
      videoId = (JSON.parse(readFileSync(f, 'utf8')) as { source?: { videoId?: string } }).source?.videoId;
    } catch {
      continue;
    }
    if (videoId && needed.has(videoId)) analysis.set(videoId, f);
  }
}

const videos = new Map<string, AnalyzedVideo>();
for (const [videoId, f] of analysis) {
  // One analysis the current code cannot read (other series version, no frame) leaves its jumps as `no-analysis`.
  try {
    videos.set(videoId, seriesRecords(readFileSync(f, 'utf8'), basename(f).replace(/\.pose\.json$/, '')));
  } catch (e) {
    console.error(
      `${f}: not read again (${e instanceof Error ? e.message : String(e)}); its jumps stay without a piste.`,
    );
  }
}
const { pistes, without } = findPistes(wanted, videos);

mkdirSync(outDir, { recursive: true });
writeFileSync(
  join(outDir, 'pistes.json'),
  JSON.stringify(
    { pistes: pistes.map(({ videoId, apexS, proposition }) => ({ videoId, apexS, proposition })) },
    null,
    2,
  ) + '\n',
);
writeFileSync(join(outDir, 'sans-piste.json'), JSON.stringify({ sansPiste: without }, null, 2) + '\n');
const reasons = new Map<string, number>();
for (const w of without) reasons.set(w.reason, (reasons.get(w.reason) ?? 0) + 1);
console.log(
  `${wanted.length} jump(s), ${videos.size}/${needed.size} video(s) analyzed: ${pistes.length} with a piste.`,
);
for (const [reason, n] of reasons) console.log(`  without: ${n} ${reason}`);
console.log(`Written: ${join(outDir, 'pistes.json')}, ${join(outDir, 'sans-piste.json')}.`);

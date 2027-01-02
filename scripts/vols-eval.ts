/**
 * The jumps the app finds and names with its own reading of the flights, or with the one of the native chain
 * (`AnalysisOptions.nativeFlights`), on saved poses (issue #108). Called by tools/factory/vols.py, which judges them, not by hand:
 *   npx vite-node scripts/vols-eval.ts --variante allumee --demande demande.json --sortie vols.json
 * demande.json: {"videos": [{"videoId", "poses"}], "sauts": [{"videoId", "apexS"}]} (`sauts`: what `notation-pistes` would be asked).
 * Gives the jumps as the app names them (with the twist read from the 2D skeleton), as the rating tools do (without), and the
 * outcome of `notation-pistes`. Changes nothing in the app.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { NATIVE_JUMP_OPTIONS } from '../src/analysis/jumpCycles';
import { seriesRecords } from '../src/dataset/seriesRecords';
import { findPistes, hasPiste, propositionOf, type AnalyzedVideo, type WantedJump } from '../src/eval/notationPistes';
import { analyzeTwist } from '../src/pose3d/twist';
import { analyzeSkills } from '../src/skills/analyzeSkills';
import { analyzeTwist2d } from '../src/skills/twist2d';
import type { SkillPrediction } from '../src/skills/types';

const args = process.argv.slice(2);
const flag = (name: string) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const demande = flag('--demande');
const sortie = flag('--sortie');
/** `native`: the option; `jumps`: what it turns on in the search of the flights (the rest of it is the center of mass seen from the side). */
const ALL = { ...NATIVE_JUMP_OPTIONS };
const VARIANTS: Record<string, { native: boolean; jumps: Partial<typeof ALL> }> = {
  eteinte: { native: false, jumps: ALL },
  allumee: { native: true, jumps: ALL },
  profil: { native: true, jumps: {} },
  'profil-trous': { native: true, jumps: { flightsIntoHoles: ALL.flightsIntoHoles } },
  'profil-chute': { native: true, jumps: { minFreeFallShare: ALL.minFreeFallShare } },
};

const variant = VARIANTS[flag('--variante') ?? ''];
if (!variant || !demande || !sortie) {
  console.error(
    `usage: vols-eval --variante <${Object.keys(VARIANTS).join('|')}> --demande demande.json --sortie vols.json`,
  );
  process.exit(2);
}
for (const k of Object.keys(ALL)) delete NATIVE_JUMP_OPTIONS[k as keyof typeof ALL];
Object.assign(NATIVE_JUMP_OPTIONS, variant.jumps);

const { videos, sauts } = JSON.parse(readFileSync(demande, 'utf8')) as {
  videos: { videoId: string; poses: string }[];
  sauts: WantedJump[];
};

const named = (apexS: number, p: SkillPrediction) => {
  const { elementId: _, ...move } = propositionOf(p);
  return { apexS, propositions: hasPiste(move) ? [move] : [] };
};

const appli: Record<string, object> = {};
const notation: Record<string, object> = {};
const analyzed = new Map<string, AnalyzedVideo>();
for (const { videoId, poses } of videos) {
  let read: ReturnType<typeof seriesRecords>;
  try {
    read = seriesRecords(readFileSync(poses, 'utf8'), videoId, variant.native);
  } catch (e) {
    // Left out: vols.py counts the video as not read, without any jump.
    console.error(`${videoId}: not read (${e instanceof Error ? e.message : String(e)})`);
    continue;
  }
  analyzed.set(videoId, read);
  const { track, result, records } = read;
  const clock = { time: result.time, fps: result.meta.fps, cycles: result.jumps.cycles };
  const skills = analyzeSkills(result, {
    ultra: track.ultra,
    twist: analyzeTwist({ world: track.world, ...clock }),
    twist2d: analyzeTwist2d({ frames: track.frames, ...clock }),
  });
  appli[videoId] = { sauts: skills.jumps.map((j, i) => named(records[i].timestamps.apexS, j.prediction)) };
  notation[videoId] = { sauts: records.map((r) => named(r.timestamps.apexS, r.prediction)) };
}
const pistes = findPistes(sauts, analyzed).pistes.map(({ videoId, apexS }) => ({ videoId, apexS }));
writeFileSync(sortie, JSON.stringify({ appli, notation, pistes }) + '\n');

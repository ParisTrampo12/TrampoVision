/**
 * The part of the native chain that is not a model (src/analysis/nativeChain.ts), for tools/nommage/amont.py, which starts it and talks
 * to it: one question a line on the standard input, one answer a line on the standard output. Not run by hand.
 *   plan:  { clip, boxes, grays: <file of float32>, gray: { width, height } } → { jobs, spans }
 *   serie: { id, poses, sortie: <file> } → { ok: true }, and the pose series is written
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { computeAnalysis } from '../src/analysis/computeAnalysis';
import { cameraPath, planOf, stridesOf, trackOf, type Clip, type Plan } from '../src/analysis/nativeChain';
import { buildPoseSeriesSet, toSeriesJson } from '../src/analysis/timeSeries';

const BACKEND = 'RTMPose-m Halpe26 + YOLOX-s HumanArt (native)';
let clip: Clip | null = null;
let plan: Plan | null = null;

const answer = (value: object) => process.stdout.write(JSON.stringify(value) + '\n');

for await (const line of createInterface({ input: process.stdin })) {
  const question = JSON.parse(line);
  if (question.plan) {
    const { boxes, grays, gray } = question.plan;
    clip = question.plan.clip as Clip;
    const bytes = readFileSync(grays);
    const pictures = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
    plan = planOf(clip, boxes, cameraPath(pictures, gray, boxes, clip));
    answer(plan);
  } else if (question.serie && clip && plan) {
    const { id, poses, sortie } = question.serie;
    const track = trackOf(clip, plan, poses, BACKEND);
    const result = computeAnalysis(track, { athleteHeightM: 1.75, calibration: null, scaleSource: 'athlete' });
    const info = { fileName: '', stride: stridesOf(clip.fps).fine, minVisibility: 0.4, calibration: null };
    writeFileSync(sortie, toSeriesJson(buildPoseSeriesSet([{ result, track, videoId: id }], info)));
    answer({ ok: true });
  }
}

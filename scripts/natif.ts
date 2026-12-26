/**
 * The part of the native chain that is not a model (src/analysis/nativeChain.ts), for tools/nommage/amont.py, which starts it and talks
 * to it: one question a line on the standard input, one answer a line on the standard output. Not run by hand.
 *   look:  { clip, boxes, grays: <file of float32>, gray: { width, height } } → { look }: the pictures left out (boxes null) to read after all
 *   gaps:  { read: [picture, boxes][] } → { gaps }: where the detector lost the jumper between two sightings
 *   plan:  { carried: { frame, box }[] } → { jobs, spans }
 *   serie: { id, poses, sortie: <file>, empreinte } → { ok: true }, and the pose series is written, with what naming reads of its jumps
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { computeAnalysis } from '../src/analysis/computeAnalysis';
import {
  betweenPictures,
  cameraPath,
  gapsOf,
  planOf,
  stridesOf,
  trackOf,
  type Carried,
  type Clip,
  type Plan,
} from '../src/analysis/nativeChain';
import type { PersonBox } from '../src/analysis/jumperTracks';
import { buildPoseSeriesSet, toSeriesJson } from '../src/analysis/timeSeries';
import { withTraits } from '../src/eval/jumpTraits';

const BACKEND = 'RTMPose-m Halpe26 + YOLOX-s HumanArt (native)';
let clip: Clip | null = null;
let plan: Plan | null = null;
let people: PersonBox[][] = [];
let camera: { x: number; y: number }[] = [];

const answer = (value: object) => process.stdout.write(JSON.stringify(value) + '\n');

for await (const line of createInterface({ input: process.stdin })) {
  const question = JSON.parse(line);
  if (question.look) {
    const { boxes, grays, gray } = question.look as {
      boxes: (PersonBox[] | null)[];
      grays: string;
      gray: { width: number; height: number };
    };
    clip = question.look.clip as Clip;
    const bytes = readFileSync(grays);
    const pictures = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
    // A picture left out hides the people of the one before from the measure of the camera's move.
    camera = cameraPath(
      pictures,
      gray,
      boxes.map((list, i) => list ?? boxes[i - 1] ?? []),
      clip,
    );
    const between = betweenPictures(clip, boxes, camera);
    people = between.filled;
    answer({ look: between.look });
  } else if (question.gaps && clip) {
    for (const [i, boxes] of question.gaps.read as [number, PersonBox[]][]) people[i] = boxes;
    answer({ gaps: gapsOf(clip, people, camera) });
  } else if (question.plan && clip) {
    plan = planOf(clip, people, camera, question.plan.carried as Carried[]);
    answer(plan);
  } else if (question.serie && clip && plan) {
    const { id, poses, sortie, empreinte } = question.serie;
    const track = trackOf(clip, plan, poses, BACKEND);
    const result = computeAnalysis(track, { athleteHeightM: 1.75, calibration: null, scaleSource: 'athlete' });
    const info = { fileName: '', stride: stridesOf(clip.fps).fine, minVisibility: 0.4, calibration: null };
    const series = toSeriesJson(buildPoseSeriesSet([{ result, track, videoId: id }], info));
    let written = series;
    try {
      written = withTraits(series, id, empreinte);
    } catch {
      // No jump to measure: the poses alone, which naming reads by itself.
    }
    writeFileSync(sortie, written);
    answer({ ok: true });
  }
}

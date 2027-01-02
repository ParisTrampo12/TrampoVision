/**
 * The part of the native chain that is not a model (src/analysis/nativeChain.ts), for tools/nommage/amont.py, which starts it and talks
 * to it: one question a line on the standard input, one answer a line on the standard output. Not run by hand.
 *   start: { width, height, gray: { width, height } } → nothing
 *   seen:  { gray: <base64, a byte a pixel>, boxes } → nothing: the pictures in order, as the detector goes; boxes null: it left this one out
 *   look:  { clip } → { look, jobs }: the pictures left out to read after all, and what the pose model can read at once: the jumper's
 *          places they will probably not change
 *   gaps:  { read: [picture, boxes][] } → { gaps }: where the detector lost the jumper between two sightings
 *   plan:  { carried: { frame, box }[] } → { jobs, spans }
 *   serie: { id, poses, sortie: <file>, empreinte } → { ok: true }, and the pose series is written, with what naming reads of its jumps
 */
import { writeFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { computeAnalysis } from '../src/analysis/computeAnalysis';
import {
  betweenPictures,
  cameraFollower,
  gapsOf,
  planOf,
  stridesOf,
  trackOf,
  type Carried,
  type Clip,
  type Plan,
  type PoseJob,
} from '../src/analysis/nativeChain';
import type { PersonBox } from '../src/analysis/jumperTracks';
import { buildPoseSeriesSet, toSeriesJson } from '../src/analysis/timeSeries';
import { withTraits } from '../src/eval/jumpTraits';

const BACKEND = 'RTMPose-m Halpe26 + YOLOX-s HumanArt (native)';
let clip: Clip | null = null;
let plan: Plan | null = null;
let follower: ReturnType<typeof cameraFollower> | null = null;
const seen: (PersonBox[] | null)[] = [];
let people: PersonBox[][] = [];
let camera: { x: number; y: number }[] = [];

const answer = (value: object) => process.stdout.write(JSON.stringify(value) + '\n');

for await (const line of createInterface({ input: process.stdin })) {
  const question = JSON.parse(line);
  if (question.start) {
    const { gray, ...size } = question.start;
    follower = cameraFollower(gray, size);
  } else if (question.seen && follower) {
    const boxes = question.seen.boxes as PersonBox[] | null;
    seen.push(boxes);
    follower.see(
      Float32Array.from(Buffer.from(question.seen.gray, 'base64'), (v) => v / 255),
      boxes,
    );
  } else if (question.look && follower) {
    clip = question.look.clip as Clip;
    camera = follower.path();
    const { look, filled } = betweenPictures(clip, seen, camera);
    people = filled;
    const { first } = stridesOf(clip.fps);
    const known = ({ frame, guessed }: PoseJob) => !guessed && !look.includes(frame / first);
    answer({ look, jobs: planOf(clip, people, camera).jobs.filter(known) });
  } else if (question.gaps && clip) {
    for (const [i, boxes] of question.gaps.read as [number, PersonBox[]][]) people[i] = boxes;
    answer({ gaps: gapsOf(clip, people, camera) });
  } else if (question.plan && clip) {
    plan = planOf(clip, people, camera, question.plan.carried as Carried[]);
    answer(plan);
  } else if (question.serie && clip && plan) {
    const { id, poses, sortie, empreinte } = question.serie;
    const track = trackOf(clip, plan, poses, BACKEND);
    const result = computeAnalysis(track, {
      athleteHeightM: 1.75,
      calibration: null,
      scaleSource: 'athlete',
      nativeFlights: true,
    });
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

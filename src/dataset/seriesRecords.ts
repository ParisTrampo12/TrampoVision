import { computeAnalysis } from '../analysis/computeAnalysis';
import { parsePoseSeries } from '../analysis/timeSeries';
import { analyzeTwist } from '../pose3d/twist';
import { analyzeSkills } from '../skills/analyzeSkills';
import { buildJumpRecord } from './record';
import type { AnalysisResult, PoseTrack } from '../analysis/types';
import type { FrameShape } from '../skills/frameShape';
import type { JumpRecord } from './types';

/**
 * The jumps of a pose series (`Save analysis`, or what `make base-eval` files), analyzed again with the current code (its
 * first athlete), as the app would save them, with the length of the series in seconds. `fallbackId` names the video when
 * the series carries no video id. `track`, `result` and `shape` are what the records were made from. `nativeFlights`: the flights as the native
 * chain reads them (`AnalysisOptions.nativeFlights`), for the naming of tools/nommage.
 */
export function seriesRecords(
  text: string,
  fallbackId: string,
  nativeFlights = false,
): { records: JumpRecord[]; durationS: number; track: PoseTrack; result: AnalysisResult; shape: FrameShape } {
  const { track, calibration, settings, source } = parsePoseSeries(text);
  const result = computeAnalysis(track, {
    athleteHeightM: settings.athleteHeightM,
    scaleSource: settings.scaleSource,
    minVisibility: settings.minVisibility,
    calibration: calibration ?? undefined,
    nativeFlights,
  });
  const twist = analyzeTwist({
    world: track.world,
    time: result.time,
    fps: result.meta.fps,
    cycles: result.jumps.cycles,
  });
  const skills = analyzeSkills(result, { ultra: track.ultra, twist });
  const ctx = {
    videoId: source.videoId ?? fallbackId,
    fileName: source.fileName,
    result,
    skills,
    twist,
  };
  return {
    records: skills.jumps.map((_, k) => buildJumpRecord(ctx, k, k + 1)),
    durationS: track.times.length ? track.times[track.times.length - 1] : 0,
    track,
    result,
    shape: skills.frames,
  };
}

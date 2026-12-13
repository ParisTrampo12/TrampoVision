/**
 * Pistes (the app's guess) for jumps already on the PT12 rating page that were cut without one (website issue #199): each wanted
 * jump is paired with the jump of a new analysis of its video at the nearest apex, and gets that jump's proposition, in the
 * format `make notation-clips` writes into clips.json. A jump that cannot get one says why (`NoPisteReason`).
 */
import type { JumpRecord } from '../dataset/types';
import type { SkillPrediction } from '../skills/types';
import { matchJumps } from './notationPlan';

/** The proposition of clips.json: the element of the table, else the movement measured. Empty when the app said nothing. */
export interface Proposition {
  elementId?: string;
  somersaults?: number;
  direction?: string | null;
  halfTwists?: number;
  position?: string;
}

export function propositionOf(p: SkillPrediction): Proposition {
  const m = p.movement;
  return {
    ...(p.elementId ? { elementId: p.elementId } : {}),
    ...(m
      ? { somersaults: m.somersaults, direction: m.direction, halfTwists: m.twists * 2, position: m.position }
      : {}),
  };
}

export function hasPiste(p: Proposition | null | undefined): boolean {
  return !!p && (!!p.elementId || p.somersaults != null || p.halfTwists != null || p.position != null);
}

export type NoPisteReason =
  /** No analysis of the video. */
  | 'no-analysis'
  /** No jump of the new analysis near this apex: the jumper was not found there. */
  | 'jump-not-found'
  /** The takeoff is before the start of the video: the clip begins in the air. */
  | 'cut-at-start'
  /** The landing is after the end of the video. */
  | 'cut-at-end'
  /** Takeoff or landing not found inside the video (the jumper lost on that frame range). */
  | 'takeoff-or-landing-lost'
  /** The jump was found, but the classifier named nothing (no movement, no element). */
  | 'not-named';

export interface WantedJump {
  videoId: string;
  apexS: number;
}

export interface AnalyzedVideo {
  records: JumpRecord[];
  /** Length of the analyzed video, in seconds. */
  durationS: number;
}

export interface PistesResult {
  pistes: (WantedJump & { proposition: Proposition; foundApexS: number })[];
  without: (WantedJump & { reason: NoPisteReason; foundApexS: number | null })[];
}

/** Within this many seconds of the start or the end of the video, a jump cut off is cut by the video itself. */
export const EDGE_S = 1;

export function findPistes(
  wanted: WantedJump[],
  videos: Map<string, AnalyzedVideo>,
  { toleranceS = 0.3 }: { toleranceS?: number } = {},
): PistesResult {
  const result: PistesResult = { pistes: [], without: [] };
  const found = wanted.map(() => null as JumpRecord | null);
  for (const [videoId, video] of videos) {
    const mine = wanted.map((w, i) => ({ w, i })).filter((x) => x.w.videoId === videoId);
    const fresh = video.records.map((r) => ({ videoId, apexS: r.timestamps.apexS, file: '' }));
    const pairs = matchJumps(
      mine.map((x) => ({ ...x.w, notes: 0 })),
      fresh,
      toleranceS,
    );
    for (const [k, j] of pairs) found[mine[k].i] = video.records[j];
  }
  wanted.forEach((w, i) => {
    const video = videos.get(w.videoId);
    const r = found[i];
    if (!video) return result.without.push({ ...w, reason: 'no-analysis', foundApexS: null });
    if (!r) return result.without.push({ ...w, reason: 'jump-not-found', foundApexS: null });
    const proposition = propositionOf(r.prediction);
    if (hasPiste(proposition)) return result.pistes.push({ ...w, proposition, foundApexS: r.timestamps.apexS });
    result.without.push({ ...w, reason: reasonOf(r, video.durationS), foundApexS: r.timestamps.apexS });
  });
  return result;
}

function reasonOf(r: JumpRecord, durationS: number): NoPisteReason {
  if (r.prediction.failure?.kind !== 'cut-off') return 'not-named';
  const { takeoffS, landingS, apexS } = r.timestamps;
  if (takeoffS == null && apexS <= EDGE_S) return 'cut-at-start';
  if (landingS == null && apexS >= durationS - EDGE_S) return 'cut-at-end';
  return 'takeoff-or-landing-lost';
}

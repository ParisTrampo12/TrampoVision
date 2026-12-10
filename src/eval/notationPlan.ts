/**
 * Replacing the clips of the PT12 jump rating page after a new cut (website issue #181), without losing a rating.
 *
 * Inputs: the jumps online (`python outils/notation-envoi.py --clips` in the website repo: videoId, apexS, number of ratings),
 * the new clips (`clips.json` of `make notation-clips`) and, when there is one, a reference of the flights per video (the
 * RTMPose-x reference of tools/reference, `<id>.vols.json`).
 * Rules:
 * - a jump online that has a rating is always kept; a new clip of the same jump (same video, apex within `toleranceS`) is
 *   then not added, so the jump is not shown twice;
 * - a jump online without rating that the new cut also finds is kept as it is (it is not wrong);
 * - a new clip that matches no jump online is added;
 * - a jump online without rating that the new cut does not find is removed only when it is wrong: the reference has the
 *   video and none of its flights holds the apex. Without a reference for the video, or when the apex is in a reference
 *   flight (the new cut may have missed a real jump), it stays. A reference is trusted only when it saw the jumper at least
 *   half of the time and found flights (`trustedReference`), only up to a second before where it was computed (`untilS`),
 *   and only where it saw the jumper on every image around the apex (`seen`);
 * - a new clip of a jump removed earlier (the site lists removed jumps with `retire`) is not added back.
 * The site removes a jump only if it still has no rating at that moment, and hides it without deleting anything.
 *
 * Video ids: `make base-eval` hashes the H.264 copy it makes, which differs from one run to the next, so the same video can
 * have another id in the new cut. `alias` gives each id the video's stable name (the manifest id, v001…): jumps are compared
 * and the reference looked up by it, and a new clip of a video already online takes the id it has online, so a video keeps
 * one id on the page and in its exports.
 */

export interface OnlineJump {
  videoId: string;
  apexS: number;
  jumpId?: number | null;
  notes: number;
  /** Removed from the page earlier (hidden by the site, never deleted). */
  retire?: boolean;
}

export interface NewClip {
  videoId: string;
  apexS: number;
  jumpId?: number;
  file: string;
  [key: string]: unknown;
}

export interface Flight {
  debut_s: number;
  fin_s: number;
}

/** The flights of a video's reference, and where it stops (its last image, or `max_s`; null: unknown, the whole video). */
export interface ReferenceVideo {
  flights: Flight[];
  untilS?: number | null;
  /** Per image of the reference: its time and whether the jumper was seen (`sauteur` of vols.json not null). */
  seen?: { t: number; seen: boolean }[];
}

/** A reference to judge jumps by, or undefined when it cannot be trusted: no flight found, jumper seen under half the time. */
export function trustedReference(
  vols: { vols?: Flight[]; sauteur_vu?: number | null; sauteur?: (number | null)[] },
  maxS?: number | null,
  times?: number[],
  minSeen = 0.5,
): ReferenceVideo | undefined {
  if (!vols.vols?.length || (vols.sauteur_vu ?? 0) < minSeen) return undefined;
  const seen =
    times && vols.sauteur && times.length === vols.sauteur.length
      ? times.map((t, i) => ({ t, seen: vols.sauteur![i] != null }))
      : undefined;
  // Where the reference stops: its last image, or max_s if it was cut before (a flight cut by the end is not found).
  const ends = [maxS, times?.at(-1)].filter((t): t is number => typeof t === 'number');
  return { flights: vols.vols, untilS: ends.length ? Math.min(...ends) : null, ...(seen ? { seen } : {}) };
}

/** True when the reference saw the jumper on every one of its images within `halfS` of `t` (and has some there). */
function seenAround(ref: ReferenceVideo, t: number, halfS: number): boolean {
  if (!ref.seen) return true;
  const near = ref.seen.filter((s) => Math.abs(s.t - t) <= halfS);
  return near.length > 0 && near.every((s) => s.seen);
}

export interface NotationPlan {
  /** New clips to upload. */
  add: NewClip[];
  /** Jumps online to remove (no rating, not found again, outside every reference flight). */
  remove: OnlineJump[];
  /** Jumps online kept, with why. */
  keep: (OnlineJump & { why: 'rated' | 'found-again' | 'in-reference-flight' | 'no-reference' })[];
  /** New clips not added because a rated jump online is the same jump. */
  skippedForRated: NewClip[];
  /** New clips not added because the same jump was removed from the page earlier. */
  skippedForRemoved: NewClip[];
}

/** Pairs each jump online with at most one new clip of the same video, the nearest apexes first, within `toleranceS`. */
export function matchJumps(online: OnlineJump[], fresh: NewClip[], toleranceS: number): Map<number, number> {
  const pairs: { i: number; j: number; d: number }[] = [];
  online.forEach((o, i) =>
    fresh.forEach((n, j) => {
      const d = Math.abs(o.apexS - n.apexS);
      if (o.videoId === n.videoId && d <= toleranceS) pairs.push({ i, j, d });
    }),
  );
  pairs.sort((a, b) => a.d - b.d);
  const byOnline = new Map<number, number>();
  const usedFresh = new Set<number>();
  for (const p of pairs) {
    if (byOnline.has(p.i) || usedFresh.has(p.j)) continue;
    byOnline.set(p.i, p.j);
    usedFresh.add(p.j);
  }
  return byOnline;
}

export function planNotation(
  online: OnlineJump[],
  fresh: NewClip[],
  reference: Map<string, ReferenceVideo>,
  {
    toleranceS = 0.35,
    flightMarginS = 0.15,
    alias = (videoId: string) => videoId,
  }: { toleranceS?: number; flightMarginS?: number; alias?: (videoId: string) => string } = {},
): NotationPlan {
  const live = online.filter((o) => !o.retire);
  const removed = online.filter((o) => o.retire).map((o) => ({ ...o, videoId: alias(o.videoId) }));
  const onlineId = new Map(online.map((o) => [alias(o.videoId), o.videoId]));
  const aliased = fresh.map((n) => ({ ...n, videoId: alias(n.videoId) }));
  const match = matchJumps(
    live.map((o) => ({ ...o, videoId: alias(o.videoId) })),
    aliased,
    toleranceS,
  );
  const matchedFresh = new Set(match.values());
  const plan: NotationPlan = { add: [], remove: [], keep: [], skippedForRated: [], skippedForRemoved: [] };
  live.forEach((o, i) => {
    const j = match.get(i);
    if (o.notes > 0) {
      plan.keep.push({ ...o, why: 'rated' });
      if (j !== undefined) plan.skippedForRated.push(fresh[j]);
    } else if (j !== undefined) {
      plan.keep.push({ ...o, why: 'found-again' });
    } else {
      const ref = reference.get(alias(o.videoId));
      if (!ref || (ref.untilS != null && o.apexS > ref.untilS - 1) || !seenAround(ref, o.apexS, 0.5))
        plan.keep.push({ ...o, why: 'no-reference' });
      else if (ref.flights.some((f) => o.apexS >= f.debut_s - flightMarginS && o.apexS <= f.fin_s + flightMarginS))
        plan.keep.push({ ...o, why: 'in-reference-flight' });
      else plan.remove.push(o);
    }
  });
  fresh.forEach((n, j) => {
    if (matchedFresh.has(j)) return;
    const a = aliased[j];
    if (removed.some((r) => r.videoId === a.videoId && Math.abs(r.apexS - a.apexS) <= toleranceS))
      plan.skippedForRemoved.push(n);
    else plan.add.push({ ...n, videoId: onlineId.get(a.videoId) ?? n.videoId });
  });
  return plan;
}

/** Jumps and videos on the page, before and after the plan. */
export function planCounts(all: OnlineJump[], plan: NotationPlan) {
  const online = all.filter((o) => !o.retire);
  const videos = (list: { videoId: string }[]) => new Set(list.map((c) => c.videoId)).size;
  const after = [...plan.keep, ...plan.add];
  return {
    before: { jumps: online.length, videos: videos(online), rated: online.filter((o) => o.notes > 0).length },
    after: { jumps: after.length, videos: videos(after) },
    added: plan.add.length,
    removed: plan.remove.length,
  };
}

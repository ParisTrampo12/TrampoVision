import { trunkAngle, wrapDegrees } from '../../motion/upright';
import type { Box } from './geometry';
import { LM } from '../landmarks';
import type { Keypoint } from '../types';

/**
 * Reading a person upright (issue #23, a lead from the author of Sports2D): a pose model trained on people standing gets a body upside down
 * or lying wrong. When the person leans by more than `TURN_FROM` degrees, the crop is read a second time turned so that they stand upright
 * (`turnedCropAround`), the points are taken back to the picture, and the reading the model is surer of is kept. How far they lean comes
 * from a hint (the caller's own idea, from the frames before: `UprightTracker`), else from the first, upright reading of the crop.
 */

/** Below this lean (degrees) the model reads the body well enough as it is: RTMPose is trained on crops turned by up to about that much. */
export const TURN_FROM = 45;

/** The joints whose scores tell how sure the model is of a body (the face and hands are not counted: they are often unseen in a jump). */
const CORE = [LM.L_SHOULDER, LM.R_SHOULDER, LM.L_HIP, LM.R_HIP, LM.L_KNEE, LM.R_KNEE, LM.L_ANKLE, LM.R_ANKLE];

/** How sure the model is of a body: the mean score of its core joints. */
export const coreScore = (landmarks: readonly Keypoint[]): number =>
  CORE.reduce((sum, k) => sum + (landmarks[k]?.visibility ?? 0), 0) / CORE.length;

/**
 * The angle to read the crop again at, or null when the person stands upright enough: the hint when it says they lean, else the lean of the
 * upright reading (`landmarks` 0 to 1 of a `width` × `height` picture).
 */
export function turnToTry(
  landmarks: Keypoint[],
  hint: number | null | undefined,
  width: number,
  height: number,
): number | null {
  if (hint != null && Math.abs(hint) >= TURN_FROM) return hint;
  const lean = trunkAngle(landmarks, width, height);
  return lean !== null && Math.abs(lean) >= TURN_FROM ? lean : null;
}

/** Whether the hips of a reading (0 to 1 of a `width` × `height` picture) are in `box` (pixels): a turned crop is larger, it can take in a neighbour. */
export function hipsInside(landmarks: Keypoint[], box: Box, width: number, height: number): boolean {
  const left = landmarks[LM.L_HIP];
  const right = landmarks[LM.R_HIP];
  if (!left || !right) return false;
  const x = ((left.x + right.x) / 2) * width;
  const y = ((left.y + right.y) / 2) * height;
  return x >= box.x1 && x <= box.x2 && y >= box.y1 && y <= box.y2;
}

/**
 * Of the upright reading and the turned one, the one to keep. With a hint (where the turn was heading, from the frames before), a reading
 * whose trunk points the other way (more than 90° off the hint, where the other is not) is a body read with the head at the feet: the other is
 * kept, however sure the model is of it. Otherwise, the one the model is surer of (the upright one when they tie).
 */
export function surer(
  upright: Keypoint[],
  turned: Keypoint[],
  hint: number | null | undefined,
  width: number,
  height: number,
): Keypoint[] {
  if (hint != null) {
    const off = (pose: Keypoint[]) => {
      const lean = trunkAngle(pose, width, height);
      return lean === null ? null : Math.abs(wrapDegrees(lean - hint)) > 90;
    };
    const uprightOff = off(upright);
    const turnedOff = off(turned);
    if (uprightOff && turnedOff === false) return turned;
    if (turnedOff && uprightOff === false) return upright;
  }
  return coreScore(turned) > coreScore(upright) ? turned : upright;
}

/** Boxes and the crop that feeds a top-down pose model. Pure functions: no canvas, no model. */

/** A box in image pixels. */
export interface Box {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  score: number;
}

/** The part of the image a pose model sees: a rectangle of the model's aspect ratio around a person. */
export interface Crop {
  cx: number;
  cy: number;
  w: number;
  h: number;
}

/** What top-down models (RTMPose, ViTPose) are trained with: the person's box, 25 % larger, widened to the input's shape. */
export const CROP_PADDING = 1.25;

export function cropAround(box: Box, aspect: number, padding = CROP_PADDING): Crop {
  const bw = (box.x2 - box.x1) * padding;
  const bh = (box.y2 - box.y1) * padding;
  const wide = bw > bh * aspect;
  return {
    cx: (box.x1 + box.x2) / 2,
    cy: (box.y1 + box.y2) / 2,
    w: wide ? bw : bh * aspect,
    h: wide ? bw / aspect : bh,
  };
}

/** A point of the model's input (pixels of the crop as fed to the model) back to the image. */
export function cropToImage(
  crop: Crop,
  inputW: number,
  inputH: number,
  x: number,
  y: number,
): { x: number; y: number } {
  return {
    x: crop.cx - crop.w / 2 + (x / inputW) * crop.w,
    y: crop.cy - crop.h / 2 + (y / inputH) * crop.h,
  };
}

/**
 * A crop turned so that a person who leans by `angle` degrees (clockwise in the picture, as `trunkAngle` reads it: 180 is upside down)
 * stands upright in it: the picture is turned the other way about the crop's center. The crop is the box of the person, turned the same
 * way, so that a body lying across a wide box gets a tall crop once upright.
 */
export interface TurnedCrop extends Crop {
  angle: number;
}

const toRadians = (deg: number): number => (deg * Math.PI) / 180;

/** `(x, y)` turned by `deg` degrees clockwise in the picture (y points down), about the origin. */
function turn(x: number, y: number, deg: number): { x: number; y: number } {
  const c = Math.cos(toRadians(deg));
  const s = Math.sin(toRadians(deg));
  return { x: x * c - y * s, y: x * s + y * c };
}

/** The crop of `box` once the picture is turned by `-angle` about its center: the box's corners turned, the box around them, padded and widened as usual. */
export function turnedCropAround(box: Box, angle: number, aspect: number, padding = CROP_PADDING): TurnedCrop {
  const hw = (box.x2 - box.x1) / 2;
  const hh = (box.y2 - box.y1) / 2;
  let w = 0;
  let h = 0;
  for (const [x, y] of [
    [hw, hh],
    [hw, -hh],
  ]) {
    const p = turn(x, y, -angle);
    w = Math.max(w, Math.abs(p.x));
    h = Math.max(h, Math.abs(p.y));
  }
  const cx = (box.x1 + box.x2) / 2;
  const cy = (box.y1 + box.y2) / 2;
  const crop = cropAround({ x1: cx - w, y1: cy - h, x2: cx + w, y2: cy + h, score: box.score }, aspect, padding);
  return { ...crop, angle };
}

/** A point of the model's input (pixels of the turned crop as fed to the model) back to the image. */
export function turnedCropToImage(
  crop: TurnedCrop,
  inputW: number,
  inputH: number,
  x: number,
  y: number,
): { x: number; y: number } {
  const p = turn((x / inputW - 0.5) * crop.w, (y / inputH - 0.5) * crop.h, crop.angle);
  return { x: crop.cx + p.x, y: crop.cy + p.y };
}

/** The pixel size of what a model reads: a video's frames (`videoWidth`), or a canvas's own size. */
export function sourceSize(source: { videoWidth?: number; videoHeight?: number; width?: number; height?: number }): {
  width: number;
  height: number;
} {
  return { width: source.videoWidth ?? source.width ?? 0, height: source.videoHeight ?? source.height ?? 0 };
}

export function iou(a: Box, b: Box): number {
  const w = Math.min(a.x2, b.x2) - Math.max(a.x1, b.x1);
  const h = Math.min(a.y2, b.y2) - Math.max(a.y1, b.y1);
  if (w <= 0 || h <= 0) return 0;
  const inter = w * h;
  const union = (a.x2 - a.x1) * (a.y2 - a.y1) + (b.x2 - b.x1) * (b.y2 - b.y1) - inter;
  return inter / union;
}

/** Highest scores first; a box that overlaps a better one by more than `maxIou` is dropped. */
export function nms(boxes: Box[], maxIou: number): Box[] {
  const kept: Box[] = [];
  for (const box of [...boxes].sort((a, b) => b.score - a.score)) {
    if (kept.every((k) => iou(k, box) <= maxIou)) kept.push(box);
  }
  return kept;
}

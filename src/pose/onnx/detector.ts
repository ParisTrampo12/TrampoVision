import type * as Ort from 'onnxruntime-web';
import type { PoseSource } from '../types';
import { sourceSize, type Box } from './geometry';
import { createSession } from './runtime';
import { decodeEnd2end, decodeYolox } from './yolox';

/**
 * The person detectors, both YOLOX-s with a fixed 640 × 640 input, fed the same way: they find the people a top-down pose model then
 * looks at. `coco`: the official one (Megvii, COCO, the raw head). `humanart`: OpenMMLab's, trained on Human-Art (people in photos,
 * paintings, sport...), NMS inside; it found the athlete in the air, upside down or blurred, far more often on the local test videos
 * (tools/reference). Both Apache-2.0.
 */
export type DetectorKind = 'coco' | 'humanart';
export const DETECTOR_FILES: Record<DetectorKind, string> = { coco: 'yolox_s.onnx', humanart: 'yolox_s_humanart.onnx' };
const SIZE = 640;
/** The grey the model was trained with around the picture. */
const PAD = 114;

export interface PersonDetector {
  /** People in the frame, best first, in source pixels. */
  detect(source: PoseSource, maxBoxes: number): Promise<Box[]>;
  dispose(): void;
  provider: 'webgpu' | 'wasm';
  fallbackReason?: string;
}

export async function createPersonDetector(
  ort: typeof Ort,
  preferGpu: boolean,
  kind: DetectorKind = 'coco',
): Promise<PersonDetector> {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = SIZE;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('No 2D canvas');

  const input = new Float32Array(3 * SIZE * SIZE);
  const tensor = () => new ort.Tensor('float32', input, [1, 3, SIZE, SIZE]);
  // The end2end export ends in NMS, which WebGPU does not run: every frame would go back and forth between the GPU and the CPU,
  // and Chrome's page crashed on it. It runs on WebAssembly.
  const opened = await createSession(ort, DETECTOR_FILES[kind], preferGpu && kind !== 'humanart', (s) => {
    input.fill(PAD);
    return s.run({ [s.inputNames[0]]: tensor() });
  });
  const { session } = opened;

  return {
    provider: opened.provider,
    fallbackReason: opened.fallbackReason,
    async detect(source, maxBoxes) {
      const { width: w, height: h } = sourceSize(source);
      // The picture goes in the top left corner at the largest size that fits, the rest stays grey.
      const ratio = Math.min(SIZE / h, SIZE / w);
      const dw = Math.floor(w * ratio);
      const dh = Math.floor(h * ratio);
      ctx.fillStyle = `rgb(${PAD},${PAD},${PAD})`;
      ctx.fillRect(0, 0, SIZE, SIZE);
      ctx.drawImage(source, 0, 0, dw, dh);
      const rgba = ctx.getImageData(0, 0, SIZE, SIZE).data;
      const plane = SIZE * SIZE;
      // Blue, green, red planes, 0..255 and not normalized: how YOLOX is trained.
      for (let i = 0; i < plane; i++) {
        input[i] = rgba[4 * i + 2];
        input[plane + i] = rgba[4 * i + 1];
        input[2 * plane + i] = rgba[4 * i];
      }
      const out = await session.run({ [session.inputNames[0]]: tensor() });
      // The end2end export has two outputs (dets, labels): the boxes are in `dets`.
      const name = session.outputNames.includes('dets') ? 'dets' : session.outputNames[0];
      const head = (await out[name].getData()) as Float32Array;
      return kind === 'humanart' ? decodeEnd2end(head, ratio, maxBoxes) : decodeYolox(head, SIZE, ratio, maxBoxes);
    },
    dispose() {
      void session.release();
    },
  };
}

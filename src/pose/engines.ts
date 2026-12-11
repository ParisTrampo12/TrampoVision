import { createMediaPipeEstimator } from './MediaPipePoseEstimator';
import type { PoseEngineId, PoseEstimatorFactory } from './types';

/**
 * The pose engines the app can run. MediaPipe is the one it was built and tested with; the others are experiments to see whether
 * they follow an athlete better where MediaPipe loses one (upside down, tucked, in a blur). They are loaded on demand.
 */
export const POSE_ENGINES: readonly PoseEngineId[] = [
  'mediapipe',
  'rtmpose',
  'rtmpose-humanart',
  'rtmpose-x',
  'vitpose',
  'vitpose-repogen',
  'vitpose-repogen-humanart',
];

export function estimatorFactory(engine: PoseEngineId = 'mediapipe'): PoseEstimatorFactory {
  if (engine === 'mediapipe') return createMediaPipeEstimator;
  return async (options) => {
    const { createOnnxEstimator } = await import('./onnx/OnnxPoseEstimator');
    return createOnnxEstimator(engine)(options);
  };
}

/**
 * Engines whose jumper is chosen over the whole clip from everyone the detector found (analysis/jumperTracks.ts), instead of frame
 * by frame by the tracker and the motion detector: what was measured best on the local test videos (tools/reference).
 */
export const picksByTracks = (engine: PoseEngineId | undefined): boolean =>
  engine === 'rtmpose-humanart' || engine === 'vitpose-repogen-humanart';

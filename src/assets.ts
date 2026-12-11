/**
 * The big files (pose models, wasm runtimes, sample videos) would be copied into every deployment, and a host
 * charges for each copy. The build can leave them out: with VITE_ASSET_BASE_URL set they are read from that public
 * folder at runtime (see scripts/assets-upload.mjs for the layout). Without it, they are served from this origin
 * (public/ after `npm run fetch-assets`), so `npm run dev` needs no setup.
 */
const raw = (import.meta.env.VITE_ASSET_BASE_URL as string | undefined)?.trim();

/** The external asset folder, with a trailing slash, or null when everything is served from this origin. */
export const assetBase: string | null = raw ? `${raw.replace(/\/+$/, '')}/` : null;

/**
 * Models read from an address of their own instead of the asset folder. VITE_HUMANART_DETECTOR_URL: the full URL of
 * yolox_s_humanart.onnx (the detector of the rtmpose-humanart engine), for a build whose asset host does not have it. The
 * file must be served with CORS headers; its origin is let through by the CSP and the local-only guard.
 */
const humanart = (import.meta.env.VITE_HUMANART_DETECTOR_URL as string | undefined)?.trim();
const MODEL_URLS: Readonly<Record<string, string>> = humanart ? { 'yolox_s_humanart.onnx': humanart } : {};

/** The own address of a model file, or null when it comes from the asset folder (or this origin) like the others. */
export const modelOverride = (file: string): string | null => MODEL_URLS[file] ?? null;

/** Versions of the packages whose wasm is hosted: a new version gets a new folder, never a stale file. */
export const MEDIAPIPE_VERSION = __MEDIAPIPE_VERSION__;
export const ORT_VERSION = __ORT_VERSION__;
export const FFMPEG_CORE_VERSION = __FFMPEG_CORE_VERSION__;

/**
 * The ffmpeg arguments that cut one clip for the PT12 jump rating page (`make notation-clips`): H.264, at most 720 px high, no
 * sound, and none of the metadata of the source. ffmpeg copies it by default, and a phone's video carries the GPS position of
 * where it was filmed, the date and the device (#77).
 */
export function notationClipArgs(video: string, startS: number, endS: number, out: string): string[] {
  return [
    '-y',
    '-v',
    'error',
    '-ss',
    startS.toFixed(3),
    '-i',
    video,
    '-t',
    (endS - startS).toFixed(3),
    '-map_metadata',
    '-1',
    '-map_chapters',
    '-1',
    '-an',
    '-vf',
    "scale=-2:'min(720,ih)'",
    '-c:v',
    'libx264',
    '-preset',
    'slow',
    '-crf',
    '26',
    '-pix_fmt',
    'yuv420p',
    '-movflags',
    '+faststart',
    out,
  ];
}

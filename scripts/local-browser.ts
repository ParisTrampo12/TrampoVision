/**
 * What the evaluation scripts that drive the real app need on every system (macOS, Linux, Windows): a Chromium to run it in,
 * and the command that starts the dev server. `npx` cannot be spawned on Windows (it is `npx.cmd`), so vite is started with the
 * running node itself.
 */
import { existsSync } from 'node:fs';
import { join } from 'node:path';

/** The usual places of Chrome and Edge on this system, in the order they are tried. */
export function browserCandidates(
  platform: NodeJS.Platform = process.platform,
  env: NodeJS.ProcessEnv = process.env,
): string[] {
  if (platform === 'win32') {
    const programFiles = env.PROGRAMFILES ?? 'C:\\Program Files';
    const programFilesX86 = env['PROGRAMFILES(X86)'] ?? 'C:\\Program Files (x86)';
    return [
      join(programFiles, 'Google\\Chrome\\Application\\chrome.exe'),
      join(programFilesX86, 'Google\\Chrome\\Application\\chrome.exe'),
      ...(env.LOCALAPPDATA ? [join(env.LOCALAPPDATA, 'Google\\Chrome\\Application\\chrome.exe')] : []),
      join(programFilesX86, 'Microsoft\\Edge\\Application\\msedge.exe'),
      join(programFiles, 'Microsoft\\Edge\\Application\\msedge.exe'),
    ];
  }
  if (platform === 'darwin') return ['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'];
  return ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser'];
}

/** The browser: CHROME_PATH, else the first usual place that exists; stops the script when there is none. */
export function chromePath(tag: string): string {
  if (process.env.CHROME_PATH) return process.env.CHROME_PATH;
  const found = browserCandidates().find((p) => existsSync(p));
  if (!found) {
    console.error(`[${tag}] no Chrome or Edge found: set CHROME_PATH`);
    process.exit(1);
  }
  return found;
}

/** The command and arguments that start the dev server of the repository at `root` on `port`. */
export function viteCommand(root: string, port: number): [string, string[]] {
  return [
    process.execPath,
    [join(root, 'node_modules', 'vite', 'bin', 'vite.js'), '--port', String(port), '--strictPort'],
  ];
}

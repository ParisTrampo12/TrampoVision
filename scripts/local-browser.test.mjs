import { describe, expect, it } from 'vitest';
import { browserCandidates, viteCommand } from './local-browser.ts';

describe('local-browser', () => {
  it('looks for Chrome then Edge on Windows, under the Program Files of the machine', () => {
    const found = browserCandidates('win32', { PROGRAMFILES: 'D:\\Apps', 'PROGRAMFILES(X86)': 'D:\\Apps86' });
    expect(found[0]).toMatch(/^D:[\\/]Apps[\\/]Google[\\/]Chrome[\\/]Application[\\/]chrome\.exe$/);
    expect(found.some((p) => /msedge\.exe$/.test(p))).toBe(true);
    // No LOCALAPPDATA: no path made from an empty folder.
    expect(found.every((p) => /^D:/.test(p))).toBe(true);
  });

  it('keeps the usual places on macOS and Linux', () => {
    expect(browserCandidates('darwin', {})).toEqual(['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']);
    expect(browserCandidates('linux', {})[0]).toBe('/usr/bin/google-chrome');
  });

  it('starts vite with node itself, not npx (which Windows cannot spawn)', () => {
    const [command, args] = viteCommand('/repo', 5191);
    expect(command).toBe(process.execPath);
    expect(args[0].replace(/\\/g, '/')).toBe('/repo/node_modules/vite/bin/vite.js');
    expect(args.slice(1)).toEqual(['--port', '5191', '--strictPort']);
  });
});

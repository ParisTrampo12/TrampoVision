/**
 * Which build a page is: the addresses of its module scripts. Vite puts a fingerprint in their names, and the build date is part of the
 * code, so two publications never share them. Null when the page is not the app (an error page, the waiting page of a firewall).
 */
export function versionOfHtml(html: string): string | null {
  if (!/<div id="root">/.test(html)) return null;
  const sources: string[] = [];
  for (const [tag] of html.matchAll(/<script\b[^>]*>/g)) {
    const src = /\btype="module"/.test(tag) ? /\ssrc="([^"]+)"/.exec(tag)?.[1] : undefined;
    if (src) sources.push(src);
  }
  return sources.length > 0 ? sources.join(' ') : null;
}

/** The build of the page that is running, in the same terms as `versionOfHtml`. */
export function versionOfPage(doc: Pick<Document, 'querySelectorAll'>): string | null {
  const sources = [...doc.querySelectorAll('script[type="module"][src]')].map((s) => s.getAttribute('src') ?? '');
  return sources.length > 0 ? sources.join(' ') : null;
}

const TIMEOUT_MS = 10_000;

/** The build that is online now, asked past every cache. Throws when the server does not answer with the app. */
export async function fetchOnlineVersion(path: string): Promise<string> {
  const response = await fetch(path, { cache: 'no-store', signal: AbortSignal.timeout(TIMEOUT_MS) });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const version = versionOfHtml(await response.text());
  if (version === null) throw new Error('Not the app');
  return version;
}

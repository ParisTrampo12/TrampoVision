/** The events of the page that lead to a refresh, and what the person is doing that forbids one. */

/** How far the page is pulled, px. */
const PULL = 80;
/** Below this a finger has not chosen a direction yet, px. */
const SLOP = 8;
/** Where a pull means something else: a field, a window, the video and the timeline. */
const NOT_FROM = 'dialog, input, textarea, select, .stage, .timeline, [role="slider"], [role="menu"]';
const TYPING = 'textarea, select, input:not([type="file"], [type="checkbox"], [type="radio"], [type="button"])';

export interface Wired {
  /** A finger is down, a file is being chosen (or filmed), a field has the focus or a window is open. */
  engaged: () => boolean;
  dispose: () => void;
}

/** True when `target` or something around it is scrolled down: the pull scrolls that back up. */
function insideScrolled(target: Element): boolean {
  for (let el: Element | null = target; el; el = el.parentElement) if (el.scrollTop > 0) return true;
  return false;
}

export function wire(win: Window, on: { back: () => void; pull: () => void }): Wired {
  const doc = win.document;
  const stop = new AbortController();
  const passive = { passive: true, signal: stop.signal } as const;
  const first = { ...passive, capture: true } as const;
  let fingers = 0;
  let choosing = false;

  for (const name of ['touchstart', 'touchend', 'touchcancel'] as const) {
    doc.addEventListener(name, (e) => void (fingers = e.touches.length), first);
  }

  // The camera and the photo library cover the app: coming back from them is a return too, and the page gets the video only after it.
  const isFileInput = (e: Event) => (e.target as Element | null)?.matches?.('input[type="file"]') ?? false;
  doc.addEventListener('pointerdown', () => void (choosing = false), first); // a picker closed without a word
  doc.addEventListener('click', (e) => void (choosing ||= isFileInput(e)), first);
  // Not in the capture phase: the app has taken the file by the time it bubbles up here.
  for (const name of ['change', 'cancel']) {
    doc.addEventListener(name, (e) => isFileInput(e) && (choosing = false), passive);
  }

  const back = () => {
    if (doc.hidden) return;
    fingers = 0; // a finger lifted outside the app was not reported
    on.back();
  };
  doc.addEventListener('visibilitychange', back, passive);
  win.addEventListener('pageshow', (e) => e.persisted && back(), passive);

  // Only the app of an iPhone's or iPad's home screen: a browser has a gesture of its own. Passive, so scrolling stays the phone's.
  if ((win.navigator as Navigator & { standalone?: boolean }).standalone === true) {
    let pull: { x: number; y: number; distance: number; down: boolean } | null = null;
    const zoomed = () => (win.visualViewport?.scale ?? 1) > 1.01;
    doc.addEventListener(
      'touchstart',
      (e) => {
        pull = null;
        const target = e.target as Element | null;
        if (e.touches.length !== 1 || win.scrollY > 0 || zoomed() || !target) return;
        if (target.closest(NOT_FROM) || doc.querySelector('dialog[open]') || insideScrolled(target)) return;
        pull = { x: e.touches[0].clientX, y: e.touches[0].clientY, distance: 0, down: false };
      },
      passive,
    );
    doc.addEventListener(
      'touchmove',
      (e) => {
        if (!pull) return;
        if (e.touches.length !== 1 || win.scrollY > 0) {
          pull = null;
          return;
        }
        const sideways = Math.abs(e.touches[0].clientX - pull.x);
        pull.distance = e.touches[0].clientY - pull.y;
        if (pull.down || Math.hypot(sideways, pull.distance) <= SLOP) return;
        if (pull.distance > sideways) pull.down = true;
        else pull = null;
      },
      passive,
    );
    doc.addEventListener(
      'touchend',
      () => {
        const far = pull !== null && pull.down && pull.distance >= PULL;
        pull = null;
        if (far) on.pull();
      },
      passive,
    );
    doc.addEventListener('touchcancel', () => void (pull = null), passive);
  }

  return {
    engaged: () =>
      fingers > 0 ||
      choosing ||
      (doc.activeElement?.matches(TYPING) ?? false) ||
      doc.querySelector('dialog[open]') !== null,
    dispose: () => stop.abort(),
  };
}

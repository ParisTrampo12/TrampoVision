import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { holding, isHeld } from './holding';
import { Refresher, type Hold, type Host, type RefreshNote } from './refresher';
import { saveResume, takeResume } from './resume';
import { fetchOnlineVersion, versionOfHtml, versionOfPage } from './version';
import { wire } from './wire';

const page = (script: string) =>
  `<!doctype html><head><script type="module" crossorigin src="${script}"></script></head><body><div id="root"></div></body>`;

function memoryStore() {
  const map = new Map<string, string>();
  return {
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => void map.set(k, v),
    removeItem: (k: string) => void map.delete(k),
  };
}

describe('the version of a page', () => {
  it('is the address of its module scripts, the same read from the server or from the page', () => {
    expect(versionOfHtml(page('/app/assets/main-a.js'))).toBe('/app/assets/main-a.js');
    const script = { getAttribute: () => '/app/assets/main-a.js' };
    const doc = { querySelectorAll: () => [script] } as unknown as Document;
    expect(versionOfPage(doc)).toBe('/app/assets/main-a.js');
  });

  it('is unknown for a page that is not the app', () => {
    expect(
      versionOfHtml('<title>One moment, please...</title><script type="module" src="/wait.js"></script>'),
    ).toBeNull();
    expect(versionOfHtml('<div id="root"></div><script src="/plain.js"></script>')).toBeNull();
  });

  it('is asked past the cache, and refuses an error page', async () => {
    const answer = vi.fn(async () => new Response(page('/b.js')));
    vi.stubGlobal('fetch', answer);
    await expect(fetchOnlineVersion('/app/')).resolves.toBe('/b.js');
    expect(answer).toHaveBeenCalledWith('/app/', expect.objectContaining({ cache: 'no-store' }));
    vi.stubGlobal('fetch', async () => new Response(page('/b.js'), { status: 503 }));
    await expect(fetchOnlineVersion('/app/')).rejects.toThrow('503');
    vi.stubGlobal('fetch', async () => new Response('maintenance'));
    await expect(fetchOnlineVersion('/app/')).rejects.toThrow();
    vi.unstubAllGlobals();
  });
});

describe('Refresher', () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  function setup(over: Partial<Host> = {}) {
    const notes: RefreshNote[] = [];
    const state = { hold: null as Hold | null, hidden: false };
    const host = {
      hidden: () => state.hidden,
      hold: () => state.hold,
      reread: vi.fn(async () => {}),
      version: 'a',
      online: vi.fn(async () => 'a'),
      store: memoryStore(),
      reload: vi.fn(),
      note: (n: RefreshNote) => void notes.push(n),
      ...over,
    };
    return { refresher: new Refresher(host), host, state, notes };
  }
  const pull = async (r: Refresher) => {
    const done = r.onPull();
    await vi.advanceTimersByTimeAsync(500);
    await done;
  };

  it('reads the lists again on return, without a word and without a reload', async () => {
    const { refresher, host, notes } = setup();
    await refresher.onReturn();
    expect(host.reread).toHaveBeenCalledOnce();
    expect(host.reload).not.toHaveBeenCalled();
    expect(notes).toEqual([]);
  });

  it('loads a new version on return, once', async () => {
    const { refresher, host } = setup({ online: vi.fn(async () => 'b') });
    await refresher.onReturn();
    await refresher.onReturn();
    await pull(refresher);
    expect(host.reload).toHaveBeenCalledOnce();
    host.online = vi.fn(async () => 'c');
    await refresher.onReturn();
    expect(host.reload).toHaveBeenCalledTimes(2);
  });

  it.each(['clip', 'busy'] as const)('leaves everything alone on return while something is open (%s)', async (hold) => {
    const { refresher, host, state } = setup({ online: vi.fn(async () => 'b') });
    state.hold = hold;
    await refresher.onReturn();
    expect(host.online).not.toHaveBeenCalled();
    expect(host.reread).not.toHaveBeenCalled();
    expect(host.reload).not.toHaveBeenCalled();
  });

  it('asks again once the server has answered: an analysis may have started meanwhile', async () => {
    const { refresher, host, state } = setup();
    host.online = vi.fn(async () => {
      state.hold = 'clip';
      return 'b';
    });
    await refresher.onReturn();
    expect(host.reload).not.toHaveBeenCalled();
    // Once the clip is closed, the version is still there to load.
    host.online = vi.fn(async () => 'b');
    state.hold = null;
    await refresher.onReturn();
    expect(host.reload).toHaveBeenCalledOnce();
  });

  it('does nothing while the app is hidden', async () => {
    const { refresher, host, state } = setup();
    state.hidden = true;
    await refresher.onReturn();
    expect(host.online).not.toHaveBeenCalled();
  });

  it('never reloads without an answer, without a known version or without a memory of the last one', async () => {
    const offline = setup({ online: vi.fn(async () => Promise.reject(new Error('offline'))) });
    await offline.refresher.onReturn();
    expect(offline.host.reload).not.toHaveBeenCalled();
    for (const over of [{ version: null }, { store: null }]) {
      const { refresher, host } = setup({ online: vi.fn(async () => 'b'), ...over });
      await refresher.onReturn();
      expect(host.reload).not.toHaveBeenCalled();
    }
  });

  it('shows "updating" long enough on a pull, then nothing', async () => {
    const { refresher, host, notes } = setup();
    const done = refresher.onPull();
    await vi.advanceTimersByTimeAsync(499);
    expect(notes).toEqual(['updating']);
    await vi.advanceTimersByTimeAsync(1);
    await done;
    expect(notes).toEqual(['updating', null]);
    expect(host.reread).toHaveBeenCalledOnce();
  });

  it('loads a new version on a pull', async () => {
    const { refresher, host } = setup({ online: vi.fn(async () => 'b') });
    await pull(refresher);
    expect(host.reload).toHaveBeenCalledOnce();
  });

  it('says so when the reload did not bring the new version', async () => {
    const { refresher, host, notes } = setup({ online: vi.fn(async () => 'b') });
    await refresher.onReturn();
    await pull(refresher);
    expect(host.reload).toHaveBeenCalledOnce();
    expect(notes).toEqual(['updating', 'stale']);
  });

  it('says why a pull does nothing, then takes the words away', async () => {
    const { refresher, host, state, notes } = setup({ online: vi.fn(async () => 'b') });
    state.hold = 'clip';
    await refresher.onPull();
    expect(host.online).not.toHaveBeenCalled();
    expect(notes).toEqual(['held.clip']);
    await vi.advanceTimersByTimeAsync(4000);
    expect(notes).toEqual(['held.clip', null]);
  });

  it('keeps what started during the pull, and says so', async () => {
    const { refresher, host, state, notes } = setup();
    host.online = vi.fn(async () => {
      state.hold = 'busy';
      return 'b';
    });
    await pull(refresher);
    expect(host.reload).not.toHaveBeenCalled();
    expect(notes).toEqual(['updating', 'held.busy']);
  });

  it('does not wait for ever for a list that never comes', async () => {
    const { refresher, notes } = setup({ reread: vi.fn(() => new Promise<void>(() => {})) });
    const done = refresher.onPull();
    await vi.advanceTimersByTimeAsync(10_000);
    await done;
    expect(notes).toEqual(['updating', null]);
  });

  it('says the server did not answer', async () => {
    const { refresher, host, notes } = setup({ online: vi.fn(async () => Promise.reject(new Error('offline'))) });
    await pull(refresher);
    expect(notes).toEqual(['updating', 'offline']);
    expect(host.reload).not.toHaveBeenCalled();
  });
});

describe('what a reload keeps', () => {
  const defaults = { height: 1.75, overlay: { com: true, hud: true }, window: [0, 1], model: 'full' };

  it('gives the place and the settings back once', () => {
    const store = memoryStore();
    saveResume(store, 320, { height: 1.4, overlay: { com: false, hud: true }, window: [0.2, 0.8], model: 'lite' });
    expect(takeResume(store, defaults)).toEqual({
      scrollY: 320,
      settings: { height: 1.4, overlay: { com: false, hud: true }, window: [0.2, 0.8], model: 'lite' },
    });
    expect(takeResume(store, defaults)).toEqual({ scrollY: 0, settings: defaults });
  });

  it('ignores what another version kept differently', () => {
    const store = memoryStore();
    saveResume(store, 0, { height: '1.4', overlay: [true], window: 3, gone: 1 });
    expect(takeResume(store, defaults).settings).toEqual(defaults);
    store.setItem('trampovision.resume', '{broken');
    expect(takeResume(store, defaults).settings).toBe(defaults);
    expect(takeResume(null, defaults).settings).toBe(defaults);
  });
});

it('work under way is held until its end is on screen, even a bad one', async () => {
  vi.useFakeTimers();
  let end = () => {};
  const work = holding(new Promise<void>((resolve) => (end = resolve)));
  const failed = holding(Promise.reject(new Error('no'))).catch(() => 'caught');
  expect(isHeld()).toBe(true);
  await failed;
  await vi.advanceTimersByTimeAsync(1000);
  expect(isHeld()).toBe(true);
  end();
  await work;
  expect(isHeld()).toBe(true);
  await vi.advanceTimersByTimeAsync(1000);
  expect(isHeld()).toBe(false);
  vi.useRealTimers();
});

describe('the events of the page', () => {
  interface FakeElement {
    scrollTop: number;
    parentElement: FakeElement | null;
    matches: (selector: string) => boolean;
    closest: (selector: string) => FakeElement | null;
  }
  /** An element that answers to the selectors that contain one of `names`. */
  const element = (names: string[] = [], scrollTop = 0): FakeElement => {
    const matches = (selector: string) => names.some((n) => selector.split(', ').includes(n));
    const el: FakeElement = { scrollTop, parentElement: null, matches, closest: (s) => (matches(s) ? el : null) };
    return el;
  };
  const fileInput = element(['input[type="file"]', 'input']);

  function setup({ standalone = true, scale = 1 } = {}) {
    const doc = Object.assign(new EventTarget(), {
      hidden: false,
      activeElement: null as FakeElement | null,
      dialog: false,
      querySelector: (): object | null => (doc.dialog ? {} : null),
    });
    const win = Object.assign(new EventTarget(), {
      document: doc,
      navigator: { standalone },
      scrollY: 0,
      visualViewport: { scale },
    });
    const back = vi.fn();
    const pull = vi.fn();
    const wired = wire(win as unknown as Window, { back, pull });
    const send = (name: string, target: FakeElement = element(), points: [number, number][] = []) => {
      const event = Object.assign(new Event(name), {
        touches: points.map(([clientX, clientY]) => ({ clientX, clientY })),
      });
      Object.defineProperty(event, 'target', { value: target });
      doc.dispatchEvent(event);
    };
    const drag = (points: [number, number][], target?: FakeElement) => {
      send('touchstart', target, [points[0]]);
      for (const p of points.slice(1)) send('touchmove', target, [p]);
      send('touchend', target);
    };
    return { doc, win, back, pull, wired, send, drag };
  }
  const DOWN: [number, number][] = [
    [100, 100],
    [102, 120],
    [104, 190],
  ];

  it('a pull down from the top refreshes', () => {
    const { drag, pull } = setup();
    drag(DOWN);
    expect(pull).toHaveBeenCalledOnce();
  });

  it('a short pull, one taken back, a swipe or a scroll up do not', () => {
    const { drag, pull } = setup();
    drag([DOWN[0], [100, 150]]);
    drag([...DOWN, [100, 130]]);
    drag([DOWN[0], [130, 110], [140, 250]]);
    drag([DOWN[0], [100, 60], [100, 250]]);
    expect(pull).not.toHaveBeenCalled();
  });

  it('nor does one in a browser, on a zoomed page or lower down the page', () => {
    for (const options of [{ standalone: false }, { scale: 1.5 }]) {
      const { drag, pull } = setup(options);
      drag(DOWN);
      expect(pull).not.toHaveBeenCalled();
    }
    const { win, drag, pull } = setup();
    win.scrollY = 40;
    drag(DOWN);
    expect(pull).not.toHaveBeenCalled();
  });

  it('nor one from a field, the video, a list scrolled down or behind a window', () => {
    const { doc, drag, pull } = setup();
    for (const from of ['input', '.stage', '.timeline', 'dialog']) drag(DOWN, element([from]));
    const inList = element();
    inList.parentElement = element([], 30);
    drag(DOWN, inList);
    doc.dialog = true;
    drag(DOWN);
    expect(pull).not.toHaveBeenCalled();
  });

  it('nor one with two fingers', () => {
    const { send, pull } = setup();
    send('touchstart', undefined, [DOWN[0]]);
    send('touchmove', undefined, [DOWN[1]]);
    send('touchmove', undefined, [DOWN[2], [200, 200]]);
    send('touchend');
    expect(pull).not.toHaveBeenCalled();
  });

  it('coming back is a return, leaving is not', () => {
    const { doc, win, back } = setup({ standalone: false });
    doc.hidden = true;
    doc.dispatchEvent(new Event('visibilitychange'));
    expect(back).not.toHaveBeenCalled();
    doc.hidden = false;
    doc.dispatchEvent(new Event('visibilitychange'));
    win.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: false }));
    expect(back).toHaveBeenCalledTimes(1);
    win.dispatchEvent(Object.assign(new Event('pageshow'), { persisted: true }));
    expect(back).toHaveBeenCalledTimes(2);
  });

  it('a finger on the screen, a field or an open window hold the page', () => {
    const { doc, send, wired } = setup();
    expect(wired.engaged()).toBe(false);
    send('touchstart', undefined, [[1, 1]]);
    expect(wired.engaged()).toBe(true);
    send('touchend');
    expect(wired.engaged()).toBe(false);
    doc.activeElement = element(['textarea']);
    expect(wired.engaged()).toBe(true);
    doc.activeElement = element();
    doc.dialog = true;
    expect(wired.engaged()).toBe(true);
  });

  it('filming or choosing a video holds the page until the app has the file', () => {
    const { doc, send, wired } = setup();
    send('click', fileInput);
    // Back from the camera: the page is seen again before it gets the video.
    doc.dispatchEvent(new Event('visibilitychange'));
    expect(wired.engaged()).toBe(true);
    send('change', fileInput);
    expect(wired.engaged()).toBe(false);
    send('click', fileInput);
    send('cancel', fileInput);
    expect(wired.engaged()).toBe(false);
    // Closed without a word: the next touch tells.
    send('click', fileInput);
    send('pointerdown');
    expect(wired.engaged()).toBe(false);
  });

  it('listens to nothing once disposed', () => {
    const { drag, doc, back, pull, wired } = setup();
    wired.dispose();
    drag(DOWN);
    doc.dispatchEvent(new Event('visibilitychange'));
    expect(back).not.toHaveBeenCalled();
    expect(pull).not.toHaveBeenCalled();
  });
});

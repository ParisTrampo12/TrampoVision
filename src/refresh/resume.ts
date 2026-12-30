/**
 * What a reload for a new version hands to the page that follows: where the person was, and the settings that only live in memory (the
 * height of the athlete, the engine settings). It is read once, and kept by the session of the tab, so it never outlives the app.
 */
const KEY = 'trampovision.resume';

type Store = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);

/** `saved` over `defaults`, only where both hold the same kind of value: the page that saved it was another version of the app. */
function over<T>(defaults: T, saved: unknown): T {
  if (isObject(defaults)) {
    if (!isObject(saved)) return defaults;
    return Object.fromEntries(
      Object.entries(defaults).map(([key, value]) => [
        key,
        Object.hasOwn(saved, key) ? over(value, saved[key]) : value,
      ]),
    ) as T;
  }
  const alike = typeof saved === typeof defaults && Array.isArray(saved) === Array.isArray(defaults) && saved !== null;
  return alike ? (saved as T) : defaults;
}

export function saveResume(store: Store, scrollY: number, settings: object): void {
  store.setItem(KEY, JSON.stringify({ scrollY, settings }));
}

export function takeResume<T extends object>(store: Store | null, defaults: T): { scrollY: number; settings: T } {
  try {
    const raw = store?.getItem(KEY);
    store?.removeItem(KEY);
    const saved: unknown = raw ? JSON.parse(raw) : null;
    if (isObject(saved)) return over({ scrollY: 0, settings: defaults }, saved);
  } catch {
    /* storage unavailable or unreadable: a fresh start */
  }
  return { scrollY: 0, settings: defaults };
}

/** The storage of this tab, or null where the browser refuses it. */
export function sessionStore(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

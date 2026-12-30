import { useEffect, useRef, useState } from 'react';
import { isHeld } from './holding';
import { Refresher, type Hold, type RefreshNote } from './refresher';
import { saveResume, sessionStore } from './resume';
import { fetchOnlineVersion, versionOfPage } from './version';
import { wire } from './wire';

export interface RefreshOptions {
  /** What is on screen that a reload would lose. */
  hold: Hold | null;
  reread: () => Promise<void>;
  /** The settings that only live in memory, handed to the page that follows a reload. */
  settings: object;
}

/**
 * Refreshes the app without closing it (see `Refresher`). Returns what to tell the person. Work that does not show on screen yet is wrapped
 * in `holding`: nothing reloads until it is over.
 */
export function useRefresh(options: RefreshOptions): RefreshNote {
  const [note, setNote] = useState<RefreshNote>(null);
  const latest = useRef(options);
  latest.current = options;

  useEffect(() => {
    const store = sessionStore();
    const wired = wire(window, { back: () => void refresher.onReturn(), pull: () => void refresher.onPull() });
    const refresher = new Refresher({
      hidden: () => document.hidden,
      hold: () => latest.current.hold ?? (isHeld() || wired.engaged() ? 'busy' : null),
      reread: () => latest.current.reread(),
      version: versionOfPage(document),
      online: () => fetchOnlineVersion(location.pathname),
      store,
      reload: () => {
        try {
          if (store) saveResume(store, window.scrollY, latest.current.settings);
        } catch {
          /* storage full: the page starts at the top, with the usual settings */
        }
        location.reload();
      },
      note: setNote,
    });
    return () => {
      wired.dispose();
      refresher.dispose();
    };
  }, []);

  return note;
}

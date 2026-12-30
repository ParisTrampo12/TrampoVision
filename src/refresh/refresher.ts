/**
 * Refreshes the app put on a home screen, which has no reload button and stays open for days: on the way back to the app and when the
 * page is pulled down, the lists of the first screen are read again and a new version is loaded in place.
 *
 * A reload loses everything that is not stored, so it only happens on a quiet first screen: never over a clip, an analysis, a recording, a
 * file being chosen, something being typed or a finger on the screen (`Host.hold`, asked again once the server has answered).
 */

/** Why the page must stay as it is: a clip or an analysis is open, or something else is under way. */
export type Hold = 'clip' | 'busy';

/** What the person is told about a refresh they asked for. */
export type RefreshNote = 'updating' | 'held.clip' | 'held.busy' | 'offline' | 'stale' | null;

export interface Host {
  hidden: () => boolean;
  hold: () => Hold | null;
  /** Reads the lists of the first screen again. */
  reread: () => Promise<void>;
  /** The build of this page; null when it cannot be told, and then it never reloads. */
  version: string | null;
  /** The build online. Throws when the server does not answer. */
  online: () => Promise<string>;
  /** Where the version last reloaded for is remembered. Without it nothing reloads: it could go on for ever. */
  store: Pick<Storage, 'getItem' | 'setItem'> | null;
  /** Leaves what the next page needs, then reloads. */
  reload: () => void;
  note: (note: RefreshNote) => void;
}

const TRIED = 'trampovision.reloadedFor';
/** Long enough to be read, however fast the answer. */
const UPDATING_MS = 500;
const NOTE_MS = 4000;
/** A list that takes longer than this comes when it comes: it does not hold the refresh. */
const REREAD_MS = 10_000;

export class Refresher {
  private returning = false;
  private pulling = false;
  private timer: ReturnType<typeof setTimeout> | undefined;

  constructor(private readonly host: Host) {}

  /** Back in the app: says nothing, and does nothing unless everything is quiet. */
  async onReturn(): Promise<void> {
    const { host } = this;
    if (this.returning || this.pulling || host.hidden() || host.hold()) return;
    this.returning = true;
    try {
      const [online] = await Promise.all([host.online(), this.reread()]);
      if (!host.hidden() && !host.hold()) this.changeTo(online);
    } catch {
      /* no network: the app stays as it is */
    } finally {
      this.returning = false;
    }
  }

  /** The person pulled the page down: they are told what happens, or why nothing does. */
  async onPull(): Promise<void> {
    const { host } = this;
    if (this.pulling) return;
    const held = host.hold();
    if (held) return this.say(`held.${held}`);
    this.pulling = true;
    this.say('updating');
    const shown = new Promise((resolve) => setTimeout(resolve, UPDATING_MS));
    let after: RefreshNote = null;
    let online: string | null = null;
    try {
      [online] = await Promise.all([host.online(), this.reread()]);
    } catch {
      after = 'offline';
    }
    await shown;
    this.pulling = false;
    if (online !== null && online !== host.version) {
      const now = host.hold();
      if (now) after = `held.${now}`;
      else if (this.changeTo(online)) return;
      else after = 'stale';
    }
    this.say(after);
  }

  dispose(): void {
    clearTimeout(this.timer);
  }

  private async reread(): Promise<void> {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const late = new Promise<void>((resolve) => (timer = setTimeout(resolve, REREAD_MS)));
    await Promise.race([this.host.reread(), late]);
    clearTimeout(timer);
  }

  private say(note: RefreshNote): void {
    clearTimeout(this.timer);
    this.host.note(note);
    if (note && note !== 'updating') this.timer = setTimeout(() => this.host.note(null), NOTE_MS);
  }

  /** Reloads for another version, once for each: a cache that keeps answering with the old page must not make a loop. */
  private changeTo(online: string): boolean {
    const { version, store, reload } = this.host;
    if (version === null || online === version || !store) return false;
    try {
      if (store.getItem(TRIED) === online) return false;
      store.setItem(TRIED, online);
    } catch {
      return false;
    }
    reload();
    return true;
  }
}

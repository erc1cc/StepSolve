/**
 * Anonymous usage events (phase 9): which kinds of problem and methods are used, never the
 * problem itself. The visit id lives only in this page's memory, so it is gone on a refresh
 * or when the tab closes; nothing is stored in the browser. The server keeps only the fields
 * listed in stepsolve_jobs/events.py.
 */

/** How a problem got into the box. */
export type InputWay = "typed" | "example" | "recent" | "link" | "picture" | "phone" | "voice";

export type UsageEvent =
  | {
      name: "ask";
      input: InputWay;
      /** What was read from a picture or speech was changed before solving. */
      edited: boolean;
      outcome: "ok" | "failed";
      kind?: string;
      cache?: string;
      ms: number;
    }
  | { name: "walk"; kind: string; method: string; mode: "step" | "all"; reached: number; steps: number };

export const WAIT_MS = 2000;
export const MAX_BATCH = 20; // the server takes no more at once
export const MAX_MS = 120_000;

/** Collects events for a moment and sends them together. */
export class Tracker {
  private waiting: UsageEvent[] = [];
  private timer: ReturnType<typeof setTimeout> | undefined;
  private leaving = false;

  constructor(
    private send: (body: string) => void,
    private visit: string,
  ) {}

  track(event: UsageEvent) {
    this.waiting.push(event);
    // A page being closed won't live to see the timer.
    if (this.leaving || this.waiting.length >= MAX_BATCH) this.flush();
    else this.timer ??= setTimeout(() => this.flush(), WAIT_MS);
  }

  flush() {
    clearTimeout(this.timer);
    this.timer = undefined;
    if (!this.waiting.length) return;
    const events = this.waiting.splice(0);
    try {
      this.send(JSON.stringify({ visit: this.visit, events }));
    } catch {
      /* statistics never get in the way */
    }
  }

  leave() {
    this.leaving = true;
    this.flush();
  }

  /** Back from the browser's back/forward cache. */
  back() {
    this.leaving = false;
  }
}

/** The browser's "don't track or share" settings. */
export function optedOut(nav: { globalPrivacyControl?: boolean; doNotTrack?: string | null }): boolean {
  return nav.globalPrivacyControl === true || nav.doNotTrack === "1";
}

/** What the page put in the box for the student, and how. `asked`: it has been solved since. */
export type Put = { way: InputWay; text: string; asked?: boolean };

/** How the problem being solved was entered. */
export function wayOf(
  asked: string,
  put: Put | null,
): { input: InputWay; edited: boolean } {
  if (!put) return { input: "typed", edited: false };
  if (asked === put.text) return { input: put.way, edited: false };
  // An example or link that was changed is a problem of the student's own, and so is a
  // picture's problem changed after it was solved: that wasn't correcting a misreading.
  const read = !put.asked && (put.way === "picture" || put.way === "phone" || put.way === "voice");
  return read ? { input: put.way, edited: true } : { input: "typed", edited: false };
}

function visitId(): string {
  const b = crypto.getRandomValues(new Uint8Array(16));
  const hex = Array.from(b, (n) => n.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

let tracker: Tracker | null = null;

export function track(event: UsageEvent) {
  tracker?.track(event);
}

/** Called once, by the main page (not the phone's camera page). */
export function startTracking() {
  if (tracker || optedOut(navigator)) return;
  const made = new Tracker((body) => {
    // keepalive: the request outlives the page.
    void fetch("/api/events", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      keepalive: true,
    }).catch(() => {});
  }, visitId());
  tracker = made;
  window.addEventListener("pagehide", () => made.leave());
  window.addEventListener("pageshow", () => made.back());
}

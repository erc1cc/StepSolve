/**
 * What the browser remembers: the problem in the address bar (so refresh, back and a
 * shared link reopen it), the last few problems, and the theme. Nothing leaves the
 * browser. Storage can be unavailable (private mode, blocked), so every read and write
 * survives that.
 */

// ---------------------------------------------------------------- the address bar

const PARAM = "q";

export function problemFrom(search: string): string | null {
  const q = new URLSearchParams(search).get(PARAM);
  return q && q.trim() ? q : null;
}

/** The same URL with the problem in it, or without it for null. */
export function urlWith(href: string, latex: string | null): string {
  const url = new URL(href);
  if (latex) url.searchParams.set(PARAM, latex);
  else url.searchParams.delete(PARAM);
  return url.pathname + url.search + url.hash;
}

// ---------------------------------------------------------------- recent problems

export const RECENT_KEY = "stepsolve:recent";
export const RECENT_MAX = 10;

type Store = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function loadRecent(store: Store | undefined): string[] {
  try {
    const raw = JSON.parse(store?.getItem(RECENT_KEY) ?? "[]") as unknown;
    return Array.isArray(raw) ? raw.filter((x): x is string => typeof x === "string").slice(0, RECENT_MAX) : [];
  } catch {
    return [];
  }
}

/** Newest first, no duplicates, at most RECENT_MAX. Returns the new list. */
export function addRecent(store: Store | undefined, latex: string): string[] {
  const next = [latex, ...loadRecent(store).filter((x) => x !== latex)].slice(0, RECENT_MAX);
  try {
    store?.setItem(RECENT_KEY, JSON.stringify(next));
  } catch {
    /* full or blocked: the list just isn't kept */
  }
  return next;
}

export function clearRecent(store: Store | undefined): void {
  try {
    store?.removeItem(RECENT_KEY);
  } catch {
    /* blocked */
  }
}

// ---------------------------------------------------------------- theme

export type Theme = "system" | "light" | "dark";
export const THEME_KEY = "stepsolve:theme";
const THEMES: Theme[] = ["system", "light", "dark"];

export function loadTheme(store: Store | undefined): Theme {
  try {
    const t = store?.getItem(THEME_KEY);
    return THEMES.includes(t as Theme) ? (t as Theme) : "system";
  } catch {
    return "system";
  }
}

export function saveTheme(store: Store | undefined, theme: Theme): void {
  try {
    if (theme === "system") store?.removeItem(THEME_KEY);
    else store?.setItem(THEME_KEY, theme);
  } catch {
    /* blocked */
  }
}

export function nextTheme(t: Theme): Theme {
  return THEMES[(THEMES.indexOf(t) + 1) % THEMES.length] ?? "system";
}

/** "system" leaves the choice to the stylesheet's prefers-color-scheme rule. */
/** `data-theme` is our own; MathLive's on-screen keyboard looks for a plain `theme`. */
export function applyTheme(root: HTMLElement, theme: Theme): void {
  for (const name of ["data-theme", "theme"]) {
    if (theme === "system") root.removeAttribute(name);
    else root.setAttribute(name, theme);
  }
}

export function safeStorage(): Storage | undefined {
  try {
    return window.localStorage;
  } catch {
    return undefined;
  }
}

// ---------------------------------------------------------------- "try it first"

export const TRY_FIRST_KEY = "stepsolve:try-first";

export function loadTryFirst(store: Store | undefined): boolean {
  try {
    return store?.getItem(TRY_FIRST_KEY) === "1";
  } catch {
    return false;
  }
}

export function saveTryFirst(store: Store | undefined, on: boolean): void {
  try {
    if (on) store?.setItem(TRY_FIRST_KEY, "1");
    else store?.removeItem(TRY_FIRST_KEY);
  } catch {
    /* blocked */
  }
}

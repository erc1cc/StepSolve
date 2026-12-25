/**
 * The walkthrough's state: which steps are showing, which results the student has
 * revealed ("try it first" hides them), and which "why?" notes are open.
 *
 * In "step" mode the student sees steps 1..shown and moves on with Next. In "all" mode
 * every step shows at once. Pure functions, so the component stays thin and this is
 * tested directly.
 */

export type Mode = "step" | "all";

export type Walk = {
  mode: Mode;
  shown: number; // steps visible in "step" mode, at least 1
  revealed: ReadonlySet<number>;
  why: ReadonlySet<number>;
};

export type WalkAction =
  | { type: "next" }
  | { type: "back" }
  | { type: "mode"; mode: Mode }
  | { type: "restart" }
  | { type: "reveal"; index: number }
  | { type: "why"; index: number };

export function startWalk(mode: Mode = "step"): Walk {
  return { mode, shown: 1, revealed: new Set(), why: new Set() };
}

/** Context the reducer needs from the method: how many steps, and which have a result. */
export type Steps = { total: number; hasResult: (index: number) => boolean; tryFirst: boolean };

export function isHidden(w: Walk, s: Steps, index: number): boolean {
  return s.tryFirst && s.hasResult(index) && !w.revealed.has(index);
}

export function isVisible(w: Walk, index: number): boolean {
  return w.mode === "all" || index < w.shown;
}

/** The step Next acts on: the last one showing. */
export function current(w: Walk): number {
  return w.shown - 1;
}

export function isFinished(w: Walk, s: Steps): boolean {
  if (s.total === 0) return true;
  if (w.mode === "all") return true;
  return w.shown >= s.total && !isHidden(w, s, s.total - 1);
}

export function walk(w: Walk, action: WalkAction, s: Steps): Walk {
  switch (action.type) {
    case "next": {
      if (w.mode === "all") return w;
      const at = current(w);
      // With "try it first", Next first shows the result the student was working toward.
      if (isHidden(w, s, at)) return { ...w, revealed: add(w.revealed, at) };
      return { ...w, shown: Math.min(w.shown + 1, Math.max(s.total, 1)) };
    }
    case "back":
      return w.mode === "all" ? w : { ...w, shown: Math.max(1, w.shown - 1) };
    case "mode":
      return { ...w, mode: action.mode };
    case "restart":
      return startWalk(w.mode);
    case "reveal":
      return { ...w, revealed: add(w.revealed, action.index) };
    case "why":
      return { ...w, why: toggle(w.why, action.index) };
  }
}

function add(set: ReadonlySet<number>, n: number): ReadonlySet<number> {
  return new Set([...set, n]);
}

function toggle(set: ReadonlySet<number>, n: number): ReadonlySet<number> {
  const next = new Set(set);
  if (next.has(n)) next.delete(n);
  else next.add(n);
  return next;
}

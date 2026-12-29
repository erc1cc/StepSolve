import type { Method } from "./api";
import { plural } from "./methods";

const tidy = (latex: string) => latex.replace(/\s+/g, " ").trim();

/**
 * Indices of `a`'s steps that arrive at a line `b` also passes through. The answer itself
 * doesn't count: every method ends there.
 */
export function sharedLines(a: Method, b: Method): Set<number> {
  const answers = new Set([tidy(a.answer), tidy(b.answer)]);
  const theirs = new Set(b.steps.flatMap((s) => (s.latex ? [tidy(s.latex)] : [])));
  return new Set(
    a.steps.flatMap((s, i) => {
      const line = s.latex && tidy(s.latex);
      return line && theirs.has(line) && !answers.has(line) ? [i] : [];
    }),
  );
}

export function lengths(a: Method, b: Method): string {
  const d = a.step_count - b.step_count;
  if (d === 0) return `Both take ${plural(a.step_count, "step")}.`;
  const shorter = d < 0 ? a : b;
  return `${shorter.name} is ${plural(Math.abs(d), "step")} shorter.`;
}

/** The method to set beside `picked` first: the next in the list. */
export function partner(picked: number, count: number): number {
  return (picked + 1) % count;
}

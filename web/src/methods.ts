import type { Method } from "./api";

/** The verifier's check names, as a student would read them. */
export const CHECKS: Record<string, string> = {
  exact: "checked exactly",
  numeric: "checked numerically",
  claims: "claims checked",
  "solution sets": "same solutions",
  "row reduction": "row equivalent",
  "same span": "same span",
  "eigenvalues and eigenspaces": "same eigenpairs",
};

export function checkLabel(name: string): string | null {
  return CHECKS[name] ?? null;
}

/** The distinct checks a method's steps passed, in first-seen order. */
export function checksOf(m: Method): string[] {
  const seen: string[] = [];
  for (const s of m.steps) {
    const label = checkLabel(s.checked);
    if (label && !seen.includes(label)) seen.push(label);
  }
  return seen;
}

/** Indices of the methods with the fewest steps, when that tells them apart. */
export function fewestSteps(methods: Method[]): Set<number> {
  if (methods.length < 2) return new Set();
  const counts = methods.map((m) => m.step_count);
  const min = Math.min(...counts);
  if (counts.every((c) => c === min)) return new Set();
  return new Set(counts.flatMap((c, i) => (c === min ? [i] : [])));
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** MathLive writes a few commands our parser doesn't know; rewrite them to plain LaTeX. */
export function normalize(latex: string): string {
  return latex
    .replace(/\\exponentialE/g, "e")
    .replace(/\\differentialD/g, "d")
    .replace(/\\imaginaryI/g, "i")
    // Inserted as \operatorname{eigenvalues}, MathLive hands it back wrapped in \mathrm.
    .replace(/\\operatorname\{\\mathrm\{([a-zA-Z]+)\}\}/g, "\\operatorname{$1}")
    .replace(/\\begin\{cases\}([\s\S]*?)\\end\{cases\}/g, (_, body: string) =>
      body
        .split("\\\\")
        .map((row) => row.replace(/&/g, "").trim())
        .filter(Boolean)
        .join(", "),
    )
    .trim();
}

/** True while the field still has empty slots (a fraction with no denominator, say). */
export function hasPlaceholder(latex: string): boolean {
  return /\\placeholder/.test(latex);
}

export type Piece = { math: boolean; text: string };

/** Split prose with inline `$...$` math into text and math pieces. */
export function splitInline(s: string): Piece[] {
  const parts = s.split("$");
  // An even number of parts means one "$" has no partner: the last part stays prose.
  const unmatched = parts.length % 2 === 0;
  const out: Piece[] = [];
  parts.forEach((text, i) => {
    if (unmatched && i === parts.length - 1) out.push({ math: false, text: `$${text}` });
    else if (text) out.push({ math: i % 2 === 1, text });
  });
  return out;
}

const KINDS: Record<string, string> = {
  indefinite_integral: "Indefinite integral",
  definite_integral: "Definite integral",
  double_integral: "Double integral",
  derivative: "Derivative",
  limit: "Limit",
  equation: "Equation",
  system: "System of equations",
  linear_system: "Linear system",
  determinant: "Determinant",
  inverse: "Inverse",
  transpose: "Transpose",
  rref: "Row reduction",
  rank: "Rank",
  nullspace: "Null space",
  eigenvalues: "Eigenvalues",
  eigenvectors: "Eigenvectors",
  expression: "Expression",
};

export function kindLabel(kind: string): string {
  return KINDS[kind] ?? kind.replace(/_/g, " ");
}

import { convertLatexToMarkup, convertLatexToSpeakableText } from "mathlive";
import { useMemo } from "react";
import { splitInline } from "./latex";

/**
 * Static LaTeX, rendered by MathLive (the server only sends LaTeX built from SymPy).
 * Screen readers get the math read out as words ("the integral of x times e to the x")
 * instead of the markup's individual glyphs.
 */
export function Tex({ latex, display = false }: { latex: string; display?: boolean }) {
  const html = useMemo(
    // MathLive lays out \int and \frac at full size even in inline mode; \textstyle fixes that.
    () =>
      convertLatexToMarkup(display ? latex : `\\textstyle ${latex}`, {
        defaultMode: display ? "math" : "inline-math",
      }),
    [latex, display],
  );
  const spoken = useMemo(() => speak(latex), [latex]);
  return (
    <span
      className={display ? "tex tex-display" : "tex"}
      role="img"
      aria-label={spoken}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

/** Prose with inline math, as plain words for a screen reader's live announcement. */
export function speakProse(text: string): string {
  return splitInline(text)
    .map((p) => (p.math ? speak(p.text) : p.text))
    .join("");
}

function speak(latex: string): string {
  try {
    return convertLatexToSpeakableText(latex) || latex;
  } catch {
    return latex;
  }
}

/** Prose with inline `$...$` math. Text pieces go through React, so they're escaped. */
export function Prose({ text }: { text: string }) {
  return (
    <>
      {splitInline(text).map((p, i) => (p.math ? <Tex key={i} latex={p.text} /> : <span key={i}>{p.text}</span>))}
    </>
  );
}

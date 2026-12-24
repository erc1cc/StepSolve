import { convertLatexToMarkup } from "mathlive";
import { useMemo } from "react";
import { splitInline } from "./latex";

/** Static LaTeX, rendered by MathLive (the server only sends LaTeX built from SymPy). */
export function Tex({ latex, display = false }: { latex: string; display?: boolean }) {
  const html = useMemo(
    // MathLive lays out \int and \frac at full size even in inline mode; \textstyle fixes that.
    () =>
      convertLatexToMarkup(display ? latex : `\\textstyle ${latex}`, {
        defaultMode: display ? "math" : "inline-math",
      }),
    [latex, display],
  );
  return (
    <span className={display ? "tex tex-display" : "tex"} dangerouslySetInnerHTML={{ __html: html }} />
  );
}

/** Prose with inline `$...$` math. Text pieces go through React, so they're escaped. */
export function Prose({ text }: { text: string }) {
  return (
    <>
      {splitInline(text).map((p, i) => (p.math ? <Tex key={i} latex={p.text} /> : <span key={i}>{p.text}</span>))}
    </>
  );
}

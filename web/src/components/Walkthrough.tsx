import { useEffect, useMemo, useReducer, useRef } from "react";
import type { Citation, Method } from "../api";
import { Prose, speakProse, Tex } from "../Math";
import { checkLabel, plural } from "../methods";
import { track } from "../track";
import {
  current,
  isFinished,
  isHidden,
  isVisible,
  startWalk,
  walk,
  type Mode,
  type Steps,
  type Walk,
  type WalkAction,
} from "../walkthrough";

type Props = {
  kind: string;
  method: Method;
  mode: Mode;
  onMode: (mode: Mode) => void;
  tryFirst: boolean;
  onTryFirst: (on: boolean) => void;
};

/** Keys typed into a field are the student's, not the walkthrough's. */
function typing(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return target.closest("input, textarea, math-field, [contenteditable]") !== null;
}

export function Walkthrough({ kind, method, mode, onMode, tryFirst, onTryFirst }: Props) {
  const steps: Steps = useMemo(
    () => ({
      total: method.steps.length,
      hasResult: (i: number) => Boolean(method.steps[i]?.latex ?? method.steps[i]?.note),
      tryFirst,
    }),
    [method, tryFirst],
  );
  const [w, dispatch] = useReducer(
    (state: Walk, action: WalkAction) => walk(state, action, steps),
    mode,
    startWalk,
  );
  const list = useRef<HTMLOListElement>(null);

  useEffect(() => {
    if (w.mode !== mode) dispatch({ type: "mode", mode });
  }, [mode, w.mode]);

  // For the usage statistics: how far this method was followed, once it is closed.
  const seen = useRef({ kind, method, mode: w.mode, reached: 0 });
  seen.current = { kind, method, mode: w.mode, reached: Math.max(seen.current.reached, w.shown) };
  useEffect(() => {
    let sent = false;
    const report = () => {
      if (sent) return;
      sent = true;
      const { kind, method, mode, reached } = seen.current;
      const steps = method.steps.length;
      track({
        name: "walk",
        kind,
        method: method.origin === "ai" ? "ai" : method.id,
        mode,
        reached: mode === "all" ? steps : Math.min(reached, steps),
        steps,
      });
    };
    window.addEventListener("pagehide", report);
    return () => {
      window.removeEventListener("pagehide", report);
      report();
    };
  }, []);

  // → and ← move through the steps from anywhere on the page but the input.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
      if (e.key === "ArrowRight") dispatch({ type: "next" });
      else if (e.key === "ArrowLeft") dispatch({ type: "back" });
      else return;
      e.preventDefault();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Keep the step being worked on in view as it appears.
  const at = current(w);
  useEffect(() => {
    if (w.mode !== "step" || at === 0) return;
    const el = list.current?.children[at] as HTMLElement | undefined;
    el?.scrollIntoView?.({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }, [at, w.mode]);

  const total = steps.total;
  const done = isFinished(w, steps);
  const hiddenNow = w.mode === "step" && isHidden(w, steps, at);
  const progress = w.mode === "all" ? 1 : total ? w.shown / total : 1;

  return (
    <section className="walk" aria-label={`Walkthrough: ${method.name}`}>
      <header className="walk-bar">
        <div className="walk-where">
          <span className="mono">
            {w.mode === "all" ? plural(total, "step") : `Step ${Math.min(w.shown, total)} of ${total}`}
          </span>
          <div
            className="progress"
            role="progressbar"
            aria-label="Progress"
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={w.mode === "all" ? total : Math.min(w.shown, total)}
          >
            <i style={{ transform: `scaleX(${progress})` }} />
          </div>
        </div>
        <div className="seg" role="group" aria-label="Show">
          <button type="button" aria-pressed={mode === "step"} onClick={() => onMode("step")}>
            Step by step
          </button>
          <button type="button" aria-pressed={mode === "all"} onClick={() => onMode("all")}>
            Show all
          </button>
        </div>
        <label className="switch">
          <input type="checkbox" checked={tryFirst} onChange={(e) => onTryFirst(e.target.checked)} />
          <span className="switch-track" aria-hidden="true" />
          Try it first
        </label>
      </header>

      {method.source && <Source source={method.source} ai={method.origin === "ai"} />}

      <ol className="steps" ref={list}>
        {method.steps.map((s, i) => {
          if (!isVisible(w, i)) return null;
          const result = s.latex ?? s.note;
          const hidden = isHidden(w, steps, i);
          const check = checkLabel(s.checked);
          const whyOpen = w.why.has(i);
          return (
            <li key={i} className="step" data-current={w.mode === "step" && i === at ? "" : undefined}>
              <span className="mono idx">{i + 1}</span>
              <div className="step-body">
                <div className="step-head">
                  <span className="rule">
                    <Prose text={s.rule} />
                  </span>
                  {check && !hidden && <span className="check mono">✓ {check}</span>}
                  <button
                    type="button"
                    className="why-toggle"
                    aria-expanded={whyOpen}
                    onClick={() => dispatch({ type: "why", index: i })}
                  >
                    Why?
                  </button>
                </div>
                {whyOpen && (
                  <p className="why">
                    <Prose text={s.why} />
                  </p>
                )}
                {result &&
                  (hidden ? (
                    <button
                      type="button"
                      className="state state-hidden"
                      onClick={() => dispatch({ type: "reveal", index: i })}
                    >
                      Work this step out, then show the result
                    </button>
                  ) : (
                    <div className="state">
                      <Tex latex={result} display />
                    </div>
                  ))}
              </div>
            </li>
          );
        })}
      </ol>

      <p className="sr-only" aria-live="polite">
        {w.mode === "step" && method.steps[at]
          ? `Step ${at + 1} of ${total}: ${speakProse(method.steps[at].rule)}${hiddenNow ? ", result hidden" : ""}`
          : ""}
      </p>

      <footer className="walk-nav">
        {w.mode === "step" && (
          <>
            <button type="button" className="btn btn-quiet" disabled={w.shown <= 1} onClick={() => dispatch({ type: "back" })}>
              ← Back
            </button>
            {!done && (
              <button type="button" className="btn btn-ink" onClick={() => dispatch({ type: "next" })}>
                {hiddenNow ? "Show the result" : "Next step"} <kbd>→</kbd>
              </button>
            )}
          </>
        )}
        {done && (
          <div className="walk-done">
            <span className="eyebrow">Answer</span>
            <Tex latex={method.answer} display />
            {w.mode === "step" && total > 1 && (
              <button type="button" className="btn btn-quiet" onClick={() => dispatch({ type: "restart" })}>
                Start over
              </button>
            )}
          </div>
        )}
      </footer>
    </section>
  );
}

/** The textbook passage the method follows (or that teaches it), with its licence. */
function Source({ source, ai }: { source: Citation; ai: boolean }) {
  const where = source.title && source.title !== source.section ? `${source.section}: ${source.title}` : source.section;
  return (
    <p className="source">
      <span className="eyebrow">{ai ? "Based on" : "Learn more"}</span>{" "}
      <a href={source.url} target="_blank" rel="noopener noreferrer">
        {source.book}, <Prose text={where} />
      </a>{" "}
      <span className="muted mono">{source.license}</span>
    </p>
  );
}

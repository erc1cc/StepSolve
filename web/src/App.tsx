import { useCallback, useEffect, useRef, useState } from "react";
import { solve, watchMore, type Solution, type SolveError } from "./api";
import { Capture } from "./components/Capture";
import { Palette } from "./components/Palette";
import { Result } from "./components/Result";
import { Failure, Solving, type Waiting } from "./components/States";
import { hasPlaceholder, normalize } from "./latex";
import { Tex } from "./Math";
import { MathInput, type MathInputHandle } from "./MathInput";
import {
  addRecent,
  applyTheme,
  clearRecent,
  loadRecent,
  loadTheme,
  loadTryFirst,
  nextTheme,
  problemFrom,
  safeStorage,
  saveTheme,
  saveTryFirst,
  urlWith,
  type Theme,
} from "./prefs";
import { fetchReadiness } from "./readiness";
import { MAX_MS, track, wayOf, type InputWay, type Put } from "./track";
import type { Mode } from "./walkthrough";

const EXAMPLES = [
  "\\int x e^{x}\\,dx",
  "\\int_0^{\\pi} x \\sin x\\,dx",
  "\\int_0^1\\int_x^1 e^{y^2}\\,dy\\,dx",
  "\\int_{-1}^{1}\\int_{-\\sqrt{1-x^2}}^{\\sqrt{1-x^2}} e^{-(x^2+y^2)}\\,dy\\,dx",
  "\\frac{d}{dx} x^2 \\sin x",
  "\\lim_{x \\to 0} \\frac{\\sin x}{x}",
  "\\sqrt{x+1} = x - 1",
  "x+y=3, x-y=1",
  "\\det\\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}",
];

const THEME_LABEL: Record<Theme, string> = { system: "Auto", light: "Light", dark: "Dark" };

type State =
  | { phase: "idle" }
  | { phase: "solving"; status: Waiting; since: number }
  | { phase: "done"; value: Solution; at: number }
  | { phase: "failed"; error: SolveError; input: string };

const store = safeStorage();

export function App() {
  const input = useRef<MathInputHandle>(null);
  const [latex, setLatex] = useState("");
  const [state, setState] = useState<State>({ phase: "idle" });
  const [apiUp, setApiUp] = useState<boolean | null>(null);
  const [recent, setRecent] = useState(() => loadRecent(store));
  const [theme, setTheme] = useState<Theme>(() => loadTheme(store));
  const [mode, setMode] = useState<Mode>("step");
  const [tryFirst, setTryFirst] = useState(() => loadTryFirst(store));
  const inflight = useRef<AbortController | null>(null);
  const lastInput = useRef("");
  /** What was last put in the box for the student, and how: for the usage statistics. */
  const put = useRef<Put | null>(null);
  const resultRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    applyTheme(document.documentElement, theme);
    saveTheme(store, theme);
  }, [theme]);

  useEffect(() => saveTryFirst(store, tryFirst), [tryFirst]);

  const onInput = useCallback((value: string) => {
    setLatex(value);
    if (!value.trim()) put.current = null; // emptied: whatever comes next is typed
  }, []);

  const fill = useCallback((text: string, way: InputWay | null) => {
    const shown = input.current?.setValue(text) ?? text;
    put.current = way && { way, text: normalize(shown) };
  }, []);

  // Bring a fresh answer into view if it landed below the fold.
  useEffect(() => {
    if (state.phase !== "done" && state.phase !== "failed") return;
    const el = resultRef.current;
    if (el && el.getBoundingClientRect().top > window.innerHeight * 0.6) {
      el.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
    }
  }, [state]);

  useEffect(() => {
    const ctrl = new AbortController();
    fetchReadiness(ctrl.signal)
      .then((r) => setApiUp(r.status === "ready"))
      .catch(() => !ctrl.signal.aborted && setApiUp(false));
    return () => ctrl.abort();
  }, []);

  const run = useCallback(async (source: string, record = true) => {
    const text = normalize(source);
    if (!text || hasPlaceholder(text)) return;
    lastInput.current = text;
    // The problem goes in the address bar: refresh, back and a shared link reopen it.
    if (record && problemFrom(window.location.search) !== text) {
      window.history.pushState(null, "", urlWith(window.location.href, text));
    }
    inflight.current?.abort();
    const ctrl = new AbortController();
    inflight.current = ctrl;
    const since = Date.now();
    setState({ phase: "solving", status: "sending", since });
    const way = wayOf(text, put.current);
    if (put.current) put.current = { ...put.current, asked: true };
    try {
      const r = await solve(text, {
        signal: ctrl.signal,
        onStatus: (status) => !ctrl.signal.aborted && setState((s) => (s.phase === "solving" ? { ...s, status } : s)),
      });
      if (ctrl.signal.aborted) return;
      const ms = Math.min(Date.now() - since, MAX_MS);
      if (r.ok) track({ name: "ask", ...way, outcome: "ok", kind: r.value.kind, cache: r.value.cache, ms });
      else track({ name: "ask", ...way, outcome: "failed", ms });
      if (r.ok) {
        setRecent(addRecent(store, text));
        const at = Date.now();
        setState({ phase: "done", value: r.value, at });
        if (r.value.more === "pending") {
          // AI-proposed methods are still being written and checked: add them when in.
          const final = await watchMore(r.value, { signal: ctrl.signal });
          if (!ctrl.signal.aborted) {
            setState((s) => (s.phase === "done" && s.at === at ? { ...s, value: final } : s));
          }
        }
      } else {
        setState({ phase: "failed", error: r.error, input: text });
      }
    } catch {
      /* aborted by a newer request, or cancelled */
    }
  }, []);

  const cancel = useCallback(() => {
    inflight.current?.abort();
    inflight.current = null;
    setState({ phase: "idle" });
    input.current?.focus();
  }, []);

  // Open the problem in the address bar, now and whenever back/forward changes it.
  useEffect(() => {
    function fromUrl() {
      const q = problemFrom(window.location.search);
      if (q) {
        fill(q, "link");
        if (put.current) put.current.text = normalize(q); // solved as the link has it
        void run(q, false);
      } else {
        inflight.current?.abort();
        fill("", null);
        setState({ phase: "idle" });
      }
    }
    if (problemFrom(window.location.search)) fromUrl();
    window.addEventListener("popstate", fromUrl);
    return () => window.removeEventListener("popstate", fromUrl);
  }, [run, fill]);

  useEffect(() => {
    if (state.phase !== "solving") return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && cancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [state.phase, cancel]);

  // A problem read from a picture goes in the box and waits there: the student checks it first.
  const placeRead = useCallback(
    (read: string, way: InputWay) => {
      inflight.current?.abort();
      setState({ phase: "idle" });
      fill(read, way);
    },
    [fill],
  );

  function tryExample(ex: string, way: InputWay) {
    fill(ex, way);
    if (put.current) put.current.text = normalize(ex); // solved as written, not as shown
    void run(ex);
  }

  const incomplete = hasPlaceholder(latex);
  const solving = state.phase === "solving";

  return (
    <>
      <a className="skip" href="#problem">
        Skip to the problem
      </a>
      <header className="topbar">
        <div className="wrap topbar-row">
          <span className="wordmark">StepSolve</span>
          <span className="eyebrow">Calculus · Linear algebra</span>
          <a className="eyebrow status" href="/status" data-up={apiUp ?? undefined}>
            <i /> {apiUp === null ? "connecting" : apiUp ? "solver online" : "solver offline"}
          </a>
          <button
            type="button"
            className="theme-btn mono"
            onClick={() => setTheme(nextTheme(theme))}
            aria-label={`Theme: ${THEME_LABEL[theme]}. Switch to ${THEME_LABEL[nextTheme(theme)]}`}
            title="Theme"
          >
            <span className="theme-dot" aria-hidden="true" data-theme-choice={theme} /> {THEME_LABEL[theme]}
          </button>
        </div>
      </header>

      <main className="wrap" id="problem">
        <section className="ask">
          <p className="eyebrow">Type, photograph or say a problem</p>
          <h1>See every way to solve it.</h1>
          <p className="lede">
            Pick a method and follow it step by step. Every step is checked by a computer algebra
            system before you see it.
          </p>

          <form
            className="input-row"
            onSubmit={(e) => {
              e.preventDefault();
              void run(latex);
            }}
          >
            <MathInput ref={input} onChange={onInput} onSubmit={() => void run(latex)} />
            <button className="btn btn-ink" type="submit" disabled={!latex.trim() || incomplete || solving}>
              {solving ? "Solving…" : "Solve"} <kbd>↵</kbd>
            </button>
          </form>
          <Palette onInsert={(t) => input.current?.insert(t)} />
          <p className="hint">
            {incomplete
              ? "Fill in the empty boxes first (Tab moves between them)."
              : "Or type it: int, sqrt, lim and / format as you go; _ and ^ add bounds. Separate equations with commas."}
          </p>

          <Capture onProblem={placeRead} />

          <div className="examples">
            <span className="eyebrow">Try</span>
            {EXAMPLES.map((ex) => (
              <button key={ex} type="button" className="chip" onClick={() => tryExample(ex, "example")}>
                <Tex latex={ex} />
              </button>
            ))}
          </div>
          {recent.length > 0 && (
            <div className="examples recent">
              <span className="eyebrow">Recent</span>
              {recent.map((r) => (
                <button key={r} type="button" className="chip" onClick={() => tryExample(r, "recent")}>
                  <Tex latex={r} />
                </button>
              ))}
              <button
                type="button"
                className="link-btn mono"
                onClick={() => {
                  clearRecent(store);
                  setRecent([]);
                }}
              >
                Clear
              </button>
            </div>
          )}
        </section>

        <div ref={resultRef} className="result-anchor" aria-live="polite">
          {state.phase === "solving" && <Solving status={state.status} since={state.since} onCancel={cancel} />}
          {state.phase === "failed" && (
            <Failure
              error={state.error}
              input={state.input}
              onRetry={() => void run(lastInput.current, false)}
              onEdit={() => input.current?.focus()}
            />
          )}
          {state.phase === "done" && (
            <Result
              key={state.at}
              value={state.value}
              mode={mode}
              onMode={setMode}
              tryFirst={tryFirst}
              onTryFirst={setTryFirst}
            />
          )}
        </div>
      </main>
    </>
  );
}

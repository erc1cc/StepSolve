import { useEffect, useRef, useState } from "react";
import { solve, type Method, type Solution, type SolveError } from "./api";
import { hasPlaceholder, kindLabel, normalize } from "./latex";
import { Prose, Tex } from "./Math";
import { MathInput, type MathInputHandle } from "./MathInput";
import { fetchReadiness } from "./readiness";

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

const CHECKS: Record<string, string> = {
  exact: "checked exactly",
  numeric: "checked numerically",
  claims: "claims checked",
  "solution sets": "same solutions",
  "row reduction": "row equivalent",
  "same span": "same span",
  "eigenvalues and eigenspaces": "same eigenpairs",
};

type State =
  | { phase: "idle" }
  | { phase: "solving" }
  | { phase: "done"; value: Solution }
  | { phase: "failed"; error: SolveError; input: string };

export function App() {
  const input = useRef<MathInputHandle>(null);
  const [latex, setLatex] = useState("");
  const [state, setState] = useState<State>({ phase: "idle" });
  const [picked, setPicked] = useState(0);
  const [apiUp, setApiUp] = useState<boolean | null>(null);
  const inflight = useRef<AbortController | null>(null);
  const resultRef = useRef<HTMLDivElement>(null);

  // Bring a fresh answer into view if it landed below the fold.
  useEffect(() => {
    if (state.phase !== "done" && state.phase !== "failed") return;
    const el = resultRef.current;
    if (el && el.getBoundingClientRect().top > window.innerHeight * 0.6) {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [state]);

  useEffect(() => {
    const ctrl = new AbortController();
    fetchReadiness(ctrl.signal)
      .then((r) => setApiUp(r.status === "ready"))
      .catch(() => !ctrl.signal.aborted && setApiUp(false));
    return () => ctrl.abort();
  }, []);

  async function run(source = latex) {
    const text = normalize(source);
    if (!text || hasPlaceholder(text)) return;
    inflight.current?.abort();
    const ctrl = new AbortController();
    inflight.current = ctrl;
    setState({ phase: "solving" });
    try {
      const r = await solve(text, ctrl.signal);
      if (ctrl.signal.aborted) return;
      setPicked(0);
      setState(r.ok ? { phase: "done", value: r.value } : { phase: "failed", error: r.error, input: text });
    } catch {
      /* aborted by a newer request */
    }
  }

  function tryExample(ex: string) {
    input.current?.setValue(ex);
    void run(ex);
  }

  const incomplete = hasPlaceholder(latex);

  return (
    <>
      <header className="topbar">
        <div className="wrap topbar-row">
          <span className="wordmark">StepSolve</span>
          <span className="eyebrow">Calculus · Linear algebra</span>
          <span className="eyebrow status" data-up={apiUp ?? undefined}>
            <i /> {apiUp === null ? "connecting" : apiUp ? "solver online" : "solver offline"}
          </span>
        </div>
      </header>

      <main className="wrap">
        <section className="ask">
          <p className="eyebrow">Type a problem</p>
          <h1>See every way to solve it.</h1>
          <p className="lede">
            Pick a method and follow it step by step. Every step is checked by a computer algebra
            system before you see it.
          </p>

          <form
            className="input-row"
            onSubmit={(e) => {
              e.preventDefault();
              void run();
            }}
          >
            <MathInput ref={input} onChange={setLatex} onSubmit={() => void run()} />
            <button
              className="btn btn-ink"
              type="submit"
              disabled={!latex.trim() || incomplete || state.phase === "solving"}
            >
              {state.phase === "solving" ? "Solving…" : "Solve"} <kbd>↵</kbd>
            </button>
          </form>
          <p className="hint">
            {incomplete
              ? "Fill in the empty boxes first."
              : "Type int, sqrt, lim or / and it formats as you go. After int, _ and ^ add bounds; write a double integral as two, like ∫∫ … dy dx. Separate equations with commas."}
          </p>

          <div className="examples">
            <span className="eyebrow">Try</span>
            {EXAMPLES.map((ex) => (
              <button key={ex} type="button" className="chip" onClick={() => tryExample(ex)}>
                <Tex latex={ex} />
              </button>
            ))}
          </div>
        </section>

        <div ref={resultRef} className="result-anchor" aria-live="polite">
          {state.phase === "failed" && <Failure error={state.error} input={state.input} />}
          {state.phase === "solving" && <div className="result skeleton" aria-busy="true" />}
          {state.phase === "done" && <Result value={state.value} picked={picked} onPick={setPicked} />}
        </div>
      </main>
    </>
  );
}

function Failure({ error, input }: { error: SolveError; input: string }) {
  const at = error.position;
  return (
    <section className="result failure" role="alert">
      <p className="eyebrow">Couldn't solve that</p>
      <p>{error.message}</p>
      {at !== undefined && (
        <pre className="where">
          {input.slice(0, at)}
          <mark>{input.slice(at, at + Math.max(error.length ?? 1, 1)) || " "}</mark>
          {input.slice(at + Math.max(error.length ?? 1, 1))}
        </pre>
      )}
    </section>
  );
}

function Result({ value, picked, onPick }: { value: Solution; picked: number; onPick: (i: number) => void }) {
  const method: Method | undefined = value.methods[picked];
  const ms = value.timings_ms.total;
  const cached = value.cache !== undefined && value.cache !== "solved";
  return (
    <section className="result">
      <div className="summary">
        <div>
          <p className="eyebrow">
            <b>{kindLabel(value.kind)}</b>
            {cached ? <> · from cache</> : ms !== undefined && <> · solved in {Math.round(ms)} ms</>}
          </p>
          <Tex latex={value.problem} display />
        </div>
        {value.answer && (
          <div className="answer">
            <p className="eyebrow">Answer</p>
            <Tex latex={value.answer} display />
          </div>
        )}
      </div>

      {value.methods.length === 0 ? (
        <p className="muted">No step-by-step method covers this one yet, so only the answer is shown.</p>
      ) : (
        <div className="body">
          <nav className="methods" aria-label="Methods">
            <p className="eyebrow">
              {value.methods.length} {value.methods.length === 1 ? "method" : "methods"}
            </p>
            {value.methods.map((m, i) => (
              <button
                key={m.id + i}
                type="button"
                className="method"
                aria-current={i === picked}
                onClick={() => onPick(i)}
              >
                <span className="mono idx">{String(i + 1).padStart(2, "0")}</span>
                <span className="method-text">
                  <span className="method-name">
                    <Prose text={m.name} />
                  </span>
                  <span className="method-when">
                    <Prose text={m.when} />
                  </span>
                </span>
                <span className="mono count">{m.step_count} {m.step_count === 1 ? "step" : "steps"}</span>
              </button>
            ))}
          </nav>

          {method && (
            <ol className="steps" key={picked}>
              {method.steps.map((s, i) => (
                <li key={i} className="step">
                  <span className="mono idx">{i + 1}</span>
                  <div className="step-body">
                    <div className="step-head">
                      <span className="rule">{s.rule}</span>
                      {CHECKS[s.checked] && <span className="check mono">✓ {CHECKS[s.checked]}</span>}
                    </div>
                    <p className="why">
                      <Prose text={s.why} />
                    </p>
                    {(s.latex ?? s.note) && (
                      <div className="state">
                        <Tex latex={(s.latex ?? s.note)!} display />
                      </div>
                    )}
                  </div>
                </li>
              ))}
            </ol>
          )}
        </div>
      )}

      {value.rejected.length > 0 && (
        <details className="rejected">
          <summary className="eyebrow">Methods that didn't apply ({value.rejected.length})</summary>
          <ul>
            {value.rejected.map((r) => (
              <li key={r.id}>
                <span className="mono">{r.id.replace(/_/g, " ")}</span> <span className="muted">{r.reason}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

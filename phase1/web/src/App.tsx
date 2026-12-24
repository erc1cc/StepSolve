import { useEffect, useState } from "react";
import { fetchReadiness, summarize, type Readiness } from "./readiness";

export function App() {
  const [readiness, setReadiness] = useState<Readiness | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    fetchReadiness(ctrl.signal)
      .then(setReadiness)
      .catch((e: unknown) => {
        if (!ctrl.signal.aborted) setError(String(e));
      });
    return () => ctrl.abort();
  }, []);

  return (
    <main style={{ fontFamily: "system-ui, sans-serif", maxWidth: 640, margin: "4rem auto" }}>
      <h1>StepSolve</h1>
      <p>Phase 1 skeleton. Solving arrives in phase 3.</p>
      <h2>Backend</h2>
      {error && <p>API unreachable: {error}</p>}
      {!error && !readiness && <p>Checking…</p>}
      {readiness && (
        <ul>
          {summarize(readiness).map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      )}
    </main>
  );
}

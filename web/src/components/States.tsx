import { useEffect, useState } from "react";
import type { JobStatus, SolveError } from "../api";

export type Waiting = "sending" | JobStatus;

const LABEL: Record<Waiting, string> = { sending: "Solving", queued: "Queued", running: "Solving" };

/** While a job is out: what it's doing, for how long, and a way to stop waiting. */
export function Solving({ status, since, onCancel }: { status: Waiting; since: number; onCancel: () => void }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(t);
  }, []);
  const seconds = Math.floor((now - since) / 1000);
  return (
    <section className="result solving" aria-busy="true">
      <div className="solving-row">
        <p className="eyebrow" role="status">
          <span className="pulse" aria-hidden="true" /> {LABEL[status]}…{seconds >= 1 && ` ${seconds} s`}
        </p>
        <button type="button" className="link-btn mono" onClick={onCancel}>
          Cancel <kbd>esc</kbd>
        </button>
      </div>
      <div className="skeleton" />
    </section>
  );
}

export function Failure({
  error,
  input,
  onRetry,
  onEdit,
}: {
  error: SolveError;
  input: string;
  onRetry: () => void;
  onEdit: () => void;
}) {
  const at = error.position;
  const len = Math.max(error.length ?? 1, 1);
  return (
    <section className="result failure" role="alert">
      <p className="eyebrow">Couldn't solve that</p>
      <p className="failure-message">{error.message}</p>
      {at !== undefined && (
        <pre className="where">
          {input.slice(0, at)}
          <mark>{input.slice(at, at + len) || " "}</mark>
          {input.slice(at + len)}
        </pre>
      )}
      <div className="failure-actions">
        {error.retryable ? (
          <button type="button" className="btn btn-ink" onClick={onRetry}>
            Try again
          </button>
        ) : (
          <button type="button" className="btn btn-quiet" onClick={onEdit}>
            Edit the problem
          </button>
        )}
      </div>
    </section>
  );
}

import { useEffect, useState, type ReactNode } from "react";
import { fetchStatus, NOT_ENOUGH, parts, showRate, showTime, showWaiting, type Speed, type Status } from "./status";

const EVERY_MS = 15_000;

/** /status: whether StepSolve is working and how fast, for anyone. */
export function StatusPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    document.title = "Status · StepSolve";
    const ctrl = new AbortController();
    async function load() {
      if (document.hidden) return;
      try {
        const next = await fetchStatus(ctrl.signal);
        setStatus(next);
        setFailed(false);
      } catch {
        if (!ctrl.signal.aborted) setFailed(true);
      }
    }
    void load();
    const timer = setInterval(() => void load(), EVERY_MS);
    const onShow = () => void load();
    document.addEventListener("visibilitychange", onShow);
    return () => {
      ctrl.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onShow);
    };
  }, []);

  const headline = failed
    ? "StepSolve can't be reached."
    : !status
      ? "Checking…"
      : status.ok
        ? "Everything is working."
        : "Something isn't working.";

  return (
    <>
      <header className="topbar">
        <div className="wrap topbar-row">
          <a className="wordmark" href="/">
            StepSolve
          </a>
          <span className="eyebrow">Status</span>
        </div>
      </header>
      <main className="wrap status-page">
        <div role="status">
          <h1>{headline}</h1>
        </div>
        {failed && <p className="lede">Trying again every few seconds.</p>}
        {status && !failed && (
          <>
            <section aria-labelledby="parts">
              <h2 className="eyebrow" id="parts">
                Right now
              </h2>
              <dl className="facts">
                {parts(status.checks).map((p) => (
                  <Fact key={p.name} name={p.name}>
                    <span className="status part" data-up={p.ok}>
                      <i /> {p.ok ? "Working" : "Down"}
                    </span>
                  </Fact>
                ))}
                <Fact name="Problems waiting" note={`Past ${status.queue.full_at}, new ones are asked to try again shortly.`}>
                  {showWaiting(status.queue)}
                </Fact>
              </dl>
            </section>
            <section aria-labelledby="speed">
              <h2 className="eyebrow" id="speed">
                Last {status.speed_days} days
              </h2>
              <dl className="facts">
                <Fact name="A new problem" note="Time on our server to solve it.">
                  <Times speed={status.speed.new} />
                </Fact>
                <Fact name="A problem seen before" note="Its checked answer was saved.">
                  <Times speed={status.speed.cached} />
                </Fact>
                <Fact name="Answered from saved answers">{showRate(status.cache_rate)}</Fact>
              </dl>
            </section>
            <section aria-labelledby="ai">
              <h2 className="eyebrow" id="ai">
                Last {status.ai_days} days
              </h2>
              <dl className="facts">
                <Fact
                  name="AI methods that passed the check"
                  note="AI suggests extra methods. Any with a step that can't be verified is thrown out before you see it."
                >
                  {showRate(status.ai_pass_rate)}
                </Fact>
              </dl>
            </section>
          </>
        )}
      </main>
    </>
  );
}

function Fact({ name, note, children }: { name: string; note?: string; children: ReactNode }) {
  return (
    <div>
      <dt>
        {name}
        {note && <small>{note}</small>}
      </dt>
      <dd>{children}</dd>
    </div>
  );
}

function Times({ speed }: { speed: Speed | null }) {
  if (!speed) return <>{NOT_ENOUGH}</>;
  return (
    <>
      {showTime(speed.p50)}
      <small>{speed.p95.at_least ? `slowest 1 in 20: ${showTime(speed.p95)}` : `19 in 20 within ${showTime(speed.p95)}`}</small>
    </>
  );
}

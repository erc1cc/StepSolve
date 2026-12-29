import { useEffect, useState } from "react";
import { openHandoff, sendFromPhone } from "./capture";

type State = { phase: "ready" | "sending" | "sent" } | { phase: "failed" | "expired"; message: string };

/** What a phone shows after scanning the code: take a photo, and it goes to the desktop. */
export function PhonePage({ code }: { code: string }) {
  const [state, setState] = useState<State>({ phase: "ready" });

  useEffect(() => {
    void openHandoff(code).then((r) => {
      if (!r.ok && r.expired) setState({ phase: "expired", message: r.message });
    });
  }, [code]);

  async function send(file: File | undefined) {
    if (!file) return;
    setState({ phase: "sending" });
    const r = await sendFromPhone(code, file);
    if (r.ok) setState({ phase: "sent" });
    else setState({ phase: r.expired ? "expired" : "failed", message: r.message });
  }

  const busy = state.phase === "sending";
  return (
    <main className="phone">
      <span className="wordmark">StepSolve</span>
      <div role="status">
        {state.phase === "ready" && (
          <>
            <h1>Photograph the problem</h1>
            <p className="lede">Fill the frame with one problem, in good light.</p>
          </>
        )}
        {busy && (
          <>
            <h1>Reading…</h1>
            <p className="lede">Keep this page open for a moment.</p>
          </>
        )}
        {state.phase === "sent" && (
          <>
            <h1>It's on your computer</h1>
            <p className="lede">Check it there, then press Solve. You can put your phone away.</p>
          </>
        )}
        {state.phase === "failed" && (
          <>
            <h1>That didn't work</h1>
            <p className="lede">{state.message}</p>
          </>
        )}
        {state.phase === "expired" && (
          <>
            <h1>This link has expired</h1>
            <p className="lede">Make a new code on your computer and scan it again.</p>
          </>
        )}
      </div>
      {state.phase !== "expired" && (
        <label className={state.phase === "sent" ? "btn phone-btn" : "btn btn-ink phone-btn"} aria-disabled={busy}>
          {state.phase === "ready" ? "Take a photo" : "Take another photo"}
          <input
            type="file"
            accept="image/*"
            capture="environment"
            className="sr-only"
            disabled={busy}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = ""; // so the same file can be chosen again
              void send(file);
            }}
          />
        </label>
      )}
    </main>
  );
}

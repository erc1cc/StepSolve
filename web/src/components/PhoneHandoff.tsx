import { useEffect, useRef, useState } from "react";
import {
  phoneLink,
  startHandoff,
  watchHandoff,
  type Handoff,
  type HandoffState,
  type ReadProblem,
} from "../capture";
import { QrCode } from "./QrCode";

type Props = { onRead: (problems: ReadProblem[]) => void; onClose: () => void };

const STATUS: Record<HandoffState["status"], string> = {
  waiting: "Waiting for your phone…",
  opened: "Phone connected. Take the photo there.",
  reading: "Reading the photo…",
  done: "Got it.",
  failed: "",
  expired: "This code has expired.",
};

/** A QR code that opens the camera page on a phone; what it reads arrives here. */
export function PhoneHandoff({ onRead, onClose }: Props) {
  const [handoff, setHandoff] = useState<Handoff | null>(null);
  const [state, setState] = useState<HandoffState>({ status: "waiting", photo: 0 });
  const [problem, setProblem] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const read = useRef(onRead);
  read.current = onRead;

  useEffect(() => {
    const ctrl = new AbortController();
    setHandoff(null);
    setProblem(null);
    setState({ status: "waiting", photo: 0 });
    startHandoff(ctrl.signal)
      .then((made) => {
        if (ctrl.signal.aborted) return;
        if (typeof made === "string") return setProblem(made);
        setHandoff(made);
        return watchHandoff(
          made.id,
          (s) => {
            setState(s);
            if (s.status === "done") read.current(s.problems);
          },
          ctrl.signal,
        );
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [attempt]);

  const local = /^(localhost|127\.|\[::1\])/.test(window.location.hostname);
  const stopped = problem !== null || state.status === "expired";
  return (
    <section className="capture-panel handoff" aria-label="Use your phone's camera">
      {handoff && !stopped && (
        <QrCode text={phoneLink(window.location.origin, handoff.code)} label="QR code: scan it with your phone" />
      )}
      <div className="handoff-text">
        <p className="capture-title">Scan with your phone's camera</p>
        <p className="muted">It opens a page that takes one photo and sends it here. The photo isn't kept.</p>
        <p role="status">{problem ?? (state.status === "failed" ? state.message : STATUS[state.status])}</p>
        {local && <p className="muted">On localhost a phone can't open this link; it works on the deployed site.</p>}
        <div className="capture-actions">
          {stopped && (
            <button type="button" className="btn btn-quiet" onClick={() => setAttempt((n) => n + 1)}>
              New code
            </button>
          )}
          <button type="button" className="link-btn mono" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </section>
  );
}

import { useCallback, useEffect, useRef, useState } from "react";
import { pictureIn, readImage, type ReadProblem } from "../capture";
import { Tex } from "../Math";
import type { InputWay } from "../track";
import { MAX_SECONDS, startVoice, type Recording } from "../voice";
import { PhoneHandoff } from "./PhoneHandoff";

type State =
  | { phase: "idle" }
  | { phase: "phone" }
  | { phase: "voice"; step: "starting" | "listening" | "thinking"; heard: string }
  | { phase: "reading"; preview: string }
  | { phase: "read"; way: InputWay; problems: ReadProblem[]; picked: number; preview?: string; heard?: string }
  | { phase: "failed"; message: string; preview?: string };

/** Other ways to enter a problem. Each ends with it in the input box, for the student to check. */
export function Capture({ onProblem }: { onProblem: (latex: string, way: InputWay) => void }) {
  const [state, setState] = useState<State>({ phase: "idle" });
  const [dragging, setDragging] = useState(false);
  const inflight = useRef<AbortController | null>(null);
  const recording = useRef<Recording | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const place = useRef(onProblem);
  place.current = onProblem;

  const preview = "preview" in state ? state.preview : undefined;
  useEffect(() => () => void (preview && URL.revokeObjectURL(preview)), [preview]);

  /** Stop whatever is under way: only one thing is read at a time. */
  const stopAll = useCallback(() => {
    inflight.current?.abort();
    recording.current?.cancel();
    recording.current = null;
  }, []);

  const show = useCallback(
    (way: InputWay, problems: ReadProblem[], from: { preview?: string; heard?: string } = {}) => {
      setState({ phase: "read", way, problems, picked: 0, ...from });
      if (problems[0]) place.current(problems[0].latex, way);
    },
    [],
  );

  const read = useCallback(
    async (picture: File) => {
      stopAll();
      const ctrl = new AbortController();
      inflight.current = ctrl;
      const url = URL.createObjectURL(picture);
      setState({ phase: "reading", preview: url });
      try {
        const r = await readImage(picture, ctrl.signal);
        if (ctrl.signal.aborted) return;
        if (r.ok) show("picture", r.problems, { preview: url });
        else setState({ phase: "failed", message: r.message, preview: url });
      } catch {
        /* cancelled, or replaced by a newer picture */
      }
    },
    [show, stopAll],
  );

  function listen() {
    stopAll();
    setState({ phase: "voice", step: "starting", heard: "" });
    recording.current = startVoice({
      onListening: () => setState((s) => (s.phase === "voice" ? { ...s, step: "listening" } : s)),
      onHeard: (heard) => setState((s) => (s.phase === "voice" ? { ...s, heard } : s)),
      onThinking: () => setState((s) => (s.phase === "voice" ? { ...s, step: "thinking" } : s)),
      onDone: (problems, heard) => show("voice", problems, { heard }),
      onError: (message) => setState({ phase: "failed", message }),
    });
  }

  const close = useCallback(() => {
    stopAll();
    setState({ phase: "idle" });
  }, [stopAll]);

  useEffect(() => stopAll, [stopAll]);

  // Paste a screenshot or drop a file anywhere on the page. Pasted text still goes to the
  // input box: only a picture is taken.
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const picture = pictureIn(e.clipboardData?.files);
      if (!picture) return;
      e.preventDefault();
      e.stopPropagation();
      void read(picture);
    };
    const hasFiles = (e: DragEvent) => e.dataTransfer?.types.includes("Files") ?? false;
    const onOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      setDragging(true);
    };
    const onLeave = (e: DragEvent) => {
      if (e.relatedTarget === null) setDragging(false);
    };
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault(); // or the browser leaves the page to open the file
      setDragging(false);
      const picture = pictureIn(e.dataTransfer?.files);
      if (picture) void read(picture);
      else setState({ phase: "failed", message: "That isn't a picture. Try a JPEG, PNG or screenshot." });
    };
    window.addEventListener("paste", onPaste, true);
    window.addEventListener("dragover", onOver);
    window.addEventListener("dragleave", onLeave);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("paste", onPaste, true);
      window.removeEventListener("dragover", onOver);
      window.removeEventListener("dragleave", onLeave);
      window.removeEventListener("drop", onDrop);
    };
  }, [read]);

  const current = state.phase === "read" ? state.problems[state.picked] : undefined;
  return (
    <div className="capture">
      <div className="capture-ways">
        <span className="eyebrow">Or use</span>
        <button type="button" className="chip" onClick={() => file.current?.click()}>
          A picture
        </button>
        <button
          type="button"
          className="chip not-on-touch"
          aria-expanded={state.phase === "phone"}
          onClick={() => {
            stopAll();
            setState({ phase: "phone" });
          }}
        >
          Your phone's camera
        </button>
        <button type="button" className="chip" aria-expanded={state.phase === "voice"} onClick={listen}>
          Your voice
        </button>
        <input
          ref={file}
          type="file"
          accept="image/*,.heic,.heif"
          hidden
          aria-label="Choose a picture"
          onChange={(e) => {
            const picture = e.target.files?.[0];
            e.target.value = "";
            if (picture) void read(picture);
          }}
        />
        <span className="hint not-on-touch">You can also paste a screenshot or drop a picture anywhere.</span>
      </div>

      {state.phase === "phone" && <PhoneHandoff onRead={(p) => show("phone", p)} onClose={close} />}

      {state.phase === "voice" && (
        <section className="capture-panel" aria-label="Say the problem">
          <div>
            <p className="capture-title" role="status">
              {state.step === "starting" && "Starting the microphone…"}
              {state.step === "listening" && (
                <>
                  <span className="pulse pulse-live" aria-hidden="true" /> Listening. Say the problem.
                </>
              )}
              {state.step === "thinking" && "Writing it as math…"}
            </p>
            <p className={state.heard ? "heard" : "muted"}>
              {state.heard || `For example, “the integral of x squared, d x”. Up to ${MAX_SECONDS} seconds.`}
            </p>
            <p className="hint">Your browser turns speech into words, and may use its maker's online service to do it.</p>
            <div className="capture-actions">
              {state.step === "listening" && (
                <button
                  type="button"
                  className="btn btn-quiet"
                  onClick={() => recording.current?.stop()}
                >
                  Done talking
                </button>
              )}
              <button type="button" className="link-btn mono" onClick={close}>
                Cancel
              </button>
            </div>
          </div>
        </section>
      )}

      {(state.phase === "reading" || state.phase === "read" || state.phase === "failed") && (
        <section className="capture-panel" aria-label="What was read">
          {state.preview && (
            <img src={state.preview} alt="Your picture" onError={(e) => (e.currentTarget.hidden = true)} />
          )}
          <div>
            <div role="status">
              {state.phase === "reading" && <p className="capture-title">Reading the picture…</p>}
              {state.phase === "failed" && <p className="capture-title">{state.message}</p>}
              {state.phase === "read" && (
                <>
                  <p className="capture-title">Is this right?</p>
                  {state.heard && <p className="heard">Heard: “{state.heard}”</p>}
                  <p className="muted">
                    {current && !current.ok
                      ? `The solver can't take this one as written (${current.message}). Edit it above first.`
                      : "Check it in the box above, fix anything that was misread, then press Solve."}
                  </p>
                </>
              )}
            </div>
            {state.phase === "read" && state.problems.length > 1 && (
              <div className="capture-found" role="group" aria-label="Problems found">
                {state.problems.map((p, i) => (
                  <button
                    key={p.latex}
                    type="button"
                    className="chip"
                    aria-pressed={i === state.picked}
                    onClick={() => {
                      setState({ ...state, picked: i });
                      place.current(p.latex, state.way);
                    }}
                  >
                    <Tex latex={p.latex} />
                  </button>
                ))}
              </div>
            )}
            <div className="capture-actions">
              <button type="button" className="link-btn mono" onClick={close}>
                {state.phase === "reading" ? "Cancel" : "Dismiss"}
              </button>
            </div>
          </div>
        </section>
      )}
      {dragging && <div className="drop-here">Drop the picture to read it</div>}
    </div>
  );
}

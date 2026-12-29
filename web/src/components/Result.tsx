import { useState } from "react";
import type { Solution } from "../api";
import { kindLabel } from "../latex";
import { Tex } from "../Math";
import { partner } from "../compare";
import type { Mode } from "../walkthrough";
import { Compare } from "./Compare";
import { MethodCards } from "./MethodCards";
import { Walkthrough } from "./Walkthrough";

type Props = {
  value: Solution;
  mode: Mode;
  onMode: (mode: Mode) => void;
  tryFirst: boolean;
  onTryFirst: (on: boolean) => void;
};

export function Result({ value, mode, onMode, tryFirst, onTryFirst }: Props) {
  const [picked, setPicked] = useState(0);
  const [copied, setCopied] = useState(false);
  // "Try it first" would be pointless with the answer printed at the top.
  const [answerShown, setAnswerShown] = useState(false);
  const [pair, setPair] = useState<[number, number] | null>(null); // being compared
  const method = value.methods[picked];
  const ms = value.timings_ms.total;
  const cached = value.cache !== undefined && value.cache !== "solved";

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard blocked: the address bar still has the link */
    }
  }

  return (
    <section className="result">
      <div className="summary">
        <div className="summary-problem">
          <p className="eyebrow">
            <b>{kindLabel(value.kind)}</b>
            {cached ? <> · from cache</> : ms !== undefined && <> · solved in {Math.round(ms)} ms</>}
          </p>
          <Tex latex={value.problem} display />
        </div>
        <div className="summary-side">
          {value.answer &&
            (tryFirst && !answerShown ? (
              <button type="button" className="answer answer-hidden" onClick={() => setAnswerShown(true)}>
                <span className="eyebrow">Answer</span>
                <span>Hidden while you try it · show</span>
              </button>
            ) : (
              <div className="answer">
                <p className="eyebrow">Answer</p>
                <Tex latex={value.answer} display />
              </div>
            ))}
          <button type="button" className="link-btn mono" onClick={() => void copyLink()}>
            {copied ? "Link copied" : "Copy link"}
          </button>
        </div>
      </div>

      {value.methods.length === 0 ? (
        <p className="muted">No step-by-step method covers this one yet, so only the answer is shown.</p>
      ) : pair ? (
        <Compare
          methods={value.methods}
          pair={pair}
          onPair={setPair}
          onWalk={(i) => {
            setPicked(i);
            setPair(null);
          }}
          onClose={() => setPair(null)}
          tryFirst={tryFirst}
        />
      ) : (
        <div className="body">
          <MethodCards
            methods={value.methods}
            picked={picked}
            onPick={setPicked}
            onCompare={() => setPair([picked, partner(picked, value.methods.length)])}
            more={value.more}
          />
          {method && (
            <Walkthrough
              key={picked}
              kind={value.kind}
              method={method}
              mode={mode}
              onMode={onMode}
              tryFirst={tryFirst}
              onTryFirst={onTryFirst}
            />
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

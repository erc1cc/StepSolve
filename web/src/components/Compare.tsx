import { useState } from "react";
import type { Method } from "../api";
import { lengths, sharedLines } from "../compare";
import { Prose, Tex } from "../Math";
import { plural } from "../methods";

type Props = {
  methods: Method[];
  pair: [number, number];
  onPair: (pair: [number, number]) => void;
  /** Go back to the walkthrough, with this method. */
  onWalk: (i: number) => void;
  onClose: () => void;
  tryFirst: boolean;
};

/** Two methods side by side, every step of each, with the lines they share marked. */
export function Compare({ methods, pair, onPair, onWalk, onClose, tryFirst }: Props) {
  // "Try it first" holds here too: the rules show, the results wait to be asked for.
  const [asked, setAsked] = useState(false);
  const hidden = tryFirst && !asked;
  const [a, b] = [methods[pair[0]], methods[pair[1]]];
  if (!a || !b) return null;

  function pick(side: 0 | 1, i: number) {
    // Picking the method on the other side swaps the two.
    const other = pair[1 - side] === i ? pair[side] : pair[1 - side]!;
    onPair(side === 0 ? [i, other!] : [other!, i]);
  }

  const sides = [
    { index: pair[0], method: a, shared: sharedLines(a, b) },
    { index: pair[1], method: b, shared: sharedLines(b, a) },
  ] as const;
  return (
    <section className="compare" aria-label="Compare two methods">
      <header className="compare-bar">
        <p aria-live="polite">
          <Prose text={lengths(a, b)} /> {!hidden && <span className="muted">{sharedNote(sides[0].shared.size)}</span>}
        </p>
        {hidden && (
          <button type="button" className="link-btn mono" onClick={() => setAsked(true)}>
            Show the results
          </button>
        )}
        <button type="button" className="btn btn-quiet" onClick={onClose}>
          Back to one method
        </button>
      </header>
      <div className="compare-sides">
        {sides.map(({ index, method, shared }, side) => (
          <article key={side} aria-label={method.name}>
            <select
              aria-label={side === 0 ? "First method" : "Second method"}
              value={index}
              onChange={(e) => pick(side as 0 | 1, Number(e.target.value))}
            >
              {methods.map((m, i) => (
                <option key={m.id + i} value={i}>
                  {plain(m.name)}
                </option>
              ))}
            </select>
            <p className="method-when">
              <Prose text={method.when} />
            </p>
            <p className="method-meta">
              <span className="mono">{plural(method.step_count, "step")}</span>
              {method.verified && <span className="badge badge-ok mono">✓ Verified</span>}
              {method.origin === "ai" && <span className="badge badge-ai mono">Suggested by AI</span>}
            </p>
            <ol className="steps">
              {method.steps.map((s, i) => {
                const result = s.latex ?? s.note;
                return (
                  <li key={i} className="step">
                    <span className="mono idx">{i + 1}</span>
                    <div className="step-body">
                      <div className="step-head">
                        <span className="rule">
                          <Prose text={s.rule} />
                        </span>
                        {!hidden && shared.has(i) && <span className="badge mono">In both</span>}
                      </div>
                      <p className="why">
                        <Prose text={s.why} />
                      </p>
                      {result && !hidden && (
                        <div className="state">
                          <Tex latex={result} display />
                        </div>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
            <button type="button" className="btn btn-quiet" onClick={() => onWalk(index)}>
              Walk through this one
            </button>
          </article>
        ))}
      </div>
    </section>
  );
}

function sharedNote(n: number): string {
  return n === 0 ? "They share no lines on the way to the answer." : `They share ${plural(n, "line")} on the way to the answer.`;
}

/** A menu can only show plain text, so a name's math loses its dollar signs. */
function plain(name: string): string {
  return name.replace(/\$/g, "");
}

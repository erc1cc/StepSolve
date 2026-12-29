import { useRef, type KeyboardEvent } from "react";
import type { Method } from "../api";
import { Prose } from "../Math";
import { checksOf, fewestSteps, plural } from "../methods";

type Props = {
  methods: Method[];
  picked: number;
  onPick: (i: number) => void;
  onCompare: () => void;
  /** AI methods: "pending" while they are being written and checked. */
  more?: "pending" | "done" | "off";
};

/**
 * One card per verified method: the technique, when it fits, how long it is and what
 * checked it. ↑ and ↓ move between cards (one tab stop for the whole list).
 */
export function MethodCards({ methods, picked, onPick, onCompare, more }: Props) {
  const fewest = fewestSteps(methods);
  const cards = useRef<(HTMLButtonElement | null)[]>([]);

  function onKeyDown(e: KeyboardEvent) {
    const step = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (picked + step + methods.length) % methods.length;
    onPick(next);
    cards.current[next]?.focus();
  }

  return (
    <nav className="methods" aria-label="Methods">
      <div className="methods-top">
        <p className="eyebrow">{plural(methods.length, "method")}</p>
        {methods.length > 1 && (
          <button type="button" className="link-btn mono" onClick={onCompare}>
            Compare two
          </button>
        )}
      </div>
      <div className="method-list" onKeyDown={onKeyDown}>
        {methods.map((m, i) => {
          const checks = checksOf(m);
          return (
            <button
              key={m.id + i}
              ref={(el) => {
                cards.current[i] = el;
              }}
              type="button"
              className="method"
              aria-current={i === picked}
              tabIndex={i === picked ? 0 : -1}
              onClick={() => onPick(i)}
            >
              <span className="method-top">
                <span className="mono idx">{String(i + 1).padStart(2, "0")}</span>
                <span className="method-name">
                  <Prose text={m.name} />
                </span>
              </span>
              <span className="method-when">
                <Prose text={m.when} />
              </span>
              <span className="method-meta">
                <span className="mono">{plural(m.step_count, "step")}</span>
                {m.verified && (
                  <span className="badge badge-ok mono" title={checks.length ? `Every step ${checks.join(", ")}` : undefined}>
                    ✓ Verified
                  </span>
                )}
                {fewest.has(i) && <span className="badge mono">Fewest steps</span>}
                {m.origin === "ai" && (
                  <span className="badge badge-ai mono" title="Proposed by an AI model, then checked step by step by SymPy">
                    Suggested by AI
                  </span>
                )}
              </span>
            </button>
          );
        })}
      </div>
      <p className="more-note" aria-live="polite">
        {more === "pending" && (
          <span className="more-pending">
            <span className="dot" aria-hidden="true" /> Finding more methods…
          </span>
        )}
        {more === "off" && <span className="muted">AI suggestions are paused for the rest of the month.</span>}
      </p>
    </nav>
  );
}

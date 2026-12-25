import { Tex } from "../Math";
import { PALETTE } from "../palette";

/** Buttons that drop a template into the input, cursor in its first empty slot. */
export function Palette({ onInsert }: { onInsert: (latex: string) => void }) {
  return (
    <div className="palette" role="toolbar" aria-label="Insert math">
      {PALETTE.map((group) => (
        <div key={group.name} className="palette-group" role="group" aria-label={group.name}>
          <span className="eyebrow">{group.name}</span>
          <div className="palette-keys">
            {group.items.map((t) => (
              <button
                key={t.name}
                type="button"
                className={t.tall ? "key key-tall" : "key"}
                title={t.name}
                aria-label={t.name}
                // Keep the input's cursor where it is: the template goes there.
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => onInsert(t.insert)}
              >
                <span aria-hidden="true">
                  <Tex latex={t.face} />
                </span>
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

import { MathfieldElement } from "mathlive";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";

// Fonts come from mathlive/fonts.css (bundled by Vite); no key-click sounds.
MathfieldElement.fontsDirectory = null;
MathfieldElement.soundsDirectory = null;

export type MathInputHandle = {
  /** Returns the value as the field writes it, which can differ in spacing and spelling. */
  setValue: (latex: string) => string;
  /** Insert a template at the cursor; `#?` marks its empty slots, the first gets the cursor. */
  insert: (template: string) => void;
  focus: () => void;
};

type Props = { onChange: (latex: string) => void; onSubmit: () => void };

/** A MathLive field: type `int`, `sqrt`, `/`, `^` and it formats as you go, like Desmos. */
export const MathInput = forwardRef<MathInputHandle, Props>(function MathInput({ onChange, onSubmit }, ref) {
  const host = useRef<HTMLDivElement>(null);
  const field = useRef<MathfieldElement | null>(null);
  const handlers = useRef({ onChange, onSubmit });
  handlers.current = { onChange, onSubmit };

  useEffect(() => {
    const mf = new MathfieldElement();
    mf.className = "field";
    mf.smartFence = true;
    mf.mathVirtualKeyboardPolicy = "manual";
    mf.setAttribute("aria-label", "Math problem");
    mf.addEventListener("input", () => handlers.current.onChange(mf.getValue("latex-unstyled")));
    mf.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        handlers.current.onSubmit();
      }
    });
    host.current?.appendChild(mf);
    // Options that read the current value need a mounted field. MathLive's own `int` adds
    // empty bounds and puts the cursor in the lower one, so the integrand lands there; a
    // bare ∫ reads naturally, and _ and ^ after it add bounds.
    mf.inlineShortcuts = { ...mf.inlineShortcuts, int: "\\int" };
    field.current = mf;
    requestAnimationFrame(() => mf.focus());
    return () => {
      mf.remove();
      field.current = null;
    };
  }, []);

  useImperativeHandle(ref, () => ({
    setValue: (latex: string) => {
      const mf = field.current;
      if (!mf) return latex;
      mf.setValue(latex, { silenceNotifications: true });
      const value = mf.getValue("latex-unstyled");
      handlers.current.onChange(value);
      mf.focus();
      return value;
    },
    insert: (template: string) => {
      const mf = field.current;
      if (!mf) return;
      mf.focus();
      mf.insert(template, { selectionMode: "placeholder", format: "latex" });
      handlers.current.onChange(mf.getValue("latex-unstyled"));
    },
    focus: () => field.current?.focus(),
  }));

  return <div ref={host} className="field-host" />;
});

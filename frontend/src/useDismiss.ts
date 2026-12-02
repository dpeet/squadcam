import { useEffect, useRef } from "react";

/** Close the delete confirm on an outside mousedown or Escape.
 *
 * Escape is handled in the CAPTURE phase and `stopPropagation()`d so this
 * listener runs before Base UI's popup `onKeyDown` and its document-bubble
 * dismissal. That is what keeps one Escape from also closing the clip dialog.
 * No window-level Escape handler remains.
 *
 * `ref` wraps the trigger *and* the panel, so clicking the trigger to toggle
 * the popover shut isn't also read as an outside click. `onDismiss` is read
 * through a ref, so an inline arrow at the call site doesn't re-register the
 * listeners on every render.
 */
export function useDismissOnOutsideOrEscape(
  ref: { readonly current: HTMLElement | null },
  active: boolean,
  onDismiss: () => void,
) {
  const dismissRef = useRef(onDismiss);
  dismissRef.current = onDismiss;

  useEffect(() => {
    if (!active) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) dismissRef.current();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      dismissRef.current();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [active, ref]);
}

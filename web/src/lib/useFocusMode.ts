import { useEffect } from "react";

/** Hides the mobile tab bar while a session is running so the action dock owns the bottom edge. */
export function useFocusMode(on = true) {
  useEffect(() => {
    if (!on) return;
    document.body.classList.add("focus-mode");
    return () => document.body.classList.remove("focus-mode");
  }, [on]);
}

/** Global key handler that ignores typing in inputs. */
export function useKeys(handler: (e: KeyboardEvent) => void, deps: unknown[]) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, textarea, select, [contenteditable]") || e.metaKey || e.altKey) return;
      handler(e);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}

import { useSyncExternalStore } from "react";

/** Theme preference: follow the OS, or force light/dark. Stored per browser. */
export type ThemePref = "system" | "light" | "dark";
const KEY = "ev-theme";
const BG = { light: "#f6f6f8", dark: "#0c0c10" } as const;
const media = () => window.matchMedia("(prefers-color-scheme: dark)");

export function readPref(): ThemePref {
  const v = localStorage.getItem(KEY);
  return v === "light" || v === "dark" ? v : "system";
}

/** Resolve the preference and write it to <html data-theme> + the browser chrome colour. */
export function applyTheme(pref: ThemePref = readPref()) {
  const resolved = pref === "system" ? (media().matches ? "dark" : "light") : pref;
  document.documentElement.dataset.theme = resolved;
  document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]').forEach((m) => {
    m.content = BG[resolved];
    m.removeAttribute("media");
  });
  return resolved;
}

const listeners = new Set<() => void>();
let current: ThemePref = typeof window === "undefined" ? "system" : readPref();

function setPref(p: ThemePref) {
  if (p === "system") localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, p);
  current = p;
  applyTheme(p);
  listeners.forEach((l) => l());
}

function subscribe(l: () => void) {
  listeners.add(l);
  return () => listeners.delete(l);
}

// Follow OS changes while the preference is "system".
if (typeof window !== "undefined") {
  media().addEventListener("change", () => current === "system" && applyTheme("system"));
  applyTheme(current);
}

export function useTheme() {
  const pref = useSyncExternalStore(subscribe, () => current);
  return { pref, setPref };
}

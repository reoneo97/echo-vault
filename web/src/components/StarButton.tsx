import { Star } from "lucide-react";

/** Toggle for the "important" tag. `kbd` shows the shortcut in the tooltip. */
export function StarButton({ on, onToggle, kbd, size = 17 }: { on: boolean; onToggle: () => void; kbd?: string; size?: number }) {
  const label = on ? "Unstar (remove from Important)" : "Star as important";
  return (
    <button type="button" className={`btn btn-ghost btn-icon star-btn${on ? " on" : ""}`} aria-pressed={on}
      aria-label={label} title={kbd ? `${label} (${kbd})` : label}
      onClick={(e) => { e.stopPropagation(); onToggle(); }}>
      <Star size={size} fill={on ? "currentColor" : "none"} />
    </button>
  );
}

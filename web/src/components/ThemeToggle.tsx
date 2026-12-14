import { Monitor, Moon, Sun } from "lucide-react";
import { useTheme, type ThemePref } from "../lib/theme";

const OPTIONS: { value: ThemePref; label: string; Icon: typeof Sun }[] = [
  { value: "light", label: "Light", Icon: Sun },
  { value: "dark", label: "Dark", Icon: Moon },
  { value: "system", label: "System", Icon: Monitor },
];

/** Three-way switch for the sidebar. */
export function ThemeSwitch() {
  const { pref, setPref } = useTheme();
  return (
    <div className="theme-switch" role="radiogroup" aria-label="Theme">
      {OPTIONS.map(({ value, label, Icon }) => (
        <button key={value} role="radio" aria-checked={pref === value} title={label}
          className={pref === value ? "on" : ""} onClick={() => setPref(value)}>
          <Icon size={14} /> <span>{label}</span>
        </button>
      ))}
    </div>
  );
}

/** Single icon button for the mobile top bar: cycles light → dark → system. */
export function ThemeButton() {
  const { pref, setPref } = useTheme();
  const i = OPTIONS.findIndex((o) => o.value === pref);
  const { Icon, label } = OPTIONS[i];
  const next = OPTIONS[(i + 1) % OPTIONS.length];
  return (
    <button className="icon-btn" onClick={() => setPref(next.value)} aria-label={`Theme: ${label}. Switch to ${next.label}`}>
      <Icon size={18} />
    </button>
  );
}

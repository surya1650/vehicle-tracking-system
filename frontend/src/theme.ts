import { useEffect, useState } from "react";

const KEY = "color-scheme";
const system = window.matchMedia("(prefers-color-scheme: dark)");
const meta = () => document.querySelector<HTMLMetaElement>('meta[name="color-scheme"]')!;

function isDark() {
  const scheme = meta().content;
  return scheme === "dark" || (scheme !== "light" && system.matches);
}

export function useTheme() {
  const [dark, setDark] = useState(isDark);
  useEffect(() => {
    const sync = () => setDark(isDark());
    const stored = (event: StorageEvent) => {
      if (event.key !== KEY && event.key !== null) return;
      meta().content = event.newValue ?? "light dark";
      sync();
    };
    system.addEventListener("change", sync);
    window.addEventListener("storage", stored);
    return () => {
      system.removeEventListener("change", sync);
      window.removeEventListener("storage", stored);
    };
  }, []);
  function toggle() {
    const target = dark ? "light" : "dark";
    // Returning to the system scheme clears the override, so later system changes still apply.
    const override = (target === "dark") === system.matches ? null : target;
    meta().content = override ?? "light dark";
    try {
      if (override) localStorage.setItem(KEY, override); else localStorage.removeItem(KEY);
    } catch { /* The choice lasts until reload when storage is blocked. */ }
    setDark(isDark());
  }
  return { dark, toggle };
}

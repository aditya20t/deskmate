import { useEffect, useState } from "react";

/** The learner's choice; with none saved, the page follows the system's appearance. */
const KEY = "study-app:theme";
const SYSTEM_DARK = "(prefers-color-scheme: dark)";

type Mode = "light" | "dark";

function systemMode(): Mode {
  return window.matchMedia(SYSTEM_DARK).matches ? "dark" : "light";
}

function savedMode(): Mode | null {
  try {
    const saved = localStorage.getItem(KEY);
    return saved === "light" || saved === "dark" ? saved : null;
  } catch {
    return null; // storage can be blocked; then the page simply follows the system
  }
}

function save(mode: Mode | null): void {
  try {
    if (mode) localStorage.setItem(KEY, mode);
    else localStorage.removeItem(KEY);
  } catch {
    // Not saved, but the page still switches for now.
  }
}

/**
 * One button: switch to the other mode. Switching back to the system's own mode drops the
 * choice, so the page follows the system again, as it did before anything was picked.
 * index.html applies a saved choice before the page draws, so it never flashes the other mode.
 */
export function ThemeToggle() {
  const [system, setSystem] = useState(systemMode);
  const [saved, setSaved] = useState(savedMode);

  useEffect(() => {
    const query = window.matchMedia(SYSTEM_DARK);
    const follow = () => {
      setSystem(systemMode());
    };
    const sync = (event: StorageEvent) => {
      if (event.key === KEY || event.key === null) setSaved(savedMode()); // another tab chose
    };
    query.addEventListener("change", follow);
    window.addEventListener("storage", sync);
    return () => {
      query.removeEventListener("change", follow);
      window.removeEventListener("storage", sync);
    };
  }, []);

  useEffect(() => {
    if (saved) document.documentElement.dataset.theme = saved;
    else delete document.documentElement.dataset.theme;
  }, [saved]);

  const shown = saved ?? system;
  const next: Mode = shown === "dark" ? "light" : "dark";
  const label = `Switch to ${next} mode`;
  return (
    <button
      type="button"
      className="quiet theme-toggle"
      aria-label={label}
      title={label}
      onClick={() => {
        const choice = next === system ? null : next;
        save(choice);
        setSaved(choice);
      }}
    >
      {shown === "dark" ? <SunIcon /> : <MoonIcon />}
    </button>
  );
}

function MoonIcon() {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
      <path
        d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5Z"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function SunIcon() {
  return (
    <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
      <circle cx="12" cy="12" r="4" fill="none" stroke="currentColor" strokeWidth="1.8" />
      <path
        d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
      />
    </svg>
  );
}

import { useCallback, useState } from "react";

export type Language = "en" | "ta";

const LANGUAGE_KEY = "maatram.language";

function readInitialLanguage(): Language {
  try {
    const stored = window.localStorage.getItem(LANGUAGE_KEY);
    if (stored === "en" || stored === "ta") return stored;
  } catch {
    /* storage unavailable: fall back to the browser language */
  }
  const browser =
    typeof navigator !== "undefined" ? (navigator.language ?? "").toLowerCase() : "";
  return browser.startsWith("ta") ? "ta" : "en";
}

/**
 * Notification language preference: English by default (Tamil when the
 * browser asks for it). The explicit choice is kept in localStorage.
 */
export function useLanguage(): readonly [Language, (next: Language) => void] {
  const [language, setLanguageState] = useState<Language>(readInitialLanguage);

  const setLanguage = useCallback((next: Language) => {
    setLanguageState(next);
    try {
      window.localStorage.setItem(LANGUAGE_KEY, next);
    } catch {
      /* storage unavailable: keep the choice for this session */
    }
  }, []);

  return [language, setLanguage] as const;
}

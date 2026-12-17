import { useSyncExternalStore } from "react";
import english from "./english.json";

const messages: Record<string, string> = english;
export type Locale = "en" | "pt-PT";
const key = "lpa_language";
export let locale: Locale = document.cookie.split("; ").includes(key + "=pt-PT")
  ? "pt-PT"
  : "en";

export function t(source: string) {
  return locale === "en" && Object.hasOwn(messages, source)
    ? messages[source]
    : source;
}

function updateDocument() {
  document.documentElement.lang = locale;
  document.title = "LPA · " + t("Painel de controlo");
}
updateDocument();

const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useLanguage() {
  return useSyncExternalStore(subscribe, () => locale);
}

export function LanguagePicker() {
  const language = useLanguage();
  return (
    <select
      className="language-picker"
      aria-label={t("Idioma")}
      value={language}
      onChange={(event) => {
        locale = event.target.value === "pt-PT" ? "pt-PT" : "en";
        document.cookie =
          key + "=" + locale + "; Path=/; Max-Age=31536000; SameSite=Strict";
        updateDocument();
        listeners.forEach((listener) => listener());
      }}
    >
      <option value="en" lang="en">
        English
      </option>
      <option value="pt-PT" lang="pt-PT">
        Português (Portugal)
      </option>
    </select>
  );
}

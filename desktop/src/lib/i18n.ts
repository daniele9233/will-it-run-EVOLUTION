import { it } from "../locales/it";

export type Lang = "en" | "it";
export type LangSetting = "system" | Lang;


const CATALOGS: Record<Lang, Record<string, string>> = { en: {}, it };

export const LANGUAGES: { value: Lang; label: string }[] = [
  { value: "it", label: "Italiano" },
  { value: "en", label: "English" },
];

export function systemLang(): Lang {
  const tag = typeof navigator !== "undefined" ? (navigator.language ?? "") : "";
  return tag.toLowerCase().startsWith("it") ? "it" : "en";
}

export function resolveLang(setting: LangSetting | string | null | undefined): Lang {
  return setting === "en" || setting === "it" ? setting : systemLang();
}

// A language change stays in this preview's memory and keeps local files open.
let current: Lang = 'it';
export function getLang(): Lang { return current; }
export function setLang(lang: Lang) {
  current = lang;
  document.documentElement.lang = lang;
}

export function translate(lang: Lang, text: string, vars?: Record<string, string | number>): string {
  const template = CATALOGS[lang][text] ?? text;
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (match, name: string) => (name in vars ? String(vars[name]) : match));
}

export function t(text: string, vars?: Record<string, string | number>): string {
  return translate(current, text, vars);
}

/** True when the Italian catalog has this key (used by tests and for dynamic text). */
export function hasTranslation(lang: Lang, text: string): boolean {
  return lang === "en" || text in CATALOGS[lang];
}

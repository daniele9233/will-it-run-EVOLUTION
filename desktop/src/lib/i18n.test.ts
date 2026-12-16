import { describe, expect, it as test } from "vitest";

import { it as italian } from "../locales/it";
import { hasTranslation, resolveLang, translate } from "./i18n";
// Every source file as text, so the test sees the same t("...") calls the build ships.
const SOURCES = import.meta.glob<string>(["../**/*.ts", "../**/*.tsx", "!../**/*.test.ts", "!../locales/**"], { query: "?raw", import: "default", eager: true });
const CALL = /\bt\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')/g;

function keysInSource(): Set<string> {
  const keys = new Set<string>();
  for (const text of Object.values(SOURCES)) {
    for (const match of text.matchAll(CALL)) {
      const raw = match[1] ?? (match[2] ?? "").replace(/\\'/g, "'").replace(/"/g, '\\"');
      keys.add(JSON.parse(`"${raw}"`) as string);
    }
  }
  return keys;
}

const placeholders = (text: string) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("Italian catalog", () => {
  const keys = keysInSource();

  test("covers every string the interface shows", () => {
    expect(keys.size).toBeGreaterThan(0);
    expect(keys.size).toBe(Object.keys(italian).length);
    const missing = [...keys].filter((key) => !(key in italian));
    expect(missing).toEqual([]);
  });

  test("keeps every placeholder", () => {
    const broken = Object.entries(italian).filter(([key, value]) => placeholders(key).join() !== placeholders(value).join());
    expect(broken).toEqual([]);
  });

  test("has no empty translation", () => {
    expect(Object.entries(italian).filter(([, value]) => !value.trim())).toEqual([]);
  });
});


describe("preview language", () => {
  test("uses each locale and falls back on missing keys", () => {
    expect(translate("it", "Images")).toBe("Immagini");
    expect(translate("en", "Images")).toBe("Images");
    expect(translate("it", "untranslated")).toBe("untranslated");
    expect(hasTranslation("it", "Images")).toBe(true);
    expect(resolveLang("it")).toBe("it");
  });
});

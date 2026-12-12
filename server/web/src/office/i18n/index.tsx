// The Office area's three languages. Each screen has its own strings file per language, <screen>.<lang>.json,
// so packages that add screens never edit a shared file (plan R4.4). English is the fallback for a missing key.
import { createContext, Fragment, useCallback, useContext, type ReactNode } from "react";
import type { Lang } from "../contract.gen.ts";

export type { Lang };
export const LANGS: readonly Lang[] = ["en", "fa", "ar"];

/** Each language's name in itself, for the language switch. */
export const LANG_NAMES: Record<Lang, string> = { en: "English", fa: "فارسی", ar: "العربية" };

export const dirOf = (lang: Lang): "rtl" | "ltr" => (lang === "en" ? "ltr" : "rtl");

/**
 * The locale used for numbers and dates, with the digits each language reads: Latin for English, Persian
 * (extended Arabic-Indic, ۰-۹) for Persian, Arabic-Indic (٠-٩) for Arabic.
 */
export const LOCALES: Record<Lang, string> = { en: "en-GB-u-nu-latn", fa: "fa-IR-u-nu-arabext", ar: "ar-u-nu-arab" };

export const isLang = (v: unknown): v is Lang => v === "en" || v === "fa" || v === "ar";

type Strings = Record<string, string>;
const files = import.meta.glob<Strings>("./*.json", { eager: true, import: "default" });
const table = new Map<string, Strings>();
for (const [path, strings] of Object.entries(files)) {
  const m = /\.\/([a-z0-9_-]+)\.(en|fa|ar)\.json$/.exec(path);
  if (m) table.set(`${m[1]}.${m[2]}`, strings);
}

/** Every screen that has a strings file, and its strings per language (for the key-parity test). */
export function catalogue(): Map<string, Partial<Record<Lang, Strings>>> {
  const out = new Map<string, Partial<Record<Lang, Strings>>>();
  for (const [k, v] of table) {
    const [screen, lang] = k.split(".") as [string, Lang];
    out.set(screen, { ...out.get(screen), [lang]: v });
  }
  return out;
}

/** The template for a key, in the language or else English; undefined when neither has it. */
export function lookup(screen: string, lang: Lang, key: string): string | undefined {
  return table.get(`${screen}.${lang}`)?.[key] ?? table.get(`${screen}.en`)?.[key];
}

export type Params = Record<string, string | number>;

/** Plain-text translation with {name} parameters. A missing key shows the key itself (visible, never blank). */
export function translate(screen: string, lang: Lang, key: string, params?: Params): string {
  const tpl = lookup(screen, lang, key) ?? key;
  return params ? tpl.replace(/\{([a-zA-Z0-9_]+)\}/g, (all, k: string) => (k in params ? String(params[k]) : all)) : tpl;
}

/**
 * A template with React nodes for parameters: each one is isolated in its own <bdi> so a Latin code, a number
 * or a header name in another script never reorders the sentence around it.
 */
export function interpolate(tpl: string, params: Record<string, ReactNode>): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of tpl.matchAll(/\{([a-zA-Z0-9_]+)\}/g)) {
    const at = m.index ?? 0;
    if (at > last) out.push(tpl.slice(last, at));
    const k = m[1]!;
    out.push(
      k in params ? (
        <bdi key={`${k}@${at}`} dir="auto" data-param={k}>
          {params[k]}
        </bdi>
      ) : (
        <Fragment key={`${k}@${at}`}>{m[0]}</Fragment>
      ),
    );
    last = at + m[0].length;
  }
  if (last < tpl.length) out.push(tpl.slice(last));
  return out;
}

export interface LangState {
  lang: Lang;
  setLang: (l: Lang) => void;
}

export const LangContext = createContext<LangState>({ lang: "en", setLang: () => {} });

export const useLang = () => useContext(LangContext);

/** `t(key, params)` for one screen's strings in the current language. */
export function useT(screen: string): (key: string, params?: Params) => string {
  const { lang } = useLang();
  return useCallback((key: string, params?: Params) => translate(screen, lang, key, params), [screen, lang]);
}

const STORE = "forge.office.lang";

/** The language picked on this device, if any. */
export function storedLang(): Lang | null {
  try {
    const v = localStorage.getItem(STORE);
    return isLang(v) ? v : null;
  } catch {
    return null;
  }
}

export function storeLang(l: Lang) {
  try {
    localStorage.setItem(STORE, l);
  } catch {
    /* private mode: the choice lasts for this page only */
  }
}

/** First guess before anyone has signed in: this device's choice, else the browser's language, else English. */
export function initialLang(): Lang {
  const s = storedLang();
  if (s) return s;
  const nav = (typeof navigator !== "undefined" ? navigator.language : "en").slice(0, 2).toLowerCase();
  return isLang(nav) ? nav : "en";
}

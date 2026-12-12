import { LANG_NAMES, LANGS, useLang, useT } from "../i18n/index.tsx";

/** English, Persian, Arabic: each name in its own language. Switching mirrors only the Office area. */
export function LanguageSwitch() {
  const { lang, setLang } = useLang();
  const t = useT("shell");
  return (
    <div className="seg o-lang" role="radiogroup" aria-label={t("language")}>
      {LANGS.map((l) => (
        <button key={l} type="button" role="radio" lang={l} dir="auto" aria-checked={lang === l} className={lang === l ? "on" : ""} onClick={() => setLang(l)}>
          {LANG_NAMES[l]}
        </button>
      ))}
    </div>
  );
}

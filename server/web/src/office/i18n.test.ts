// Every Office strings file exists in English, Persian and Arabic with the same keys and the same parameters,
// and every screen in the navigation has its own file.
import { describe, expect, it } from "vitest";
import { DESK_SCREENS } from "./OfficeApp.tsx";
import { catalogue, dirOf, LANGS, translate } from "./i18n/index.tsx";

const params = (s: string) => [...s.matchAll(/\{([a-zA-Z0-9_]+)\}/g)].map((m) => m[1]).sort();

describe("Office strings", () => {
  const cat = catalogue();

  it("has a strings file per screen, including every navigation entry, sign-in and the shared components", () => {
    for (const s of [...DESK_SCREENS, "admin", "shell", "signin", "password", "components", "rules"]) expect(cat.has(s), s).toBe(true);
  });

  it("gives every key in all three languages, with the same parameters and no empty text", () => {
    for (const [screen, langs] of cat) {
      const en = langs.en!;
      expect(en, `${screen}.en.json`).toBeDefined();
      for (const lang of LANGS) {
        const t = langs[lang];
        expect(t, `${screen}.${lang}.json`).toBeDefined();
        expect(Object.keys(t!).sort(), `${screen}.${lang}.json keys`).toEqual(Object.keys(en).sort());
        for (const [k, v] of Object.entries(t!)) {
          expect(v.trim(), `${screen}.${lang}: ${k}`).not.toBe("");
          expect(params(v), `${screen}.${lang}: ${k} parameters`).toEqual(params(en[k]!));
        }
      }
    }
  });

  it("writes Persian and Arabic text in their own scripts, not in English", () => {
    for (const [screen, langs] of cat) {
      for (const lang of ["fa", "ar"] as const) {
        for (const [k, v] of Object.entries(langs[lang]!)) {
          const letters = v.replace(/\{[a-z_]+\}/gi, "").replace(/Forge Office|Forge/g, "");
          if (!/\p{L}/u.test(letters)) continue;
          expect(/\p{Script=Arabic}/u.test(letters), `${screen}.${lang}: ${k}`).toBe(true);
        }
      }
    }
  });

  it("maps languages to directions and falls back to English, then to the key", () => {
    expect(LANGS.map(dirOf)).toEqual(["ltr", "rtl", "rtl"]);
    expect(translate("signin", "fa", "wait.seconds", { n: "۹۰" })).toBe("۹۰ ثانیه");
    expect(translate("shell", "ar", "no.such.key")).toBe("no.such.key");
  });
});

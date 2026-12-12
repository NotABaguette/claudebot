// Shared Office components on the contract's own examples: Amount, DateValue, RuleSentence, and a
// mixed-direction row (Persian text with Latin codes and numbers) that stays isolated in both directions.
import { afterEach, describe, expect, it } from "vitest";
import type { Amount as AmountDoc, DateValue as DateDoc } from "./contract.gen.ts";
import { Amount, formatAmount, shiftDecimal } from "./components/Amount.tsx";
import { DateValue, formatDate } from "./components/DateValue.tsx";
import { RuleSentence, type RuleLike } from "./components/RuleSentence.tsx";
import { Code, ListRow, Text } from "./components/text.tsx";
import { dirOf, LangContext, type Lang } from "./i18n/index.tsx";
import { example, render, unmount } from "./test/harness.tsx";
import type { ReactNode } from "react";

afterEach(unmount);

function inLang(lang: Lang, ui: ReactNode) {
  return render(
    <LangContext.Provider value={{ lang, setLang: () => {} }}>
      <div data-office-root="" dir={dirOf(lang)} lang={lang}>
        {ui}
      </div>
    </LangContext.Provider>,
  );
}

const PERSIAN_DIGITS = /[۰-۹]/;
const ARABIC_DIGITS = /[٠-٩]/;
const LATIN_DIGITS = /[0-9]/;
/** Intl puts a no-break space between currency and number. */
const nbsp = (s: string | null) => s?.replace(/\u00a0/g, " ");

describe("Amount", () => {
  it("shows the contract's Toman example in Persian digits, exactly, with what was written beside it", async () => {
    const doc = example<AmountDoc>("values", "Amount.toman_persian_digits");
    const el = await inLang("fa", <Amount amount={doc} toman />);
    const shown = el.querySelector(".o-amount > bdi")!.textContent!;
    expect(shown).toBe("۴٬۸۵۰٬۰۰۰ تومان");
    expect(shown).not.toMatch(LATIN_DIGITS);
    expect(el.querySelector(".o-amount")!.getAttribute("data-value")).toBe("48500000");
    // As written and as parsed: equal here, so the raw text is not repeated.
    expect(el.querySelector(".o-raw")).toBeNull();
  });

  it("formats in Rial with the currency, in each language's digits", () => {
    expect(formatAmount("48500000", "fa", { currency: "IRR" })).toMatch(PERSIAN_DIGITS);
    expect(formatAmount("48500000", "ar", { currency: "IRR" })).toMatch(ARABIC_DIGITS);
    expect(nbsp(formatAmount("48500000", "en", { currency: "IRR" }))).toBe("IRR 48,500,000");
    expect(nbsp(formatAmount("4250.5", "en", { currency: "AED" }))).toBe("AED 4,250.50");
  });

  it("never rounds through a float, at any size", () => {
    expect(formatAmount("12345678901234567890.123456", "en")).toBe("12,345,678,901,234,567,890.123456");
    expect(nbsp(formatAmount("0.1", "en", { currency: "IRR" }))).toBe("IRR 0.1");
    expect(shiftDecimal("4250.00", -1)).toBe("425.00");
    expect(shiftDecimal("48500005", -1)).toBe("4850000.5");
    expect(shiftDecimal("5", -2)).toBe("0.05");
    expect(shiftDecimal("-0.5", 1)).toBe("-5");
    expect(shiftDecimal("12.5", 3)).toBe("12500");
  });

  it("shows text it cannot read as a number as written, flagged, never as zero", async () => {
    const el = await inLang("en", <Amount amount={{ raw: "چهل و هشت میلیون", value: null, flags: [] }} />);
    expect(el.textContent).toContain("چهل و هشت میلیون");
    expect(el.textContent).toContain("not read as a number");
    expect(el.querySelector(".o-amount bdi")!.getAttribute("dir")).toBe("auto");
    expect(formatAmount("1,000", "en")).toBeNull();
  });
});

describe("DateValue", () => {
  it("shows the contract's Jalali example in its source calendar and in ISO Gregorian", async () => {
    const doc = example<DateDoc>("values", "DateValue.jalali");
    const el = await inLang("fa", <DateValue value={doc} />);
    expect(el.querySelector("time bdi")!.textContent).toBe("۲۳ اسفند ۱۴۰۴");
    expect(el.querySelector("time")!.getAttribute("datetime")).toBe("2026-03-14");
    expect(el.querySelector(".o-iso")!.textContent).toBe("2026-03-14");
    expect(el.querySelector(".o-date")!.getAttribute("data-calendar")).toBe("jalali");
  });

  it("formats Gregorian, Jalali and Hijri (Umm al-Qura) through Intl calendars, without a time-zone shift", () => {
    expect(formatDate("2026-03-14", "en", "gregorian")).toBe("14 March 2026");
    expect(formatDate("2026-03-14", "en", "jalali")).toContain("1404");
    expect(formatDate("2026-03-14", "ar", "hijri")).toMatch(/١٤٤٧/);
    expect(formatDate("2026-03-14", "fa", "jalali")).toBe("۲۳ اسفند ۱۴۰۴");
    expect(formatDate("not a date", "en", "gregorian")).toBeNull();
  });

  it("uses the reader's calendar when the data names none: Jalali in Persian, Gregorian in English", async () => {
    let el = await inLang("fa", <DateValue iso="2026-03-14" />);
    expect(el.querySelector(".o-date")!.getAttribute("data-calendar")).toBe("jalali");
    el = await inLang("en", <DateValue iso="2026-03-14" calendar="hijri" />);
    expect(el.querySelector(".o-date")!.getAttribute("data-calendar")).toBe("hijri");
  });

  it("shows a date whose calendar could not be decided as written, flagged, never guessed", async () => {
    const doc = example<DateDoc>("values", "DateValue.ambiguous_calendar");
    const el = await inLang("en", <DateValue value={doc} />);
    expect(el.textContent).toContain("1404/12/23");
    expect(el.textContent).toContain("calendar unclear");
    expect(el.querySelector("time")).toBeNull();
  });
});

describe("RuleSentence", () => {
  const rule = (name: string) => example<RuleLike>("rule", name);

  it("says a rule in the reader's language with the workbook's own header names, each isolated", async () => {
    const el = await inLang("fa", <RuleSentence rule={rule("Rule.referential_match_key")} />);
    const s = el.querySelector(".o-rule")!;
    expect(s.textContent).toBe("هر Supplier code در Suppliers وجود دارد");
    const params = Array.from(s.querySelectorAll("bdi[data-param]"));
    expect(params.map((p) => [p.getAttribute("data-param"), p.textContent, p.getAttribute("dir")])).toEqual([
      ["column", "Supplier code", "auto"],
      ["target", "Suppliers", "auto"],
    ]);
  });

  it("renders every example rule in all three languages without a raw key", async () => {
    for (const name of ["Rule.cross_equality_cross_workbook", "Rule.referential_match_key", "Rule.required_when", "Rule.row_arithmetic", "Rule.status_transition"])
      for (const lang of ["en", "fa", "ar"] as const) {
        const el = await inLang(lang, <RuleSentence rule={rule(name)} />);
        expect(el.querySelector(".o-rule.raw"), `${name} ${lang}`).toBeNull();
        expect(el.textContent).not.toMatch(/\{[a-z_]+\}/);
      }
  });

  it("falls back to the rule's own text, then to its key and parameters as data", async () => {
    let el = await inLang("ar", <RuleSentence rule={{ template: { key: "rule.unique", params: {} }, text: { en: "Invoice no. is unique", fa: "شماره فاکتور یکتاست" } }} />);
    expect(el.textContent).toBe("Invoice no. is unique");
    el = await inLang("fa", <RuleSentence rule={{ template: { key: "rule.unique", params: { column: "Invoice no." } }, text: { en: "x", fa: "شماره فاکتور یکتاست" } }} />);
    expect(el.textContent).toBe("شماره فاکتور یکتاست");
    el = await inLang("en", <RuleSentence rule={{ kind: "unique", template: { key: "rule.unique", params: { column: "Invoice no." } } }} />);
    expect(el.querySelector(".o-rule.raw")!.textContent).toBe("rule.unique column: Invoice no.");
  });
});

describe("a mixed-direction row", () => {
  it("keeps Persian text, a Latin code and numbers each isolated, in a right-to-left layout", async () => {
    const el = await inLang(
      "fa",
      <div role="list">
        <ListRow
          title={<Text>سفارش خرید برای تأمین‌کننده ACME</Text>}
          meta={[<Code>PO-1042</Code>, <Amount value="48500000" currency="IRR" toman />, <DateValue iso="2026-03-14" compact />, <Text>ردیف 390</Text>]}
        />
      </div>,
    );
    const row = el.querySelector(".o-row")!;
    expect(el.querySelector("[data-office-root]")!.getAttribute("dir")).toBe("rtl");
    // Persian text with a Latin word: its own direction from its first strong letter.
    const title = row.querySelector(".o-row-title > bdi")!;
    expect(title.getAttribute("dir")).toBe("auto");
    // The code is always left to right and isolated, so "PO-1042" never reverses into "1042-PO".
    const code = row.querySelector("bdi.o-code")!;
    expect(code.getAttribute("dir")).toBe("ltr");
    expect(code.textContent).toBe("PO-1042");
    // Every meta item sits in its own isolate: none can reorder its neighbours.
    const items = Array.from(row.querySelectorAll(".o-row-meta > *"));
    expect(items).toHaveLength(4);
    for (const i of items) expect(i.tagName).toBe("BDI");
    // Numbers in the reader's digits; the ISO form stays Latin and left to right on purpose.
    expect(row.querySelector(".o-amount > bdi")!.textContent).toBe("۴٬۸۵۰٬۰۰۰ تومان");
    expect(row.querySelector("time bdi")!.textContent).toMatch(PERSIAN_DIGITS);
    // Logical order is kept in the DOM: the browser lays it out, nothing is pre-reversed.
    expect(row.textContent).toBe("سفارش خرید برای تأمین‌کننده ACMEPO-1042۴٬۸۵۰٬۰۰۰ تومان۲۳ اسفند ۱۴۰۴ردیف 390");
  });

  it("reads the same row left to right in English with the Persian text still isolated", async () => {
    const el = await inLang("en", <ListRow title={<Text>سفارش خرید</Text>} meta={[<Code>PO-1042</Code>]} />);
    expect(el.querySelector("[data-office-root]")!.getAttribute("dir")).toBe("ltr");
    expect(el.querySelector(".o-row-title > bdi")!.getAttribute("dir")).toBe("auto");
  });
});

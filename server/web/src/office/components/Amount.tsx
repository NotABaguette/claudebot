// An amount in the reader's digits, exact to the stored decimal string (never through a float), with its
// currency. IRR can be shown in Toman (a display unit of 10 Rial, DESIGN.md section 6). When the amount came
// from a document, what was written is shown beside what was read.
import type { Amount as AmountValue, Currency, DecimalStr } from "../contract.gen.ts";
import { LOCALES, translate, useLang, type Lang } from "../i18n/index.tsx";

const DECIMAL = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/;

/** Move the decimal point of an exact decimal string; `by` < 0 divides by 10^-by. */
export function shiftDecimal(value: string, by: number): string {
  const neg = value.startsWith("-");
  const [int = "0", frac = ""] = (neg ? value.slice(1) : value).split(".");
  let digits = int + frac;
  let point = int.length + by;
  if (point <= 0) {
    digits = "0".repeat(1 - point) + digits;
    point = 1;
  }
  if (point > digits.length) digits = digits + "0".repeat(point - digits.length);
  const i = digits.slice(0, point).replace(/^0+(?=\d)/, "");
  // Zeros the shift added at the end are not precision anyone wrote: keep at least the digits written.
  let f = digits.slice(point);
  while (f.length > frac.length && f.endsWith("0")) f = f.slice(0, -1);
  const out = f ? `${i}.${f}` : i;
  return neg && /[1-9]/.test(out) ? `-${out}` : out;
}

function currencyDigits(currency: string): number {
  try {
    return new Intl.NumberFormat("en", { style: "currency", currency }).resolvedOptions().maximumFractionDigits ?? 2;
  } catch {
    return 2;
  }
}

/** The formatted amount, or null when `value` is not an exact decimal string. */
export function formatAmount(value: string, lang: Lang, opts: { currency?: Currency | null; toman?: boolean } = {}): string | null {
  if (!DECIMAL.test(value)) return null;
  const toman = !!opts.toman && opts.currency === "IRR";
  const v = toman ? shiftDecimal(value, -1) : value;
  const frac = v.split(".")[1]?.length ?? 0;
  // The StringNumericLiteral overload formats the decimal exactly, at any size.
  const exact = v as unknown as number;
  if (toman) {
    const n = new Intl.NumberFormat(LOCALES[lang], { minimumFractionDigits: frac, maximumFractionDigits: frac }).format(exact);
    return `${n} ${translate("components", lang, "amount.toman")}`;
  }
  if (opts.currency) {
    const digits = Math.max(frac, currencyDigits(opts.currency));
    try {
      return new Intl.NumberFormat(LOCALES[lang], { style: "currency", currency: opts.currency, minimumFractionDigits: digits, maximumFractionDigits: digits }).format(exact);
    } catch {
      /* an unknown code: show it after the number */
    }
    const n = new Intl.NumberFormat(LOCALES[lang], { minimumFractionDigits: frac, maximumFractionDigits: frac }).format(exact);
    return `${n} ${opts.currency}`;
  }
  return new Intl.NumberFormat(LOCALES[lang], { minimumFractionDigits: frac, maximumFractionDigits: frac }).format(exact);
}

export interface AmountProps {
  /** Exact decimal string with ASCII digits, in the currency's base unit (Rial for IRR). */
  value?: DecimalStr | null;
  currency?: Currency | null;
  /** Show IRR in Toman. */
  toman?: boolean;
  /** The text as written, shown beside the parsed value when it differs. */
  raw?: string | null;
  /** A parsed amount from the contract (N1): value, currency and raw are taken from it. */
  amount?: AmountValue;
}

export function Amount({ value, currency, toman, raw, amount }: AmountProps) {
  const { lang } = useLang();
  const v = amount ? amount.value : value;
  const cur = amount ? amount.currency : currency;
  const written = amount ? amount.raw : raw;
  const text = v != null ? formatAmount(v, lang, { currency: cur, toman }) : null;
  if (text == null) {
    return (
      <span className="o-amount unparsed">
        <bdi dir="auto">{written ?? v ?? "—"}</bdi> <small className="muted">{translate("components", lang, "amount.unparsed")}</small>
      </span>
    );
  }
  return (
    <span className="o-amount" data-value={v ?? undefined} data-currency={cur ?? undefined}>
      <bdi>{text}</bdi>
      {written && written.trim() !== text && (
        <small className="o-raw">
          <bdi dir="auto">{written}</bdi>
        </small>
      )}
    </span>
  );
}

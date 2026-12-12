// A date in the reader's language and digits, in the Gregorian, Jalali (Solar Hijri) or Hijri (Umm al-Qura)
// calendar, always with its ISO Gregorian form beside it (DESIGN.md section 6: every date in its source calendar
// and in ISO Gregorian). A parsed date whose calendar could not be decided is shown as written, flagged.
import type { Calendar, DateValue as ParsedDate } from "../contract.gen.ts";
import { translate, useLang, type Lang } from "../i18n/index.tsx";

export type ShownCalendar = Exclude<Calendar, "unknown">;

const INTL_CALENDAR: Record<ShownCalendar, string> = { gregorian: "gregory", jalali: "persian", hijri: "islamic-umalqura" };
const BASE: Record<Lang, string> = { en: "en-GB", fa: "fa-IR", ar: "ar" };
const DIGITS: Record<Lang, string> = { en: "latn", fa: "arabext", ar: "arab" };

/** The calendar a reader expects when the data says nothing: Jalali for Persian, Gregorian otherwise. */
export const defaultCalendar = (lang: Lang): ShownCalendar => (lang === "fa" ? "jalali" : "gregorian");

const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Format an ISO date (2026-03-14) or date-time. A date-only value is a calendar day, so it is formatted in UTC
 * and never shifts by the viewer's time zone; a date-time is shown in the viewer's zone (or `timeZone`).
 */
export function formatDate(iso: string, lang: Lang, calendar: ShownCalendar, opts: { timeZone?: string } = {}): string | null {
  const dateOnly = DATE_ONLY.test(iso);
  const d = new Date(dateOnly ? `${iso}T00:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return null;
  return new Intl.DateTimeFormat(BASE[lang], {
    calendar: INTL_CALENDAR[calendar],
    numberingSystem: DIGITS[lang],
    year: "numeric",
    month: "long",
    day: "numeric",
    ...(dateOnly ? { timeZone: "UTC" } : { hour: "2-digit", minute: "2-digit", timeZone: opts.timeZone }),
  }).format(d);
}

export interface DateValueProps {
  /** ISO Gregorian date or date-time. */
  iso?: string | null;
  /** Calendar to show; default: the source calendar of `value`, else the reader's (Jalali in Persian). */
  calendar?: ShownCalendar;
  /** A parsed date from the contract (N2): shown in the calendar it was written in. */
  value?: ParsedDate;
  /** Leave out the ISO Gregorian form. */
  compact?: boolean;
  timeZone?: string;
}

export function DateValue({ iso, calendar, value, compact, timeZone }: DateValueProps) {
  const { lang } = useLang();
  const day = value ? value.iso : iso;
  if (!day) {
    return (
      <span className="o-date unclear">
        <bdi dir="auto">{value?.raw ?? "—"}</bdi> <small className="muted">{translate("components", lang, "date.unclear")}</small>
      </span>
    );
  }
  const source = value && value.calendar !== "unknown" ? value.calendar : undefined;
  const cal = calendar ?? source ?? defaultCalendar(lang);
  const text = formatDate(day, lang, cal, { timeZone });
  if (text == null) return <bdi dir="auto">{day}</bdi>;
  const isoText = DATE_ONLY.test(day) ? day : day.slice(0, 10);
  return (
    <span className="o-date" data-calendar={cal}>
      <time dateTime={day} title={translate("components", lang, `calendar.${cal}`)}>
        <bdi>{text}</bdi>
      </time>
      {!compact && (
        <small className="o-iso">
          <bdi dir="ltr">{isoText}</bdi>
        </small>
      )}
    </span>
  );
}

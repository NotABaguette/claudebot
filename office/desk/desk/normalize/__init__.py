"""Normalisation (N1-N3): one library used by every step; the original string is always kept.

* ``numbers`` (N1): ``parse_amount``, ``to_ascii_digits``, ``parse_units``, ``format_amount``,
  ``check_rial_toman``.
* ``dates`` (N2): ``parse_date``, ``to_calendar``, ``month_bounds``, ``date_candidates``,
  ``infer_column_calendar``. Needs the ``normalize`` extra (jdatetime, hijridate); imported lazily so
  that the rest works without it.
* ``ids`` (N3): ``validate_iban``, ``validate_sheba``, ``validate_card``, ``validate_ir_national_id``,
  ``validate_trn_format``.
* ``keys`` (N3): ``match_key``, ``detect_script``, ``looks_identical``, ``lookalike_differences``,
  ``text_flags``.
* ``aliases`` (N3): ``AliasTable``.

``DefaultNormalizer`` implements the ``desk.interfaces.Normalizer`` protocol over these modules.
"""

from __future__ import annotations

import datetime as dt

from desk.interfaces import Script
from desk.normalize import keys as _keys
from desk.normalize import numbers as _numbers
from desk.types import Amount, DateValue, Lang

__all__ = ["DefaultNormalizer"]


class DefaultNormalizer:
    """The Normalizer protocol (desk.interfaces) over desk.normalize.*."""

    def parse_amount(self, raw: str, field: str | None = None, locale_hint: str | None = None) -> Amount:
        return _numbers.parse_amount(raw, field, locale_hint)

    def to_ascii_digits(self, raw: str) -> str:
        return _numbers.to_ascii_digits(raw)

    def parse_date(
        self, raw: str, calendar_hint: str | None = None, *, today: dt.date | None = None
    ) -> DateValue:
        from desk.normalize import dates

        return dates.parse_date(raw, calendar_hint, today=today)

    def to_calendar(self, iso: dt.date, calendar: str) -> str:
        from desk.normalize import dates

        return dates.to_calendar(iso, calendar)

    def month_bounds(self, calendar: str, year: int, month: int) -> tuple[dt.date, dt.date]:
        from desk.normalize import dates

        return dates.month_bounds(calendar, year, month)

    def match_key(self, text: str, lang: Lang | None = None) -> str:
        return _keys.match_key(text, lang)

    def detect_script(self, text: str) -> Script:
        return _keys.detect_script(text)

    def looks_identical(self, a: str, b: str) -> bool:
        return _keys.looks_identical(a, b)

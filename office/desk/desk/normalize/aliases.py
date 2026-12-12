"""N3: alias table - Persian, Arabic and Latin spellings of one counterparty, confirmed by people.

Identifiers, not names, are the join keys (DESIGN.md section 6). The alias table only turns a name into
an entity id when that is certain, and says so in ``status``:

* ``unique``: the name's match key equals a *confirmed* alias of exactly one entity.
* ``unconfirmed``: it matches aliases of exactly one entity, none of them confirmed yet.
* ``ambiguous``: it matches confirmed aliases of more than one entity (or only unconfirmed aliases of
  several). ``entity_id`` is None.
* ``candidate``: no exact key match, but a looser key matches (spaces ignored, then legal forms such as
  LLC / FZE / شرکت / ذ.م.م ignored). Always needs a person; ``entity_id`` is set only when one entity
  matches.
* ``none``: nothing matches.

An unconfirmed alias pointing at another entity never overrides a confirmed one, but it is reported
(``conflicting_unconfirmed_alias``). Transliteration between scripts is not attempted: a Latin and a
Persian spelling are linked only by an alias somebody entered.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from desk.normalize.keys import match_key
from desk.types import Lang

__all__ = ["Alias", "AliasResolution", "AliasStatus", "AliasTable", "legal_form_key"]


class AliasStatus(StrEnum):
    unique = "unique"
    unconfirmed = "unconfirmed"
    ambiguous = "ambiguous"
    candidate = "candidate"
    none = "none"


@dataclass(frozen=True)
class Alias:
    """One spelling of an entity's name."""

    entity_id: str
    name: str
    lang: Lang | None = None
    confirmed: bool = False


@dataclass(frozen=True)
class AliasResolution:
    """Answer of AliasTable.resolve."""

    name: str
    key: str
    status: AliasStatus
    entity_id: str | None = None
    matches: tuple[Alias, ...] = ()
    flags: tuple[str, ...] = field(default=())


# Legal-form words, matched on match keys (dots removed, letters folded, Persian representative).
_LEGAL_FORMS = [
    "llc",
    "fz llc",
    "fzllc",
    "fze",
    "fzco",
    "fzc",
    "dmcc",
    "ltd",
    "limited",
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "co",
    "company",
    "plc",
    "est",
    "establishment",
    "sole proprietorship",
    "شرکت",
    "شرکه",
    "سهامی خاص",
    "سهامی عام",
    "با مسیولیت محدود",
    "ذمم",
    "شذمم",
    "موسسه",
    "مسسه",
]
_LEGAL_RE = re.compile(
    r"(?<!\S)(?:" + "|".join(re.escape(f) for f in sorted(_LEGAL_FORMS, key=len, reverse=True)) + r")(?!\S)"
)


def legal_form_key(name: str) -> str:
    """match_key with legal-form words removed (LLC, FZE, شرکت, ذ.م.م ...)."""
    return " ".join(_LEGAL_RE.sub(" ", match_key(name)).split())


def _compact(key: str) -> str:
    return key.replace(" ", "")


class AliasTable:
    """Alias table of one desk. Not thread-safe; persist with to_records / from_records."""

    def __init__(self, aliases: Iterable[Alias] = ()) -> None:
        self._aliases: dict[tuple[str, str], Alias] = {}
        for a in aliases:
            self._put(a)

    # -- editing ---------------------------------------------------------------

    def _put(self, alias: Alias) -> Alias:
        if not alias.entity_id or not match_key(alias.name):
            raise ValueError("an alias needs an entity id and a name with letters or digits")
        self._aliases[(alias.entity_id, alias.name)] = alias
        return alias

    def add(self, entity_id: str, name: str, lang: Lang | None = None, confirmed: bool = False) -> Alias:
        """Add (or replace) a spelling. Bots add unconfirmed aliases; people confirm them."""
        return self._put(Alias(entity_id, name, lang, confirmed))

    def confirm(self, entity_id: str, name: str) -> Alias:
        """Mark an existing alias as confirmed by a person. KeyError if it does not exist."""
        old = self._aliases[(entity_id, name)]
        return self._put(Alias(old.entity_id, old.name, old.lang, True))

    def remove(self, entity_id: str, name: str) -> None:
        del self._aliases[(entity_id, name)]

    def aliases_of(self, entity_id: str) -> list[Alias]:
        return [a for a in self._aliases.values() if a.entity_id == entity_id]

    def __len__(self) -> int:
        return len(self._aliases)

    def conflicts(self) -> dict[str, set[str]]:
        """Match keys that point at more than one entity (to show to people)."""
        by_key: dict[str, set[str]] = {}
        for a in self._aliases.values():
            by_key.setdefault(match_key(a.name), set()).add(a.entity_id)
        return {k: v for k, v in by_key.items() if len(v) > 1}

    # -- resolving -------------------------------------------------------------

    def resolve(self, name: str) -> AliasResolution:
        """Turn a name into an entity id only when certain; see the module docstring for statuses."""
        key = match_key(name)
        if not key:
            return AliasResolution(name, key, AliasStatus.none)
        exact = [a for a in self._aliases.values() if match_key(a.name) == key]
        if exact:
            return self._decide(name, key, exact)
        for flag, fn in (
            ("compact_match", lambda s: _compact(match_key(s))),
            ("legal_form_ignored", legal_form_key),
        ):
            probe = fn(name)
            if not probe:
                continue
            loose = [a for a in self._aliases.values() if fn(a.name) == probe]
            if loose:
                entities = {a.entity_id for a in loose}
                return AliasResolution(
                    name,
                    key,
                    AliasStatus.candidate,
                    entities.pop() if len(entities) == 1 else None,
                    tuple(loose),
                    (flag,) if len({a.entity_id for a in loose}) == 1 else (flag, "several_entities"),
                )
        return AliasResolution(name, key, AliasStatus.none)

    @staticmethod
    def _decide(name: str, key: str, hits: list[Alias]) -> AliasResolution:
        confirmed = {a.entity_id for a in hits if a.confirmed}
        everyone = {a.entity_id for a in hits}
        if len(confirmed) == 1:
            (eid,) = confirmed
            flags = ("conflicting_unconfirmed_alias",) if len(everyone) > 1 else ()
            return AliasResolution(name, key, AliasStatus.unique, eid, tuple(hits), flags)
        if len(confirmed) > 1 or len(everyone) > 1:
            return AliasResolution(name, key, AliasStatus.ambiguous, None, tuple(hits))
        (eid,) = everyone
        return AliasResolution(name, key, AliasStatus.unconfirmed, eid, tuple(hits))

    # -- persistence -----------------------------------------------------------

    def to_records(self) -> list[dict[str, Any]]:
        return [
            {
                "entity_id": a.entity_id,
                "name": a.name,
                "lang": a.lang.value if a.lang else None,
                "confirmed": a.confirmed,
            }
            for a in self._aliases.values()
        ]

    @classmethod
    def from_records(cls, records: Iterable[Mapping[str, Any]]) -> AliasTable:
        return cls(
            Alias(
                r["entity_id"],
                r["name"],
                Lang(r["lang"]) if r.get("lang") else None,
                bool(r.get("confirmed")),
            )
            for r in records
        )

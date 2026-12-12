# ruff: noqa: E501  (SQL text)
"""W7 model store on PostgreSQL: immutable model versions, the current pointer, review state, audit.

``PgModelStore(engine, desk_id)`` implements :class:`desk.interfaces.ModelStore` over S1's tables
``workbook_models`` (one row per onboarded workbook: state, current model version, table holds),
``model_versions`` (one row per version, the contract ``WorkbookModel`` document in ``model``) and
``model_rules`` (one row per rule of a version, with its review state and who decided).

Two ways in, matching S1's roles (``desk/store/models.py``):

- **Service** (default): every transaction is ``as_service(engine, desk_id)`` on the ``desk_worker`` role.
  Saves versions, reviews any reviewable item, accepts a version. A person's review reaches this path
  through a job or the API after the caller has re-checked who the person is; the store re-checks that
  ``by`` holds the desk's ``owner`` role (directly, or through one of ``groups``).
- **Person** (``person=(subject, groups)``): every transaction is ``acting_as(engine, subject, groups)``
  on the ``desk_app`` role. Reads, and reviews *rules* (S1 grants the app only ``model_rules.status``,
  ``reviewed_by_id``, ``reviewed_at``, to the desk owner as themself); everything else is refused before
  the database is asked, and the database refuses it again (row security, column grants).

Versions
--------
``save(file_id, file_version, model)`` diffs the candidate against the current version
(:mod:`desk.model.modeldiff`). ``rows_only``: nothing is written, the current id is returned. Otherwise a
new version is inserted with a fresh ``mv_`` id, the next ``version_number``, ``previous_id``, status
``draft``; the current pointer moves to it; the workbook goes to ``awaiting_confirmation`` (first version)
or ``drift_hold`` with a :class:`~desk.types.TableHold` per affected table (later versions; a workbook
that is ``read_only_for_ai`` stays so). Review state in the candidate is never trusted: every item starts
``inferred``, then reviews are carried over from the previous version for items the diff leaves unchanged.
A review of an item that changed or disappeared is dropped, with a note on the new item's ``review``
(``status: inferred``) and in :class:`SaveResult` ``dropped``.

A version's content never changes after it is saved. What does change, and only through this store, is
review state: rule state in ``model_rules``, and the ``review`` of tables, columns, keys and links plus the
version's ``status`` in the stored document (``_set_review_fields`` refuses any other difference before it
writes). ``superseded`` is not stored: ``get`` reports it for every version older than the newest.

Audit
-----
Every state change appends an S3 event in the same transaction as the change, so a change without its
audit entry never commits: ``model.version_saved`` per new version; ``model.item_reviewed`` per review, per
carried-over review (actor: this service) and per dropped review (status ``inferred``); acceptance of a
version is ``model.item_reviewed`` with ``entity = "model"``. By default the event goes through S3's
``PostgresAuditLog`` on the store's own connection (``audit_chain`` with its chain trigger; both S1 roles
hold ``desk_audit_writer``); pass ``audit=`` to use another :class:`~desk.interfaces.AuditLog` (it is
called inside the transaction; if it raises, nothing commits).
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from desk.interfaces import AuditLog, ItemRef
from desk.model.modeldiff import Classification, classify, diff_models
from desk.store.models import acting_as, as_service
from desk.types import (
    Actor,
    ActorKind,
    Event,
    EventType,
    ItemStatus,
    ModelDiff,
    Reason,
    ReasonCode,
    Review,
    SubjectRef,
    TableHold,
    WorkbookModel,
)

__all__ = ["SERVICE_ACTOR", "ModelStoreError", "NotFound", "PgModelStore", "ReviewRefused", "SaveResult"]

SERVICE_ACTOR = Actor(kind=ActorKind.service, id="desk.model.store")

#: Entities with a review in the contract. ``unresolved`` items have no review field (UnresolvedItem).
REVIEWABLE = ("table", "column", "key", "link", "rule")
_DECIDED = (ItemStatus.confirmed, ItemStatus.rejected, ItemStatus.waived)


class ModelStoreError(ValueError):
    """A request the store cannot carry out (bad arguments, wrong version, missing item)."""


class NotFound(ModelStoreError, LookupError):
    """No such model version, workbook or item (or not visible to the caller)."""


class ReviewRefused(PermissionError):
    """The caller may not make this change (role, path or version)."""


@dataclass(frozen=True)
class SaveResult:
    """What ``save_detailed`` did. ``created`` is False for a ``rows_only`` candidate."""

    model_version_id: str
    created: bool
    classification: Classification | None  # None for the first version of a workbook
    diff: ModelDiff | None
    carried: list[ItemRef] = field(default_factory=list)
    dropped: list[tuple[ItemRef, str]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Item access on model documents (JSON)
# ---------------------------------------------------------------------------


def _key(ref: ItemRef) -> tuple[str, str, str | None]:
    return (ref.entity, ref.id, ref.table_id if ref.entity in ("column", "key") else None)


def _find(doc: dict[str, Any], ref: ItemRef) -> dict[str, Any]:
    if ref.entity not in REVIEWABLE:
        raise ModelStoreError(f"{ref.entity} items carry no review in the contract and cannot be reviewed")

    def one(items: list[dict[str, Any]], item_id: str, what: str) -> dict[str, Any]:
        for it in items:
            if it.get("id") == item_id:
                return it
        raise NotFound(f"no {what} {item_id!r} in model {doc.get('id')}")

    if ref.entity == "table":
        return one(doc["tables"], ref.id, "table")
    if ref.entity in ("column", "key"):
        if not ref.table_id:
            raise ModelStoreError(f"a {ref.entity} needs its table_id")
        table = one(doc["tables"], ref.table_id, "table")
        return one(table["columns" if ref.entity == "column" else "keys"], ref.id, ref.entity)
    if ref.entity == "link":
        return one(doc["links"], ref.id, "link")
    return one(doc["rules"], ref.id, "rule")


def _items(doc: dict[str, Any]) -> Iterator[tuple[ItemRef, dict[str, Any]]]:
    for t in doc["tables"]:
        yield ItemRef("table", t["id"]), t
        for c in t["columns"]:
            yield ItemRef("column", c["id"], t["id"]), c
        for k in t["keys"]:
            yield ItemRef("key", k["id"], t["id"]), k
    for link in doc["links"]:
        yield ItemRef("link", link["id"]), link
    for r in doc["rules"]:
        yield ItemRef("rule", r["id"]), r


def _status_of(ref: ItemRef, item: dict[str, Any]) -> str:
    if ref.entity == "rule":
        return str(item.get("status") or ItemStatus.inferred.value)
    review = item.get("review")
    return str(review["status"]) if review else ItemStatus.inferred.value


def _apply_review(ref: ItemRef, item: dict[str, Any], review: dict[str, Any] | None) -> None:
    item["review"] = review
    if ref.entity == "rule":
        item["status"] = review["status"] if review else ItemStatus.inferred.value


def _content(doc: dict[str, Any]) -> dict[str, Any]:
    """The document without what may change after saving (review state and the version status)."""
    out = {k: v for k, v in doc.items() if k != "status"}
    out["tables"] = [
        {
            **{k: v for k, v in t.items() if k not in ("review", "columns", "keys")},
            "columns": [{k: v for k, v in c.items() if k != "review"} for c in t["columns"]],
            "keys": [{k: v for k, v in kk.items() if k != "review"} for kk in t["keys"]],
        }
        for t in doc["tables"]
    ]
    out["links"] = [{k: v for k, v in x.items() if k != "review"} for x in doc["links"]]
    out["rules"] = [{k: v for k, v in r.items() if k not in ("review", "status")} for r in doc["rules"]]
    return out


def _fresh(model: WorkbookModel) -> dict[str, Any]:
    """A candidate's document with every review cleared: discovery never decides for a person."""
    doc = model.model_dump(mode="json")
    for ref, item in _items(doc):
        _apply_review(ref, item, None)
    doc["status"] = "draft"
    return doc


def _who(review: dict[str, Any] | None) -> str:
    by = (review or {}).get("by") or {}
    return str(by.get("display_name") or by.get("id") or "unknown")


# ---------------------------------------------------------------------------
# Same-transaction S3 audit
# ---------------------------------------------------------------------------


class _Borrowed:
    """Hands S3's ``PostgresAuditLog`` the store's open psycopg connection: entering does nothing and
    leaving does not close it; ``conn.transaction()`` inside it is a savepoint of the store's transaction."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def __enter__(self) -> Any:
        return self._conn

    def __exit__(self, *exc: object) -> None:
        return None


def _same_transaction_audit(conn: Connection) -> AuditLog:
    from desk.store.audit import PostgresAuditLog

    raw = conn.connection.driver_connection
    return PostgresAuditLog(lambda: _Borrowed(raw))


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------


class PgModelStore:
    """PostgreSQL :class:`~desk.interfaces.ModelStore` for one desk. See the module docstring."""

    def __init__(
        self,
        engine: Engine,
        desk_id: str,
        *,
        person: tuple[str, Sequence[str]] | None = None,
        audit: AuditLog | None = None,
        clock: Callable[[], dt.datetime] | None = None,
        new_id: Callable[[], str] | None = None,
    ) -> None:
        self.engine = engine
        self.desk_id = desk_id
        self.person = (person[0], tuple(person[1])) if person is not None else None
        self._audit = audit
        self._clock = clock or (lambda: dt.datetime.now(dt.UTC))
        self._new_id = new_id or (lambda: f"mv_{uuid.uuid4().hex}")

    # -- plumbing ---------------------------------------------------------------

    @contextmanager
    def _tx(self) -> Iterator[Connection]:
        if self.person is not None:
            with acting_as(self.engine, self.person[0], self.person[1]) as conn:
                yield conn
        else:
            with as_service(self.engine, self.desk_id) as conn:
                yield conn

    def _service_only(self, what: str) -> None:
        if self.person is not None:
            raise ReviewRefused(
                f"{what} is a service operation (desk_worker); a person's session cannot do it"
            )

    def _now(self) -> dt.datetime:
        now = self._clock()
        if now.tzinfo is None:
            raise ModelStoreError("the clock must return an aware datetime")
        return now

    def _emit(
        self, conn: Connection, type_: EventType, actor: Actor, subject_id: str, data: dict[str, Any]
    ) -> None:
        event = Event(
            id=f"evt_{uuid.uuid4().hex}",
            seq=0,
            type=type_,
            at=self._now(),
            desk_id=self.desk_id,
            actor=actor,
            subject=SubjectRef(kind="workbook_model", id=subject_id),
            data=data,
        )
        (self._audit or _same_transaction_audit(conn)).append(event)

    def _workbook(self, conn: Connection, file_id: str, *, lock: bool) -> Any:
        sql = (
            "SELECT state, current_model_version_id, holds FROM workbook_models "
            "WHERE desk_id = :d AND file_id = :f" + (" FOR UPDATE" if lock else "")
        )
        return conn.execute(text(sql), {"d": self.desk_id, "f": file_id}).one_or_none()

    def _row(self, conn: Connection, mv_id: str, *, lock: bool = False) -> Any:
        sql = (
            "SELECT id, file_id, file_version_id, version_no, model FROM model_versions "
            "WHERE desk_id = :d AND id = :id" + (" FOR UPDATE" if lock else "")
        )
        return conn.execute(text(sql), {"d": self.desk_id, "id": mv_id}).one_or_none()

    def _doc(self, conn: Connection, row: Any) -> dict[str, Any]:
        """The stored document with rule review state from ``model_rules`` and the derived status."""
        doc: dict[str, Any] = dict(row.model)
        rules = {
            r.rule_id: r
            for r in conn.execute(
                text(
                    "SELECT rule_id, status, reviewed_by_id, reviewed_at, rule FROM model_rules "
                    "WHERE desk_id = :d AND model_version_id = :id"
                ),
                {"d": self.desk_id, "id": row.id},
            )
        }
        for rule in doc["rules"]:
            r = rules.get(rule["id"])
            if r is None:
                continue
            stored = (r.rule or {}).get("review")
            if (
                stored
                and stored.get("status") == r.status
                and ((stored.get("by") or {}).get("id")) == r.reviewed_by_id
            ):
                review = stored
            elif r.reviewed_by_id is not None:
                review = Review(
                    status=ItemStatus(r.status),
                    by=Actor(kind=ActorKind.person, id=r.reviewed_by_id),
                    at=r.reviewed_at,
                ).model_dump(mode="json")
            else:
                review = None
            rule["status"], rule["review"] = r.status, review
        newer = conn.execute(
            text(
                "SELECT 1 FROM model_versions WHERE desk_id = :d AND file_id = :f AND version_no > :v LIMIT 1"
            ),
            {"d": self.desk_id, "f": row.file_id, "v": row.version_no},
        ).first()
        if newer is not None:
            doc["status"] = "superseded"
        return doc

    def _load(self, conn: Connection, mv_id: str) -> WorkbookModel | None:
        row = self._row(conn, mv_id)
        return None if row is None else WorkbookModel.model_validate(self._doc(conn, row))

    def _set_review_fields(self, conn: Connection, row: Any, new_doc: dict[str, Any]) -> None:
        """Write review fields (and status) of a version's document; refuses any content change."""
        if _content(dict(row.model)) != _content(new_doc):
            raise ModelStoreError("refused: a saved model version's content is immutable")
        WorkbookModel.model_validate(new_doc)
        conn.execute(
            text("UPDATE model_versions SET model = CAST(:m AS jsonb) WHERE desk_id = :d AND id = :id"),
            {"m": _json(new_doc), "d": self.desk_id, "id": row.id},
        )

    def _check_owner(self, conn: Connection, by: Actor, groups: Sequence[str]) -> None:
        ok = conn.execute(
            text(
                "SELECT 1 FROM desk_members WHERE desk_id = :d AND role = 'owner' AND "
                "((principal_kind = 'user' AND principal_id = :u) OR "
                "(principal_kind = 'group' AND principal_id = ANY(CAST(:g AS text[])))) LIMIT 1"
            ),
            {"d": self.desk_id, "u": by.id, "g": list(groups)},
        ).first()
        if ok is None:
            raise ReviewRefused(f"{by.id} does not hold the owner role on {self.desk_id}")

    # -- ModelStore: reads --------------------------------------------------------

    def get(self, file_id: str, at_version: str | None = None) -> WorkbookModel | None:
        """The current model of a workbook; or the model version ``at_version`` (``mv_...``) of it; or the
        model in force for file version ``at_version`` (``fv_...``): the newest version saved for that file
        version or an earlier one (rows-only versions create no model version)."""
        with self._tx() as conn:
            if at_version is None:
                wm = self._workbook(conn, file_id, lock=False)
                if wm is None or wm.current_model_version_id is None:
                    return None
                return self._load(conn, wm.current_model_version_id)
            if at_version.startswith("mv_"):
                row = self._row(conn, at_version)
                if row is None or row.file_id != file_id:
                    return None
                return WorkbookModel.model_validate(self._doc(conn, row))
            if at_version.startswith("fv_"):
                hit = conn.execute(
                    text(
                        "SELECT mv.id FROM model_versions mv "
                        "JOIN file_versions fv ON fv.desk_id = mv.desk_id AND fv.id = mv.file_version_id "
                        "JOIN file_versions target ON target.desk_id = mv.desk_id AND target.id = :fv "
                        "WHERE mv.desk_id = :d AND mv.file_id = :f AND target.file_id = :f "
                        "AND (mv.file_version_id = :fv OR fv.modified_at <= target.modified_at) "
                        "ORDER BY (mv.file_version_id = :fv) DESC, mv.version_no DESC LIMIT 1"
                    ),
                    {"d": self.desk_id, "f": file_id, "fv": at_version},
                ).first()
                return None if hit is None else self._load(conn, hit.id)
            raise ModelStoreError(
                f"at_version must be a model version (mv_) or file version (fv_) id: {at_version!r}"
            )

    def versions(self, file_id: str) -> list[tuple[str, int, str, str | None]]:
        """(model version id, version number, file version id, classification) of a workbook, oldest first."""
        with self._tx() as conn:
            return [
                (r.id, r.version_no, r.file_version_id, r.classification)
                for r in conn.execute(
                    text(
                        "SELECT id, version_no, file_version_id, classification FROM model_versions "
                        "WHERE desk_id = :d AND file_id = :f ORDER BY version_no"
                    ),
                    {"d": self.desk_id, "f": file_id},
                )
            ]

    def diff(self, a: WorkbookModel, b: WorkbookModel) -> ModelDiff:
        return diff_models(a, b)

    def classify(self, diff: ModelDiff) -> Literal["rows_only", "additive", "structural"]:
        return classify(diff)

    # -- ModelStore: save ---------------------------------------------------------

    def save(self, file_id: str, file_version: str, model: WorkbookModel) -> str:
        return self.save_detailed(file_id, file_version, model).model_version_id

    def save_detailed(
        self, file_id: str, file_version: str, model: WorkbookModel, *, by: Actor = SERVICE_ACTOR
    ) -> SaveResult:
        self._service_only("saving a model version")
        if model.desk_id != self.desk_id:
            raise ModelStoreError(f"model is for desk {model.desk_id}, store for {self.desk_id}")
        if model.file.file_id != file_id or model.file.version_id != file_version:
            raise ModelStoreError(
                f"model describes {model.file.file_id}@{model.file.version_id}, not {file_id}@{file_version}"
            )
        candidate = _fresh(model)
        with self._tx() as conn:
            conn.execute(
                text(
                    "INSERT INTO workbook_models (desk_id, file_id, state) VALUES (:d, :f, 'awaiting_confirmation') "
                    "ON CONFLICT (desk_id, file_id) DO NOTHING"
                ),
                {"d": self.desk_id, "f": file_id},
            )
            wm = self._workbook(conn, file_id, lock=True)
            if wm is None:
                raise NotFound(f"workbook {file_id} is not visible on {self.desk_id}")
            prev = self._load(conn, wm.current_model_version_id) if wm.current_model_version_id else None
            diff: ModelDiff | None = None
            cls: Classification | None = None
            if prev is not None:
                diff = diff_models(prev, WorkbookModel.model_validate(candidate), to_model=None)
                cls = diff.classification
                if cls == "rows_only":
                    return SaveResult(prev.id, False, cls, diff)
            carried, dropped = self._carry_over(prev, candidate, diff)
            new_id = self._new_id()
            version_no = conn.execute(
                text(
                    "SELECT coalesce(max(version_no), 0) + 1 FROM model_versions WHERE desk_id = :d AND file_id = :f"
                ),
                {"d": self.desk_id, "f": file_id},
            ).scalar_one()
            now = self._now()
            candidate.update(
                id=new_id,
                version_number=version_no,
                previous_id=prev.id if prev else None,
                status="draft",
                created_at=now.isoformat(),
            )
            saved = WorkbookModel.model_validate(candidate)  # contract check of what is stored
            doc = saved.model_dump(mode="json")
            conn.execute(
                text(
                    "INSERT INTO model_versions (id, desk_id, file_id, file_version_id, version_no, classification, "
                    "model, created_at, created_by_kind, created_by_id) VALUES (:id, :d, :f, :fv, :v, :c, "
                    "CAST(:m AS jsonb), :at, :bk, :bi)"
                ),
                {
                    "id": new_id,
                    "d": self.desk_id,
                    "f": file_id,
                    "fv": file_version,
                    "v": version_no,
                    "c": cls,
                    "m": _json(doc),
                    "at": now,
                    "bk": by.kind.value,
                    "bi": by.id,
                },
            )
            for rule in doc["rules"]:
                review = rule.get("review")
                decided = rule["status"] != ItemStatus.inferred.value and review is not None
                conn.execute(
                    text(
                        "INSERT INTO model_rules (desk_id, model_version_id, rule_id, kind, status, rule, "
                        "reviewed_by_id, reviewed_at) VALUES (:d, :mv, :r, :k, :s, CAST(:j AS jsonb), :by, :at)"
                    ),
                    {
                        "d": self.desk_id,
                        "mv": new_id,
                        "r": rule["id"],
                        "k": rule["kind"],
                        "s": rule["status"],
                        "j": _json(rule),
                        "by": ((review or {}).get("by") or {}).get("id") if decided else None,
                        "at": (review or {}).get("at") if decided else None,
                    },
                )
            state, holds = wm.state, list(wm.holds or [])
            if state != "read_only_for_ai":
                state = "awaiting_confirmation" if prev is None else "drift_hold"
            if diff is not None:
                held = {h.get("table_id") for h in holds}
                for tid in diff.affected_tables:
                    if tid not in held:
                        holds.append(
                            TableHold(
                                table_id=tid,
                                reason=Reason(
                                    code=ReasonCode.table_held_for_drift,
                                    message="model drift not yet accepted",
                                    params={"model_version_id": new_id, "classification": cls},
                                ),
                            ).model_dump(mode="json")
                        )
            conn.execute(
                text(
                    "UPDATE workbook_models SET current_model_version_id = :mv, state = :s, "
                    "holds = CAST(:h AS jsonb), updated_at = now() WHERE desk_id = :d AND file_id = :f"
                ),
                {"mv": new_id, "s": state, "h": _json(holds), "d": self.desk_id, "f": file_id},
            )
            self._emit(
                conn,
                EventType.model_version_saved,
                by,
                new_id,
                {"file_id": file_id, "model_version_id": new_id, "classification": cls},
            )
            for ref in carried:
                self._emit(
                    conn,
                    EventType.model_item_reviewed,
                    SERVICE_ACTOR,
                    new_id,
                    _review_data(new_id, ref, _status_of(ref, _find(doc, ref))),
                )
            for ref, _note in dropped:
                self._emit(
                    conn,
                    EventType.model_item_reviewed,
                    SERVICE_ACTOR,
                    new_id,
                    _review_data(new_id, ref, ItemStatus.inferred.value),
                )
            if diff is not None:
                diff = diff.model_copy(update={"to_model": new_id})
            return SaveResult(new_id, True, cls, diff, carried, dropped)

    def _carry_over(
        self, prev: WorkbookModel | None, candidate: dict[str, Any], diff: ModelDiff | None
    ) -> tuple[list[ItemRef], list[tuple[ItemRef, str]]]:
        """Copy decided reviews of unchanged items from ``prev`` into ``candidate``; note dropped ones.
        ``diff`` is ``prev`` against ``candidate``."""
        if prev is None or diff is None:
            return [], []
        changed: dict[tuple[str, str, str | None], list[str]] = {}
        for c in diff.changes:
            if c.change in ("changed", "removed") and c.entity in REVIEWABLE:
                k = (c.entity, c.id, c.table_id if c.entity in ("column", "key") else None)
                changed[k] = list(c.fields_changed) if c.change == "changed" else ["removed"]
        new_items = {_key(ref): (ref, item) for ref, item in _items(candidate)}
        carried: list[ItemRef] = []
        dropped: list[tuple[ItemRef, str]] = []
        for ref, item in _items(prev.model_dump(mode="json")):
            status = _status_of(ref, item)
            if status not in {s.value for s in _DECIDED}:
                continue
            review = item.get("review")
            k = _key(ref)
            if k not in new_items:
                dropped.append(
                    (ref, f"{status} by {_who(review)} in {prev.id} dropped: the item was removed")
                )
                continue
            new_ref, new_item = new_items[k]
            if k in changed:
                note = (
                    f"{status} by {_who(review)} in {prev.id} dropped: the item changed "
                    f"({', '.join(changed[k])}); review it again"
                )
                _apply_review(
                    new_ref,
                    new_item,
                    Review(status=ItemStatus.inferred, at=self._now(), note=note).model_dump(mode="json"),
                )
                dropped.append((new_ref, note))
                continue
            _apply_review(new_ref, new_item, review)
            carried.append(new_ref)
        return carried, dropped

    # -- ModelStore: review -------------------------------------------------------

    def review(
        self,
        model_version_id: str,
        item: ItemRef,
        status: ItemStatus,
        by: Actor,
        note: str | None = None,
        *,
        groups: Sequence[str] = (),
    ) -> WorkbookModel:
        """Confirm, reject or waive one item of the current model version of its workbook, as ``by`` (a
        person). Returns the updated model. ``groups``: the person's directory groups, for the owner check
        on the service path (the person path takes them from the session)."""
        status = ItemStatus(status)
        if status not in _DECIDED:
            raise ModelStoreError("review status must be confirmed, rejected or waived")
        if by.kind != ActorKind.person:
            raise ReviewRefused("only a person reviews model items")
        if item.entity not in REVIEWABLE:
            raise ModelStoreError(
                f"{item.entity} items carry no review in the contract and cannot be reviewed"
            )
        if note is not None and len(note) > 2000:
            raise ModelStoreError("note is longer than 2000 characters")
        if self.person is not None:
            if item.entity != "rule":
                raise ReviewRefused(
                    "a person's session may review rules only; other items go through the service"
                )
            if by.id != self.person[0]:
                raise ReviewRefused("a person reviews only as themself")
            if note is not None:
                raise ReviewRefused(
                    "the person path stores no note (no column the app may write); use the service"
                )
        now = self._now()
        review = Review(status=status, by=by, at=now, note=note).model_dump(mode="json")
        with self._tx() as conn:
            row = self._row(conn, model_version_id, lock=self.person is None)
            if row is None:
                raise NotFound(f"no model version {model_version_id} on {self.desk_id}")
            wm = self._workbook(conn, row.file_id, lock=False)
            if wm is None or wm.current_model_version_id != model_version_id:
                raise ReviewRefused(f"{model_version_id} is not the current model version of {row.file_id}")
            doc = self._doc(conn, row)
            _find(doc, item)  # exists
            if self.person is None:
                self._check_owner(conn, by, groups)
            if item.entity == "rule":
                self._review_rule(conn, model_version_id, item.id, status, by, now, review)
            else:
                stored = dict(row.model)
                target = _find(stored, item)
                _apply_review(item, target, review)
                self._set_review_fields(conn, row, stored)
            self._emit(
                conn,
                EventType.model_item_reviewed,
                by,
                model_version_id,
                _review_data(model_version_id, item, status.value),
            )
            out = self._load(conn, model_version_id)
            assert out is not None
            return out

    def _review_rule(
        self,
        conn: Connection,
        mv_id: str,
        rule_id: str,
        status: ItemStatus,
        by: Actor,
        at: dt.datetime,
        review: dict[str, Any],
    ) -> None:
        params = {"d": self.desk_id, "mv": mv_id, "r": rule_id, "s": status.value, "by": by.id, "at": at}
        if self.person is not None:
            res = conn.execute(
                text(
                    "UPDATE model_rules SET status = :s, reviewed_by_id = :by, reviewed_at = :at "
                    "WHERE desk_id = :d AND model_version_id = :mv AND rule_id = :r"
                ),
                params,
            )
        else:
            current = conn.execute(
                text(
                    "SELECT rule FROM model_rules WHERE desk_id = :d AND model_version_id = :mv AND rule_id = :r "
                    "FOR UPDATE"
                ),
                params,
            ).one_or_none()
            if current is None:
                raise NotFound(f"no rule {rule_id} in {mv_id}")
            rule = dict(current.rule)
            rule["status"], rule["review"] = status.value, review
            res = conn.execute(
                text(
                    "UPDATE model_rules SET status = :s, reviewed_by_id = :by, reviewed_at = :at, "
                    "rule = CAST(:j AS jsonb) WHERE desk_id = :d AND model_version_id = :mv AND rule_id = :r"
                ),
                {**params, "j": _json(rule)},
            )
        if res.rowcount != 1:
            raise ReviewRefused(f"rule {rule_id} of {mv_id} was not updated (role or row security)")

    def accept(self, model_version_id: str, by: Actor, *, groups: Sequence[str] = ()) -> WorkbookModel:
        """Accept the current version (owner's confirmation of a first model, or of a drift): status
        ``confirmed``, workbook ``active`` (unless read-only for AI), table holds cleared."""
        self._service_only("accepting a model version")
        if by.kind != ActorKind.person:
            raise ReviewRefused("only a person accepts a model version")
        with self._tx() as conn:
            row = self._row(conn, model_version_id, lock=True)
            if row is None:
                raise NotFound(f"no model version {model_version_id} on {self.desk_id}")
            wm = self._workbook(conn, row.file_id, lock=True)
            if wm is None or wm.current_model_version_id != model_version_id:
                raise ReviewRefused(f"{model_version_id} is not the current model version of {row.file_id}")
            self._check_owner(conn, by, groups)
            stored = dict(row.model)
            stored["status"] = "confirmed"
            self._set_review_fields(conn, row, stored)
            state = wm.state if wm.state == "read_only_for_ai" else "active"
            conn.execute(
                text(
                    "UPDATE workbook_models SET state = :s, holds = '[]'::jsonb, updated_at = now() "
                    "WHERE desk_id = :d AND file_id = :f"
                ),
                {"s": state, "d": self.desk_id, "f": row.file_id},
            )
            self._emit(
                conn,
                EventType.model_item_reviewed,
                by,
                model_version_id,
                {
                    "model_version_id": model_version_id,
                    "entity": "model",
                    "item_id": model_version_id,
                    "status": "confirmed",
                },
            )
            out = self._load(conn, model_version_id)
            assert out is not None
            return out

    def workbook_state(self, file_id: str) -> tuple[str, str | None, list[TableHold]] | None:
        """(state, current model version id, table holds) of a workbook, or None if not onboarded."""
        with self._tx() as conn:
            wm = self._workbook(conn, file_id, lock=False)
            if wm is None:
                return None
            return (
                wm.state,
                wm.current_model_version_id,
                [TableHold.model_validate(h) for h in wm.holds or []],
            )


def _review_data(mv_id: str, ref: ItemRef, status: str) -> dict[str, Any]:
    item_id = (
        ref.id if ref.table_id is None or ref.entity not in ("column", "key") else f"{ref.table_id}.{ref.id}"
    )
    return {"model_version_id": mv_id, "entity": ref.entity, "item_id": item_id, "status": status}


def _json(doc: Any) -> str:
    import json

    return json.dumps(doc, ensure_ascii=False, sort_keys=True)

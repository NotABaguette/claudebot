# ruff: noqa: E501  (SQL text)
"""W7 model store against a throwaway PostgreSQL migrated to head (S1's ``s1_db``/``engines`` fixtures).

Every store operation runs through S1's roles: the service path on ``desk_worker`` (``as_service``), the
person path on ``desk_app`` (``acting_as``). The superuser engine only seeds desks, members and file
versions (as S1's own tests do) and reads the audit chain back.

Acceptance (PLAN revision 3, W7): the version 5 history model yields the manifest's diff, classified
``structural``; row-only versions create no new model version; confirmations survive a re-discovery that
leaves the item unchanged and are dropped, with a note, when it changed; every state change is appended to
the audit log; row security holds.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from dataclasses import dataclass
from typing import Any

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("psycopg")

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_w7_modeldiff import expected_diffs, history_model, identity

from desk.interfaces import ItemRef, ModelStore
from desk.model.store import ModelStoreError, NotFound, PgModelStore, ReviewRefused
from desk.store.audit import PostgresAuditLog
from desk.types import Actor, Event, ItemStatus, WorkbookModel


@dataclass(frozen=True)
class Desk:
    desk: str
    file: str
    owner: str
    approver: str
    group: str  # directory group holding the owner role
    group_member: str  # a user who is owner only through that group
    fv: dict[int, str]


def _seed(owner_engine: Any, label: str) -> Desk:
    s = uuid.uuid4().hex[:10]
    d = Desk(
        desk=f"dsk_{label}{s}",
        file=f"fil_{label}{s}",
        owner=f"u-owner-{label}-{s}",
        approver=f"u-approver-{label}-{s}",
        group=f"/finance/owners-{label}{s}",
        group_member=f"u-viagroup-{label}-{s}",
        fv={v: f"fv_{label}{s}_v{v}" for v in range(1, 7)},
    )
    base = dt.datetime(2025, 4, 30, tzinfo=dt.UTC)
    with owner_engine.begin() as c:
        c.execute(
            text("INSERT INTO desks (id, name, state, created_by_id) VALUES (:d, 'میز خرید', 'active', :o)"),
            {"d": d.desk, "o": d.owner},
        )
        c.execute(
            text(
                "INSERT INTO desk_members (desk_id, principal_kind, principal_id, role) VALUES "
                "(:d, 'user', :o, 'owner'), (:d, 'user', :a, 'approver'), (:d, 'group', :g, 'owner')"
            ),
            {"d": d.desk, "o": d.owner, "a": d.approver, "g": d.group},
        )
        c.execute(
            text(
                "INSERT INTO desk_folders (id, desk_id, path, nc_file_id, access, kind, attached_by_kind, "
                "attached_by_id) VALUES (:fld, :d, 'Books', 1001, 'write', 'attached', 'person', :o)"
            ),
            {"fld": f"fld_{label}{s}", "d": d.desk, "o": d.owner},
        )
        c.execute(
            text(
                "INSERT INTO files (id, desk_id, folder_id, nc_file_id, path, name) "
                "VALUES (:f, :d, :fld, 1002, 'Books/Purchases.xlsx', 'Purchases.xlsx')"
            ),
            {"f": d.file, "d": d.desk, "fld": f"fld_{label}{s}"},
        )
        for v, fv in d.fv.items():
            c.execute(
                text(
                    "INSERT INTO file_versions (id, desk_id, file_id, sha256, size, modified_at) "
                    "VALUES (:id, :d, :f, :sha, 100, :at)"
                ),
                {
                    "id": fv,
                    "d": d.desk,
                    "f": d.file,
                    "sha": f"{v:x}" * 64,
                    "at": base + dt.timedelta(days=45 * v),
                },
            )
    return d


def model(d: Desk, v: int) -> WorkbookModel:
    return history_model(v, file_id=d.file, desk_id=d.desk, version_id=d.fv[v])


def person(sub: str) -> Actor:
    return Actor(kind="person", id=sub, display_name="مریم")


def events(owner_engine: Any, desk: str) -> list[Event]:
    with owner_engine.connect() as c:
        rows = c.execute(text("SELECT event_json FROM audit_chain ORDER BY seq")).scalars().all()
    out = [Event.model_validate_json(r) for r in rows]
    return [e for e in out if e.desk_id == desk]


def kinds(evts: list[Event]) -> list[tuple[str, ...]]:
    return [
        (
            e.type.value,
            e.actor.kind.value,
            str(e.data.get("entity") or e.data.get("classification")),
            str(e.data.get("item_id") or ""),
            str(e.data.get("status") or ""),
        )
        for e in evts
    ]


@pytest.fixture
def desk(engines: dict[str, Any]) -> Desk:
    return _seed(engines["owner"], "w")


@pytest.fixture
def worker(engines: dict[str, Any], desk: Desk) -> PgModelStore:
    return PgModelStore(engines["worker"], desk.desk)  # type: ignore[arg-type]


def test_implements_the_protocol(worker: PgModelStore) -> None:
    assert isinstance(worker, ModelStore)


def test_history_versions_and_the_version_5_diff(
    engines: dict[str, Any], desk: Desk, worker: PgModelStore
) -> None:
    results = [worker.save_detailed(desk.file, desk.fv[v], model(desk, v)) for v in range(1, 7)]
    mv1, mv2 = results[0].model_version_id, results[4].model_version_id
    # row-only versions create no new model version
    assert [r.created for r in results] == [True, False, False, False, True, False]
    assert [r.model_version_id for r in results] == [mv1, mv1, mv1, mv1, mv2, mv2]
    assert [r.classification for r in results] == [
        None,
        "rows_only",
        "rows_only",
        "rows_only",
        "structural",
        "rows_only",
    ]
    assert worker.versions(desk.file) == [(mv1, 1, desk.fv[1], None), (mv2, 2, desk.fv[5], "structural")]

    # the version-5 diff, as the manifest has it (v1 rules supports differ from v4's: compare v4 -> v5)
    exp = expected_diffs()[3]
    got = worker.diff(model(desk, 4), model(desk, 5))
    assert got.classification == "structural" == worker.classify(got)
    assert identity(got) == identity(exp)
    assert got.affected_tables == exp["affected_tables"] == ["po"]
    assert [s.model_dump(mode="json") for s in got.support_changes] == exp["support_changes"]
    # what save itself compared (stored v1 against candidate v5) is structural with the same item changes
    saved_diff = results[4].diff
    assert saved_diff is not None and saved_diff.to_model == mv2 and saved_diff.from_model == mv1
    assert identity(saved_diff) == identity(exp)

    current = worker.get(desk.file)
    assert current is not None and current.id == mv2 and current.version_number == 2
    assert current.previous_id == mv1 and current.status == "draft"
    first = worker.get(desk.file, mv1)
    assert first is not None and first.status == "superseded" and first.file.version_id == desk.fv[1]
    # by file version: v3 is in force under model 1, v6 under model 2
    by_fv = {v: worker.get(desk.file, desk.fv[v]) for v in (1, 3, 4, 5, 6)}
    assert {v: m.id for v, m in by_fv.items() if m} == {1: mv1, 3: mv1, 4: mv1, 5: mv2, 6: mv2}
    # drift: held tables and state
    st = worker.workbook_state(desk.file)
    assert st is not None and st[0] == "drift_hold" and st[1] == mv2
    assert [(h.table_id, h.reason.code.value) for h in st[2]] == [("po", "table_held_for_drift")]

    saved = [e for e in events(engines["owner"], desk.desk) if e.type.value == "model.version_saved"]
    assert [(e.data["model_version_id"], e.data["classification"]) for e in saved] == [
        (mv1, None),
        (mv2, "structural"),
    ]


def test_saved_content_is_the_candidate_with_reviews_cleared(desk: Desk, worker: PgModelStore) -> None:
    m = model(desk, 6)
    doc = m.model_dump(mode="json")
    doc["rules"][0]["status"] = "confirmed"  # discovery claiming a person's confirmation
    doc["tables"][0]["review"] = {
        "status": "confirmed",
        "by": {"kind": "person", "id": desk.owner},
        "edited": False,
    }
    mv = worker.save(desk.file, desk.fv[6], WorkbookModel.model_validate(doc))
    got = worker.get(desk.file)
    assert got is not None and got.id == mv
    assert all(r.status == ItemStatus.inferred and r.review is None for r in got.rules)
    assert got.tables[0].review is None
    assert worker.diff(m, got).changes == [] and worker.diff(m, got).support_changes == []
    assert len(got.rules) == len(m.rules) == 58


def test_confirmations_survive_unchanged_items_and_drop_with_a_note(
    engines: dict[str, Any], desk: Desk, worker: PgModelStore
) -> None:
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))
    by = person(desk.owner)
    keep = [
        (ItemRef("rule", "rul_r01"), ItemStatus.confirmed),  # unchanged rule
        (ItemRef("rule", "rul_r50"), ItemStatus.waived),
        (ItemRef("column", "po_no", "po"), ItemStatus.confirmed),  # unchanged column of the changed table
        (ItemRef("key", "pk", "po"), ItemStatus.confirmed),
        (ItemRef("table", "suppliers"), ItemStatus.confirmed),
        (ItemRef("link", "link_01"), ItemStatus.rejected),
    ]
    drop = [
        (ItemRef("column", "lines", "po"), ItemStatus.confirmed),  # moved F -> G in v5
        (ItemRef("table", "po"), ItemStatus.confirmed),  # gained a column
    ]
    for ref, st in keep + drop:
        worker.review(mv1, ref, st, by, note="بررسی شد")

    # an unchanged re-discovery (rows only) keeps everything on the same version
    assert worker.save(desk.file, desk.fv[2], model(desk, 2)) == mv1
    m = worker.get(desk.file)
    assert m is not None and m.id == mv1
    assert next(r for r in m.rules if r.id == "rul_r01").status == ItemStatus.confirmed

    res = worker.save_detailed(desk.file, desk.fv[5], model(desk, 5))
    assert res.created and res.classification == "structural"
    assert sorted(map(repr, res.carried)) == sorted(repr(r) for r, _ in keep)
    assert sorted(repr(r) for r, _ in res.dropped) == sorted(repr(r) for r, _ in drop)
    new = worker.get(desk.file)
    assert new is not None and new.id == res.model_version_id

    def item(m: WorkbookModel, ref: ItemRef) -> Any:
        if ref.entity == "rule":
            return next(r for r in m.rules if r.id == ref.id)
        if ref.entity == "link":
            return next(x for x in m.links if x.id == ref.id)
        t = next(t for t in m.tables if t.id == (ref.table_id or ref.id))
        if ref.entity == "table":
            return t
        return next(x for x in (t.columns if ref.entity == "column" else t.keys) if x.id == ref.id)

    for ref, st in keep:
        it = item(new, ref)
        assert it.review is not None and it.review.status == st, ref
        assert it.review.by is not None and it.review.by.id == desk.owner and it.review.note == "بررسی شد"
        if ref.entity == "rule":
            assert it.status == st
    for ref, _st in drop:
        it = item(new, ref)
        assert it.review is not None and it.review.status == ItemStatus.inferred and it.review.by is None
        assert it.review.note is not None and "dropped: the item changed" in it.review.note
    assert "letter" in item(new, ItemRef("column", "lines", "po")).review.note
    # the old version keeps its reviews
    old = worker.get(desk.file, mv1)
    assert (
        old is not None and item(old, ItemRef("column", "lines", "po")).review.status == ItemStatus.confirmed
    )

    # every state change audited: 8 reviews, the save, 6 carried, 2 dropped (after the first save)
    evts = kinds(events(engines["owner"], desk.desk))
    assert evts[0] == ("model.version_saved", "service", "None", "", "")
    assert len(evts) == 1 + 8 + 1 + 6 + 2
    assert evts[1:9] == [
        (
            "model.item_reviewed",
            "person",
            r.entity,
            f"{r.table_id}.{r.id}" if r.entity in ("column", "key") else r.id,
            st.value,
        )
        for r, st in keep + drop
    ]
    assert evts[9] == ("model.version_saved", "service", "structural", "", "")
    assert sorted(evts[10:]) == sorted(
        [
            (
                "model.item_reviewed",
                "service",
                r.entity,
                f"{r.table_id}.{r.id}" if r.entity in ("column", "key") else r.id,
                st.value,
            )
            for r, st in keep
        ]
        + [
            (
                "model.item_reviewed",
                "service",
                r.entity,
                f"{r.table_id}.{r.id}" if r.entity in ("column", "key") else r.id,
                "inferred",
            )
            for r, _ in drop
        ]
    )
    PostgresAuditLog(engines["owner"].raw_connection).verify_or_raise()  # type: ignore[attr-defined]


def test_review_rules_and_refusals_on_the_service_path(desk: Desk, worker: PgModelStore) -> None:
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))
    with pytest.raises(ReviewRefused, match="owner"):
        worker.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.approver))
    # owner through a directory group
    m = worker.review(
        mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.group_member), groups=[desk.group]
    )
    assert next(r for r in m.rules if r.id == "rul_r01").review.by.id == desk.group_member  # type: ignore[union-attr]
    with pytest.raises(ReviewRefused, match="person"):
        worker.review(
            mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, Actor(kind="ai_employee", id="emp_x1")
        )
    with pytest.raises(ModelStoreError, match="confirmed, rejected or waived"):
        worker.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.inferred, person(desk.owner))
    with pytest.raises(ModelStoreError, match="no review"):
        worker.review(mv1, ItemRef("unresolved", "summary_c3"), ItemStatus.waived, person(desk.owner))
    with pytest.raises(NotFound):
        worker.review(mv1, ItemRef("rule", "rul_nope"), ItemStatus.confirmed, person(desk.owner))
    with pytest.raises(ModelStoreError, match="table_id"):
        worker.review(mv1, ItemRef("column", "po_no"), ItemStatus.confirmed, person(desk.owner))
    with pytest.raises(NotFound):
        worker.review("mv_doesnotexist", ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.owner))
    mv2 = worker.save(desk.file, desk.fv[5], model(desk, 5))
    with pytest.raises(ReviewRefused, match="not the current"):
        worker.review(mv1, ItemRef("rule", "rul_r02"), ItemStatus.confirmed, person(desk.owner))
    assert worker.get(desk.file, mv2) is not None


def test_accept_confirms_and_releases_holds(
    engines: dict[str, Any], desk: Desk, worker: PgModelStore
) -> None:
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))
    assert worker.workbook_state(desk.file)[0] == "awaiting_confirmation"  # type: ignore[index]
    assert worker.accept(mv1, person(desk.owner)).status == "confirmed"
    assert worker.workbook_state(desk.file) == ("active", mv1, [])
    mv2 = worker.save(desk.file, desk.fv[5], model(desk, 5))
    assert worker.workbook_state(desk.file)[0] == "drift_hold"  # type: ignore[index]
    with pytest.raises(ReviewRefused):
        worker.accept(mv2, person(desk.approver))
    with pytest.raises(ReviewRefused, match="not the current"):
        worker.accept(mv1, person(desk.owner))
    assert worker.accept(mv2, person(desk.owner)).status == "confirmed"
    assert worker.workbook_state(desk.file) == ("active", mv2, [])
    assert worker.get(desk.file, mv1).status == "superseded"  # type: ignore[union-attr]
    accepted = [e for e in events(engines["owner"], desk.desk) if e.data.get("entity") == "model"]
    assert [(e.data["item_id"], e.actor.id) for e in accepted] == [(mv1, desk.owner), (mv2, desk.owner)]


def test_versions_are_immutable(engines: dict[str, Any], desk: Desk, worker: PgModelStore) -> None:
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))
    from desk.store.models import as_service

    with as_service(engines["worker"], desk.desk) as c:
        row = worker._row(c, mv1, lock=True)
        tampered = dict(row.model)
        tampered["tables"] = [dict(t, name="x") for t in tampered["tables"]]
        with pytest.raises(ModelStoreError, match="immutable"):
            worker._set_review_fields(c, row, tampered)
    # a save with a wrong desk or file version is refused
    with pytest.raises(ModelStoreError):
        worker.save(desk.file, desk.fv[2], model(desk, 1))
    other = history_model(1, file_id=desk.file, desk_id="dsk_other", version_id=desk.fv[1])
    with pytest.raises(ModelStoreError, match="desk"):
        worker.save(desk.file, desk.fv[1], other)


def test_audit_failure_rolls_the_change_back(
    engines: dict[str, Any], desk: Desk, worker: PgModelStore
) -> None:
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))

    class Broken:
        def append(self, event: Event) -> int:
            raise RuntimeError("audit down")

        def verify(self, *a: Any) -> Any: ...

        def checkpoint(self) -> Any: ...

    broken = PgModelStore(engines["worker"], desk.desk, audit=Broken())  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="audit down"):
        broken.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.owner))
    with pytest.raises(RuntimeError, match="audit down"):
        broken.review(mv1, ItemRef("table", "po"), ItemStatus.confirmed, person(desk.owner))
    with pytest.raises(RuntimeError, match="audit down"):
        broken.save(desk.file, desk.fv[5], model(desk, 5))
    m = worker.get(desk.file)
    assert m is not None and m.id == mv1
    assert next(r for r in m.rules if r.id == "rul_r01").status == ItemStatus.inferred
    assert next(t for t in m.tables if t.id == "po").review is None
    assert len(worker.versions(desk.file)) == 1


# ---------------------------------------------------------------------------
# Person path and row security
# ---------------------------------------------------------------------------


def test_owner_reviews_rules_through_the_app_role(
    engines: dict[str, Any], desk: Desk, worker: PgModelStore
) -> None:
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))
    app = PgModelStore(engines["app"], desk.desk, person=(desk.owner, []))  # type: ignore[arg-type]
    m = app.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.owner))
    r = next(r for r in m.rules if r.id == "rul_r01")
    assert r.status == ItemStatus.confirmed and r.review is not None and r.review.by.id == desk.owner  # type: ignore[union-attr]
    with engines["owner"].connect() as c:
        row = c.execute(
            text(
                "SELECT status, reviewed_by_id FROM model_rules WHERE model_version_id = :mv AND rule_id = 'rul_r01'"
            ),
            {"mv": mv1},
        ).one()
    assert tuple(row) == ("confirmed", desk.owner)
    # it is the same state the service sees, and it is carried into the next version
    res = worker.save_detailed(desk.file, desk.fv[5], model(desk, 5))
    assert ItemRef("rule", "rul_r01") in res.carried
    last = events(engines["owner"], desk.desk)
    assert ("model.item_reviewed", "person", "rule", "rul_r01", "confirmed") in kinds(last)
    # the app reads models of its desk
    assert app.get(desk.file) is not None and app.get(desk.file).id == res.model_version_id  # type: ignore[union-attr]


def test_person_path_refusals(engines: dict[str, Any], desk: Desk, worker: PgModelStore) -> None:
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))
    owner_app = PgModelStore(engines["app"], desk.desk, person=(desk.owner, []))  # type: ignore[arg-type]
    with pytest.raises(ReviewRefused, match="rules only"):
        owner_app.review(mv1, ItemRef("table", "po"), ItemStatus.confirmed, person(desk.owner))
    with pytest.raises(ReviewRefused, match="themself"):
        owner_app.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.approver))
    with pytest.raises(ReviewRefused, match="note"):
        owner_app.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.owner), note="x")
    for call in (
        lambda: owner_app.save(desk.file, desk.fv[2], model(desk, 2)),
        lambda: owner_app.accept(mv1, person(desk.owner)),
    ):
        with pytest.raises(ReviewRefused, match="service operation"):
            call()
    # a member without the owner role: row security leaves the row untouched
    approver_app = PgModelStore(engines["app"], desk.desk, person=(desk.approver, []))  # type: ignore[arg-type]
    with pytest.raises(ReviewRefused, match="not updated"):
        approver_app.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(desk.approver))
    m = worker.get(desk.file)
    assert m is not None and next(r for r in m.rules if r.id == "rul_r01").status == ItemStatus.inferred
    # and the app role cannot write a version's document by hand
    from desk.store.models import acting_as

    with pytest.raises(DBAPIError), acting_as(engines["app"], desk.owner) as c:
        c.execute(text("UPDATE model_versions SET model = '{}'::jsonb WHERE id = :id"), {"id": mv1})


def test_row_security_between_desks(engines: dict[str, Any], desk: Desk, worker: PgModelStore) -> None:
    other = _seed(engines["owner"], "x")
    mv1 = worker.save(desk.file, desk.fv[1], model(desk, 1))
    # the other desk's worker and its owner see nothing of this desk's models
    other_worker = PgModelStore(engines["worker"], other.desk)  # type: ignore[arg-type]
    other_app = PgModelStore(engines["app"], other.desk, person=(other.owner, []))  # type: ignore[arg-type]
    cross_app = PgModelStore(engines["app"], desk.desk, person=(other.owner, []))  # type: ignore[arg-type]
    for st in (other_worker, other_app, cross_app):
        assert st.get(desk.file) is None
        assert st.get(desk.file, mv1) is None
        assert st.versions(desk.file) == []
    with pytest.raises(NotFound):
        other_worker.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(other.owner))
    with pytest.raises(NotFound):
        cross_app.review(mv1, ItemRef("rule", "rul_r01"), ItemStatus.confirmed, person(other.owner))
    # a worker scoped to the other desk cannot save into this desk's workbook
    wrong = history_model(1, file_id=desk.file, desk_id=other.desk, version_id=desk.fv[1])
    with pytest.raises(DBAPIError):
        other_worker.save(desk.file, desk.fv[1], wrong)
    # this desk's own state is untouched
    m = worker.get(desk.file)
    assert m is not None and m.id == mv1 and all(r.status == ItemStatus.inferred for r in m.rules)
    # a person with no desk sees nothing
    nobody = PgModelStore(engines["app"], desk.desk, person=("u-nobody", []))  # type: ignore[arg-type]
    assert nobody.get(desk.file) is None


def test_stored_documents_are_contract_valid(
    engines: dict[str, Any], desk: Desk, worker: PgModelStore
) -> None:
    worker.save(desk.file, desk.fv[1], model(desk, 1))
    worker.save(desk.file, desk.fv[5], model(desk, 5))
    with engines["owner"].connect() as c:
        for (doc,) in c.execute(
            text("SELECT model FROM model_versions WHERE desk_id = :d"), {"d": desk.desk}
        ):
            WorkbookModel.model_validate(doc)
        n = (
            c.execute(
                text(
                    "SELECT count(*) FROM model_rules WHERE desk_id = :d GROUP BY model_version_id ORDER BY 1"
                ),
                {"d": desk.desk},
            )
            .scalars()
            .all()
        )
    assert n == [57, 58]  # rul_r82 arrives with the Incoterm column
    assert json.dumps(worker.get(desk.file).model_dump(mode="json"))  # type: ignore[union-attr]

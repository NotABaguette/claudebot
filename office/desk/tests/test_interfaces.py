"""P00: the interface stubs exist, are Protocols, and the package skeleton imports."""

import importlib
import typing

import pytest

from desk import interfaces
from desk.types import Lang, Reason, ReasonCode

PLAN_INTERFACES = [
    "Normalizer",
    "CellSource",
    "WorkbookReader",
    "Patcher",
    "Recalculator",
    "PrecedentTracer",
    "FormulaParser",
    "DependencyGraph",
    "RuleEvaluator",
    "ModelStore",
    "ImpactAnalyzer",
    "Differ",
    "Prover",
    "EvidenceStore",
    "AuditLog",
    "ModelClient",
    "Reader",
    "LibraryClient",
    "Queue",
    "Identity",
    "IdentityAdmin",
]


@pytest.mark.parametrize("name", PLAN_INTERFACES)
def test_interface_is_a_runtime_checkable_protocol(name: str) -> None:
    proto = getattr(interfaces, name)
    assert getattr(proto, "_is_protocol", False), name
    assert getattr(proto, "_is_runtime_protocol", False), name
    assert proto.__doc__, name


def test_signatures_resolve() -> None:
    for name in PLAN_INTERFACES:
        proto = getattr(interfaces, name)
        for attr, member in vars(proto).items():
            if callable(member) and not attr.startswith("_"):
                typing.get_type_hints(member, globalns=vars(interfaces))


@pytest.mark.parametrize(
    "module",
    [
        "normalize",
        "xlsx",
        "model",
        "pdf",
        "store",
        "nc",
        "llm",
        "desks",
        "pipeline",
        "ledger",
        "quality",
        "api",
        "mcp",
    ],
)
def test_subpackage_skeleton_imports(module: str) -> None:
    importlib.import_module(f"desk.{module}")


def test_typed_errors_carry_a_reason() -> None:
    from desk.types import Reason, ReasonCode

    err = interfaces.LibraryConflict(Reason(code=ReasonCode.file_changed_since_base, message="ETag changed"))
    assert err.reason.code == ReasonCode.file_changed_since_base
    assert isinstance(err, interfaces.DeskError)


# --- contract 1.1.0 (P01) -------------------------------------------------------------------------


def test_identity_protocol_has_the_plan_calls() -> None:
    for name in [
        "authenticate",
        "session_create",
        "session_resolve",
        "session_revoke",
        "sessions",
        "get",
        "search",
    ]:
        assert callable(getattr(interfaces.Identity, name)), name
    for name in ["create_user", "update_user", "change_password", "create_group", "set_group_members"]:
        assert callable(getattr(interfaces.IdentityAdmin, name)), name
        assert not hasattr(interfaces.Identity, name), f"{name} is local-only (IdentityAdmin)"
    for err in ["AuthenticationFailed", "TooManyAttempts", "PasswordRejected", "NotInThisEdition"]:
        assert issubclass(getattr(interfaces, err), interfaces.DeskError), err


def test_session_is_what_acting_as_needs_and_nothing_secret() -> None:
    import dataclasses

    names = [f.name for f in dataclasses.fields(interfaces.Session)]
    assert names[:5] == ["sub", "groups", "display_name", "locale", "is_admin"]
    assert not {"cookie", "token", "secret", "password", "hash"} & set(names)
    s = interfaces.Session("usr_a", ("grp_b",), "A", Lang.fa, False, "ses_c")
    new = interfaces.NewSession(s, cookie="q3ZVb2c1bWVzZWNyZXQ")
    assert "q3ZVb2c1bWVzZWNyZXQ" not in repr(new)


class _FakeIdentity:
    def authenticate(self, username: str, password: str, *, address: str | None = None) -> str:
        raise interfaces.AuthenticationFailed(Reason(code=ReasonCode.authentication_failed, message="no"))

    def session_create(self, sub, *, client=None, address=None):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    def session_resolve(self, cookie):  # type: ignore[no-untyped-def]
        return None

    def session_revoke(self, session_id, *, sub=None):  # type: ignore[no-untyped-def]
        return False

    def sessions(self, sub):  # type: ignore[no-untyped-def]
        return []

    def get(self, sub):  # type: ignore[no-untyped-def]
        return None

    def search(self, q, limit=20, kinds=()):  # type: ignore[no-untyped-def]
        return []


def test_a_backend_satisfies_identity_without_admin_calls() -> None:
    backend = _FakeIdentity()
    assert isinstance(backend, interfaces.Identity)
    assert not isinstance(backend, interfaces.IdentityAdmin)


# Accepted 1.1.0 proposals changed these Protocols to what the merged implementations already offer.
IMPLEMENTATIONS = [
    ("Queue", "desk.store.queue", "PgQueue"),
    ("Prover", "desk.xlsx.proof", "PostApplyProver"),
    ("Patcher", "desk.xlsx.patcher", "SurgicalPatcher"),
    ("Recalculator", "desk.xlsx.recalc", "LibreOfficeRecalculator"),
    ("DependencyGraph", "desk.model.graph", "FormulaDependencyGraph"),
    ("RuleEvaluator", "desk.model.rules", "RuleEngine"),
]


@pytest.mark.parametrize(("proto", "module", "cls"), IMPLEMENTATIONS)
def test_merged_implementations_still_satisfy_the_protocols(proto: str, module: str, cls: str) -> None:
    import inspect

    impl = getattr(importlib.import_module(module), cls)
    for attr, member in vars(getattr(interfaces, proto)).items():
        if attr.startswith("_") or not callable(member):
            continue
        assert hasattr(impl, attr), f"{cls} lacks {attr}"
        want = inspect.signature(member).parameters
        have = inspect.signature(getattr(impl, attr)).parameters
        missing = [p for p in want if p not in have]
        assert not missing, f"{cls}.{attr} lacks {missing}"


def test_accepted_dataclass_fields_keep_implementation_subclasses_working() -> None:
    import dataclasses

    from desk.model.formula import ParsedFormulaDetail
    from desk.xlsx.reader import ReadCell

    rec = {f.name for f in dataclasses.fields(interfaces.CellRecord)}
    assert {"array_ref", "formula_kind"} <= rec
    assert {"array_ref", "formula_kind", "serial"} <= {f.name for f in dataclasses.fields(ReadCell)}
    assert {"spill", "approximate", "unresolved"} <= {f.name for f in dataclasses.fields(interfaces.Ref)}
    pf = {f.name for f in dataclasses.fields(interfaces.ParsedFormula)}
    assert {"dynamic_kinds", "error_code"} <= pf
    assert {"error_code", "details"} <= {f.name for f in dataclasses.fields(ParsedFormulaDetail)}

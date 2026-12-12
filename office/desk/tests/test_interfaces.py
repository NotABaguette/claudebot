"""P00: the interface stubs exist, are Protocols, and the package skeleton imports."""

import importlib
import typing

import pytest

from desk import interfaces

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

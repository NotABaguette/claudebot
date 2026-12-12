"""Forge Office wire contracts (package P00).

Every shape that crosses a package, process or network boundary is defined here
as a pydantic v2 model. The JSON Schemas in ``office/contracts/*.schema.json``,
``office/contracts/openapi.yaml``, ``office/contracts/mcp_tools.json`` and the
TypeScript types in ``server/web/src/office/contract.gen.ts`` are all generated from
this module (``uv run python -m desk.contractgen``) and a test fails if the
committed files drift from it.

Conventions (see ``office/contracts/README.md`` for the full list):

* JSON field names are ``snake_case`` English. Text as written in a workbook or
  document (Persian, Arabic, English) is kept verbatim in ``raw``/``header``/
  ``as_written`` style fields and is never normalised in place.
* Money and other exact numbers travel as decimal strings (``"1250.75"``),
  never as JSON floats. Ratios and confidences are JSON numbers in [0, 1].
* Timestamps are RFC 3339 with an explicit offset; dates are ISO Gregorian.
* Identifiers carry a type prefix (``dsk_``, ``cs_``, ``fv_`` ...). Model-local
  identifiers (tables, columns, keys, links, regions) are ASCII slugs that stay
  stable across model versions while the item is unchanged.
* Bots address rows by table id and key, never by cell, except ``set_cell``.
* All objects reject unknown fields (``additionalProperties: false``).

Changing anything here is a contract change: propose it in
``office/contracts/CHANGES.md`` first.
"""

from __future__ import annotations

import datetime as _dt
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, TypeAliasType

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StringConstraints,
    WithJsonSchema,
    model_validator,
)

CONTRACT_VERSION = "1.1.0"
"""Semantic version of the whole contract set. Additive changes bump the minor."""

SCHEMA_VERSION = 1
"""Value of ``schema_version`` in every top-level document of this contract version."""


def d(description: str, **kwargs: Any) -> Any:
    """Field with a mandatory description (every contract field is documented)."""
    return Field(description=description, **kwargs)


class Contract(BaseModel):
    """Base class of every contract model: strict about unknown fields."""

    model_config = ConfigDict(extra="forbid", populate_by_name=False, validate_default=False)


# ---------------------------------------------------------------------------
# Primitive types
# ---------------------------------------------------------------------------

DECIMAL_PATTERN = r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$"


def _decimal_in(v: Any) -> Any:
    if isinstance(v, Decimal):
        return v
    if isinstance(v, str):
        import re

        if not re.fullmatch(DECIMAL_PATTERN, v):
            raise ValueError("decimal strings look like '-1234.50': ASCII digits, optional sign and point")
        return Decimal(v)
    raise ValueError('exact numbers travel as decimal strings, e.g. "1250.75"')


DecimalStr = TypeAliasType(
    "DecimalStr",
    Annotated[
        Decimal,
        BeforeValidator(_decimal_in),
        PlainSerializer(lambda v: format(v, "f"), return_type=str, when_used="json"),
        WithJsonSchema(
            {
                "type": "string",
                "pattern": DECIMAL_PATTERN,
                "description": 'Exact decimal number as a string with ASCII digits, e.g. "-1250.75". '
                "Never a JSON float.",
            }
        ),
    ],
)

Sha256 = TypeAliasType(
    "Sha256",
    Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")],
)

Slug = TypeAliasType(
    "Slug",
    Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")],
)
"""Model-local identifier (table, column, key, link, region, unresolved item)."""


def _id(prefix: str) -> Any:
    return Annotated[str, StringConstraints(pattern=rf"^{prefix}_[0-9A-Za-z][0-9A-Za-z_-]{{0,63}}$")]


DeskId = TypeAliasType("DeskId", _id("dsk"))
FolderId = TypeAliasType("FolderId", _id("fld"))
FileId = TypeAliasType("FileId", _id("fil"))
FileVersionId = TypeAliasType("FileVersionId", _id("fv"))
ModelVersionId = TypeAliasType("ModelVersionId", _id("mv"))
RuleId = TypeAliasType("RuleId", _id("rul"))
ChangeSetId = TypeAliasType("ChangeSetId", _id("cs"))
ImpactReportId = TypeAliasType("ImpactReportId", _id("imp"))
CheckResultId = TypeAliasType("CheckResultId", _id("chk"))
DecisionId = TypeAliasType("DecisionId", _id("dec"))
FindingId = TypeAliasType("FindingId", _id("fnd"))
CitationId = TypeAliasType("CitationId", _id("cit"))
ExtractionId = TypeAliasType("ExtractionId", _id("ext"))
EmployeeId = TypeAliasType("EmployeeId", _id("emp"))
EventId = TypeAliasType("EventId", _id("evt"))
EvalExampleId = TypeAliasType("EvalExampleId", _id("evx"))
ShadowComparisonId = TypeAliasType("ShadowComparisonId", _id("shc"))
HumanChangeId = TypeAliasType("HumanChangeId", _id("hch"))
WorkItemId = TypeAliasType("WorkItemId", _id("itm"))
CheckoutId = TypeAliasType("CheckoutId", _id("cko"))
ForgeInstanceId = TypeAliasType("ForgeInstanceId", _id("fgi"))
UserId = TypeAliasType("UserId", _id("usr"))
GroupId = TypeAliasType("GroupId", _id("grp"))
FeedbackId = TypeAliasType("FeedbackId", _id("fbk"))
SessionId = TypeAliasType("SessionId", _id("ses"))

A1_CELL = r"\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6}"
CellRef = TypeAliasType("CellRef", Annotated[str, StringConstraints(pattern=rf"^{A1_CELL}$")])
RangeRef = TypeAliasType(
    "RangeRef",
    Annotated[
        str,
        StringConstraints(
            pattern=rf"^({A1_CELL}(:{A1_CELL})?|\$?[A-Z]{{1,3}}:\$?[A-Z]{{1,3}}|\$?[1-9][0-9]{{0,6}}:\$?[1-9][0-9]{{0,6}})$"
        ),
    ],
)
SheetName = TypeAliasType("SheetName", Annotated[str, StringConstraints(min_length=1, max_length=31)])

Expression = TypeAliasType("Expression", Annotated[str, StringConstraints(min_length=1, max_length=500)])
"""Row expression in the rule grammar (see ``Rule``)."""

Condition = TypeAliasType("Condition", Annotated[str, StringConstraints(min_length=1, max_length=500)])
"""Row condition in the rule grammar (see ``Rule``)."""

Flag = TypeAliasType("Flag", Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")])
"""Normalisation flag. Known values: ambiguous_slash, mixed_digit_sets, persian_digits, arabic_digits,
bidi_stripped, toman_converted, multiplier_applied, negative_parentheses, trailing_minus, unparseable,
ambiguous_calendar, future_date, checksum_failed, lookalike_characters, half_space_removed."""

TaskType = TypeAliasType("TaskType", Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")])
"""Kind of work for autonomy accounting, e.g. invoice_entry, payment_entry, filing, status_update."""

Currency = TypeAliasType("Currency", Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")])
"""ISO 4217 code, e.g. AED, IRR, USD. Toman is a display unit of IRR, not a currency."""

Ratio = TypeAliasType("Ratio", Annotated[float, Field(ge=0.0, le=1.0)])

JsonScalar = TypeAliasType("JsonScalar", str | int | bool | None)
"""A JSON scalar other than a float (exact numbers are decimal strings)."""

# --- Library paths and file names -------------------------------------------
# One rule set for every library path and file name, written as a single regular expression that means
# the same in pydantic (Rust regex), Python ``re``, ECMAScript and the JSON Schema validators built on them:
# no lookaround, only ``\xHH`` and ``\uHHHH`` escapes. A segment (a file or folder name) is 1-255 characters,
# is not '.' or '..', and contains no '/', no '\', no C0/C1 control character (U+0000-U+001F, U+007F-U+009F)
# and no bidirectional embedding, override or isolate (U+202A-U+202E, U+2066-U+2069: they make a name display
# differently from what it is). A path is 1 or more segments joined by single '/', at most 1024 characters,
# with no leading or trailing '/'. The text must already be in Unicode NFC: non-NFC input is REJECTED, not
# normalised, so the string a client sent is exactly the string the server checks, stores and audits.
# Schema validation is not the security boundary: at apply and read time the server canonicalises the path
# again and checks it lies inside the desk's attached folder (see LibraryClient in desk/interfaces.py).

PATH_SEGMENT_FORBIDDEN = r"/\\\x00-\x1f\x7f-\x9f‪-‮⁦-⁩"
_SEG_CHAR = rf"[^{PATH_SEGMENT_FORBIDDEN}]"
_SEG_FIRST = rf"[^{PATH_SEGMENT_FORBIDDEN}.]"
PATH_SEGMENT = (
    rf"(?:{_SEG_FIRST}{_SEG_CHAR}{{0,254}}|\.{_SEG_FIRST}{_SEG_CHAR}{{0,253}}|\.\.{_SEG_CHAR}{{1,253}})"
)
"""One path segment: 1-255 allowed characters, not '.' or '..' (no lookaround, so every engine agrees)."""
FILE_NAME_PATTERN = rf"^{PATH_SEGMENT}$"
LIBRARY_PATH_PATTERN = rf"^{PATH_SEGMENT}(?:/{PATH_SEGMENT})*$"
LIBRARY_PATH_MAX = 1024


def _check_library_text(v: str) -> str:
    """Rules a regular expression cannot state (or states differently across engines)."""
    import re
    import unicodedata

    # Python's '$' also matches before a final newline; fullmatch here keeps Python callers strict.
    if not re.fullmatch(LIBRARY_PATH_PATTERN, v):
        raise ValueError("not a valid library path or name")
    if unicodedata.normalize("NFC", v) != v:
        raise ValueError("library paths and names must be in Unicode NFC; normalise before sending")
    return v


def _check_nfc(v: str) -> str:
    import unicodedata

    if unicodedata.normalize("NFC", v) != v:
        raise ValueError("text must be in Unicode NFC; normalise before sending")
    return v


LibraryPath = TypeAliasType(
    "LibraryPath",
    Annotated[
        str,
        StringConstraints(pattern=LIBRARY_PATH_PATTERN, min_length=1, max_length=LIBRARY_PATH_MAX),
        AfterValidator(_check_library_text),
        Field(json_schema_extra={"x-unicode-normalization": "NFC"}),
    ],
)
"""Relative library path: '/'-separated segments, no '.', '..' or empty segment, no leading or trailing
'/', no backslash, control or bidi-control character, NFC, at most 1024 characters, 255 per segment."""

FileName = TypeAliasType(
    "FileName",
    Annotated[
        str,
        StringConstraints(pattern=FILE_NAME_PATTERN, min_length=1, max_length=255),
        AfterValidator(_check_library_text),
        Field(json_schema_extra={"x-unicode-normalization": "NFC"}),
    ],
)
"""One file or folder name: a single LibraryPath segment."""

MediaType = TypeAliasType(
    "MediaType",
    Annotated[
        str,
        StringConstraints(
            pattern=r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,63}$", max_length=127
        ),
    ],
)

Tag = TypeAliasType(
    "Tag",
    Annotated[
        str,
        StringConstraints(pattern=r"^[^\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]{1,64}$"),
        AfterValidator(_check_nfc),
    ],
)

Cursor = TypeAliasType("Cursor", Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,512}$")])

PrincipalRef = TypeAliasType(
    "PrincipalRef",
    Annotated[str, StringConstraints(pattern=r"^[^\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]{1,256}$")],
)

# --- People, sign-in and the owner's lists (contract 1.1.0) -----------------------------------------

Username = TypeAliasType(
    "Username", Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._@-]{0,127}$")]
)
GroupName = TypeAliasType(
    "GroupName",
    Annotated[
        str,
        StringConstraints(pattern=r"^[^\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]{1,128}$"),
        AfterValidator(_check_nfc),
    ],
)
Email = TypeAliasType(
    "Email",
    Annotated[
        str,
        StringConstraints(pattern=r"^[^\s@\x00-\x1f\x7f]{1,64}@[^\s@\x00-\x1f\x7f]{1,255}$", max_length=320),
    ],
)
Password = TypeAliasType(
    "Password",
    Annotated[
        str,
        StringConstraints(min_length=1, max_length=1024),
        Field(json_schema_extra={"writeOnly": True, "format": "password"}),
    ],
)
NewPassword = TypeAliasType(
    "NewPassword",
    Annotated[
        str,
        StringConstraints(min_length=12, max_length=1024),
        Field(json_schema_extra={"writeOnly": True, "format": "password"}),
    ],
)
SearchText = TypeAliasType(
    "SearchText",
    Annotated[
        str,
        StringConstraints(pattern=r"^[^\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]{1,100}$"),
        AfterValidator(_check_nfc),
    ],
)
ScreenId = TypeAliasType(
    "ScreenId",
    Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+){0,7}$", max_length=128)],
)
AppVersion = TypeAliasType(
    "AppVersion", Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")]
)
JobKind = TypeAliasType(
    "JobKind",
    Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){0,3}$", max_length=64)],
)
RouteTemplate = TypeAliasType(
    "RouteTemplate", Annotated[str, StringConstraints(pattern=r"^/[A-Za-z0-9_{}/.-]{0,255}$")]
)

_TYPE_ALIAS_DOCS: dict[str, str] = {
    "DecimalStr": 'Exact decimal number as a string with ASCII digits, e.g. "-1250.75". Never a JSON float.',
    "Sha256": "Lower-case hex SHA-256 of exact bytes.",
    "Slug": "Model-local identifier: ASCII lower-case slug, stable across model versions while the item is unchanged.",
    "DeskId": "Desk identifier (prefix dsk_).",
    "FolderId": "Attached-folder identifier (prefix fld_).",
    "FileId": "Library file identifier (prefix fil_); stable across moves, renames and versions.",
    "FileVersionId": "Identifier of one stored version of a library file (prefix fv_).",
    "ModelVersionId": "Identifier of one workbook model version (prefix mv_).",
    "RuleId": "Rule identifier (prefix rul_), derived from the rule's content so it survives re-discovery.",
    "ChangeSetId": "Change set identifier (prefix cs_).",
    "ImpactReportId": "Impact report identifier (prefix imp_).",
    "CheckResultId": "Check result identifier (prefix chk_).",
    "DecisionId": "Decision identifier (prefix dec_).",
    "FindingId": "Finding identifier (prefix fnd_).",
    "CitationId": "Citation identifier (prefix cit_).",
    "ExtractionId": "Extraction identifier (prefix ext_).",
    "EmployeeId": "AI employee identifier (prefix emp_).",
    "EventId": "Event identifier (prefix evt_).",
    "EvalExampleId": "Evaluation example identifier (prefix evx_).",
    "ShadowComparisonId": "Shadow comparison identifier (prefix shc_).",
    "HumanChangeId": "Human change identifier (prefix hch_).",
    "WorkItemId": "Work item identifier (prefix itm_).",
    "CheckoutId": "One-time checkout (download) identifier (prefix cko_).",
    "ForgeInstanceId": "Registered Forge instance identifier (prefix fgi_).",
    "UserId": "A person's internal subject id (prefix usr_). Given at account creation and never changed; external "
    "identities (Keycloak, Active Directory) are linked to it later, so approvals and the audit chain never need "
    "rewriting.",
    "GroupId": "Group identifier (prefix grp_): a local group in the one-package edition; later mapped to a "
    "directory group.",
    "FeedbackId": "Feedback item identifier (prefix fbk_).",
    "SessionId": "Public handle of a sign-in session (prefix ses_), used to list and revoke sessions. Never the "
    "session secret: that travels only in the __Host-office_session cookie.",
    "Username": "Sign-in name: lower-case ASCII letters, digits and . _ @ -, at most 128 characters.",
    "GroupName": "Group name, any script, 1-128 characters, no control or bidi-control character, Unicode NFC.",
    "Email": "E-mail address (shape checked only).",
    "Password": "A password as typed. Request bodies only: never in any response, log, event or export.",
    "NewPassword": "A new password of at least 12 characters. Request bodies only: never in any response, log, "
    "event or export.",
    "SearchText": "Words to search for (any script), 1-100 characters, no control or bidi-control character, NFC.",
    "ScreenId": "Office screen identifier, dotted slug, e.g. decisions.review or library.",
    "AppVersion": "Version label of the app or service, e.g. 1.1.0 or 2026.12.12-3.",
    "JobKind": "Queue job kind, dotted slug, e.g. workbook.onboard or change_set.apply.",
    "RouteTemplate": "API route template without ids, e.g. /api/v1/desks/{desk_id}/files/{file_id}.",
    "CellRef": "A1 cell reference, optionally absolute, e.g. B7 or $B$7.",
    "RangeRef": "A1 cell or range reference, whole column (A:C) or whole row (3:5).",
    "SheetName": "Worksheet name exactly as in the workbook (any script, at most 31 characters).",
    "Expression": "Row expression in the rule grammar documented on Rule, over column ids of the rule's table.",
    "Condition": "Row condition in the rule grammar documented on Rule.",
    "Flag": "Normalisation flag slug. Known values: ambiguous_slash, mixed_digit_sets, persian_digits, "
    "arabic_digits, bidi_stripped, toman_converted, multiplier_applied, negative_parentheses, trailing_minus, "
    "unparseable, ambiguous_calendar, future_date, checksum_failed, lookalike_characters, half_space_removed.",
    "TaskType": "Kind of work, used for autonomy per workbook and task type, e.g. invoice_entry, filing.",
    "Currency": "ISO 4217 currency code, e.g. AED, IRR, USD. Toman is a display unit of IRR (x10), not a currency.",
    "Ratio": "Fraction in [0, 1].",
    "JsonScalar": "A JSON string, integer, boolean or null (exact decimals travel as strings).",
    "LibraryPath": "Relative library path: '/'-separated segments (each a FileName), no leading or trailing '/', "
    "no empty, '.' or '..' segment, no backslash, no control character (U+0000-U+001F, U+007F-U+009F), no "
    "bidi embedding/override/isolate (U+202A-U+202E, U+2066-U+2069), Unicode NFC (non-NFC is rejected, never "
    "normalised), at most 1024 characters. Not a security boundary on its own: the server canonicalises it "
    "again and checks containment under the desk's folder root before any library access.",
    "FileName": "One file or folder name: a single LibraryPath segment of 1-255 characters, not '.' or '..', "
    "no '/', backslash, control or bidi-control character, Unicode NFC (non-NFC is rejected).",
    "MediaType": "Media type type/subtype in lower case without parameters, e.g. text/csv. Informational: "
    "the server sniffs content itself and never trusts this for handling.",
    "Tag": "Collaborative tag: 1-64 characters, no control or bidi-control character, Unicode NFC.",
    "Cursor": "Opaque page cursor issued by the server (base64url, at most 512 characters).",
    "PrincipalRef": "Internal subject id (usr_...) of a person, or group id (grp_...), as stored by the server; "
    "no control characters. External identities (a Keycloak subject, a directory group path) are linked to these "
    "ids and never replace them.",
}


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class Lang(StrEnum):
    """User interface and text language: English, Persian (Farsi) or Arabic."""

    en = "en"
    fa = "fa"
    ar = "ar"


class ItemStatus(StrEnum):
    """Review state of a workbook-model item or rule. inferred: discovered, not yet reviewed;
    confirmed: a person accepted it (enforced, blocks violations); rejected: a person said it is
    wrong (ignored); waived: true but not enforced (kept for information)."""

    inferred = "inferred"
    confirmed = "confirmed"
    rejected = "rejected"
    waived = "waived"


class ActorKind(StrEnum):
    """Who did something: a person, an AI employee, or the Desk service itself."""

    person = "person"
    ai_employee = "ai_employee"
    service = "service"


class PrincipalKind(StrEnum):
    """A single user (internal subject id usr_...) or a group: a local group (grp_...) in the one-package
    edition, a directory group (Active Directory through Keycloak) later."""

    user = "user"
    group = "group"


class Engine(StrEnum):
    """Calculation engine: LibreOffice headless (UNO) or Aspose.Cells."""

    libreoffice = "libreoffice"
    aspose = "aspose"


class ValueSource(StrEnum):
    """Where a cell value came from: cached in the file, or recalculated by an engine."""

    cached = "cached"
    libreoffice = "libreoffice"
    aspose = "aspose"


class ExcelError(StrEnum):
    """Excel error values."""

    null = "#NULL!"
    div0 = "#DIV/0!"
    value = "#VALUE!"
    ref = "#REF!"
    name = "#NAME?"
    num = "#NUM!"
    na = "#N/A"
    getting_data = "#GETTING_DATA"
    spill = "#SPILL!"
    calc = "#CALC!"
    field = "#FIELD!"
    blocked = "#BLOCKED!"
    connect = "#CONNECT!"
    busy = "#BUSY!"
    unknown = "#UNKNOWN!"


class Calendar(StrEnum):
    """Calendar of a date as written. hijri means Umm al-Qura. unknown: could not be decided (never guessed)."""

    gregorian = "gregorian"
    jalali = "jalali"
    hijri = "hijri"
    unknown = "unknown"


class DigitSet(StrEnum):
    """Digits used in stored text: ASCII, Persian (U+06F0-06F9), Arabic-Indic (U+0660-0669), mixed or none."""

    ascii = "ascii"
    persian = "persian"
    arabic_indic = "arabic_indic"
    mixed = "mixed"
    none = "none"


class ModelAlias(StrEnum):
    """Model gateway alias (LiteLLM), by function."""

    fast = "fast"
    build = "build"
    deep = "deep"
    check = "check"
    vlm = "vlm"
    embed = "embed"
    rerank = "rerank"


class ReaderEngine(StrEnum):
    """Document reader: the PDF text layer, reader A (PaddleOCR-VL), reader B (Qwen-VL), reader C (ABBYY
    FineReader Engine), reader D (Tesseract), or a person who resolved a dispute."""

    text_layer = "text_layer"
    paddleocr_vl = "paddleocr_vl"
    qwen_vl = "qwen_vl"
    abbyy = "abbyy"
    tesseract = "tesseract"
    person = "person"


class DataKind(StrEnum):
    """Kind of data a figure was computed on. Only production figures may be called accuracy."""

    production = "production"
    synthetic = "synthetic"
    public = "public"


class Tier(StrEnum):
    """Risk tier of a change set. T0: applied then sampled; T1: batch review; T2: one approver;
    T3: two approvers and a typed key figure."""

    T0 = "T0"
    T1 = "T1"
    T2 = "T2"
    T3 = "T3"


class AutonomyLevel(StrEnum):
    """Autonomy ladder per workbook and task type (DESIGN section 5)."""

    shadow = "shadow"
    assisted = "assisted"
    batch = "batch"
    auto = "auto"


class AiRole(StrEnum):
    """Role of an AI employee in a desk team."""

    desk_manager = "desk_manager"
    intake_clerk = "intake_clerk"
    bookkeeper = "bookkeeper"
    reconciler = "reconciler"
    archivist = "archivist"


class DeskRole(StrEnum):
    """Role of a person or group on a desk."""

    owner = "owner"
    approver = "approver"
    second_approver = "second_approver"
    member = "member"
    ai_supervisor = "ai_supervisor"


class ReasonCode(StrEnum):
    """Machine-readable reason. Used for op issues, check failures, tier reasons, rejections and holds.
    The Desk app translates each code; adding a code is an additive contract change."""

    # resolving operations (X6)
    unknown_file = "unknown_file"
    file_not_in_desk = "file_not_in_desk"
    base_version_mismatch = "base_version_mismatch"
    workbook_not_onboarded = "workbook_not_onboarded"
    workbook_read_only_for_ai = "workbook_read_only_for_ai"
    model_not_confirmed = "model_not_confirmed"
    table_held_for_drift = "table_held_for_drift"
    unknown_table = "unknown_table"
    unknown_column = "unknown_column"
    unknown_key = "unknown_key"
    duplicate_key = "duplicate_key"
    key_columns_missing = "key_columns_missing"
    calculated_column = "calculated_column"
    not_input_cell = "not_input_cell"
    formula_cell = "formula_cell"
    merged_non_anchor = "merged_non_anchor"
    missing_sheet = "missing_sheet"
    type_mismatch = "type_mismatch"
    unparseable_value = "unparseable_value"
    calendar_mismatch = "calendar_mismatch"
    ambiguous_calendar = "ambiguous_calendar"
    unit_mismatch = "unit_mismatch"
    currency_mismatch = "currency_mismatch"
    digit_set_mismatch = "digit_set_mismatch"
    required_missing = "required_missing"
    op_not_allowed = "op_not_allowed"
    folder_outside_desk = "folder_outside_desk"
    name_conflict = "name_conflict"
    file_too_large = "file_too_large"
    unsupported_media_type = "unsupported_media_type"
    # patch and proof (X2, X5)
    patch_failed = "patch_failed"
    proof_extra_cell = "proof_extra_cell"
    proof_missing_cell = "proof_missing_cell"
    proof_formula_changed = "proof_formula_changed"
    proof_style_changed = "proof_style_changed"
    proof_part_changed = "proof_part_changed"
    proof_count_changed = "proof_count_changed"
    proof_value_mismatch = "proof_value_mismatch"
    # impact analysis (W8)
    confirmed_rule_violated = "confirmed_rule_violated"
    unconfirmed_rule_warning = "unconfirmed_rule_warning"
    new_error_value = "new_error_value"
    formula_replaced = "formula_replaced"
    uniformity_broken = "uniformity_broken"
    aggregation_not_covering = "aggregation_not_covering"
    reference_to_empty = "reference_to_empty"
    unresolved_reached = "unresolved_reached"
    engine_disagreement = "engine_disagreement"
    uncomputed_cell = "uncomputed_cell"
    recalc_failed = "recalc_failed"
    linked_file_missing = "linked_file_missing"
    # hygiene (X6)
    protection_changed = "protection_changed"
    new_external_link = "new_external_link"
    new_macro = "new_macro"
    new_volatile_function = "new_volatile_function"
    data_leaking_function = "data_leaking_function"
    defined_names_changed = "defined_names_changed"
    # evidence and checker (C1, C2)
    missing_evidence = "missing_evidence"
    citation_not_found = "citation_not_found"
    citation_value_mismatch = "citation_value_mismatch"
    evidence_outside_desk = "evidence_outside_desk"
    checker_disagrees = "checker_disagrees"
    checker_cannot_tell = "checker_cannot_tell"
    checker_failed = "checker_failed"
    # tiering (C1)
    above_m1 = "above_m1"
    above_m2 = "above_m2"
    closed_period = "closed_period"
    bulk_above_n = "bulk_above_n"
    shadow_workbook = "shadow_workbook"
    autonomy_level = "autonomy_level"
    file_operation = "file_operation"
    # applying (C4)
    file_changed_since_base = "file_changed_since_base"
    file_locked = "file_locked"
    file_open_in_editor = "file_open_in_editor"
    rebased = "rebased"
    apply_failed = "apply_failed"
    proof_failed_after_apply = "proof_failed_after_apply"
    employee_stopped = "employee_stopped"
    rate_limited = "rate_limited"
    # library paths, folder access and identity (security)
    invalid_library_path = "invalid_library_path"
    path_outside_folder = "path_outside_folder"
    folder_access_denied = "folder_access_denied"
    instruction_not_found = "instruction_not_found"
    # lifecycle and diff
    max_resubmissions = "max_resubmissions"
    superseded = "superseded"
    cancelled_by_person = "cancelled_by_person"
    lookalike_characters = "lookalike_characters"
    digits_as_text = "digits_as_text"
    model_drift = "model_drift"
    after_the_fact_error = "after_the_fact_error"
    unreplayed_change = "unreplayed_change"
    insufficient_evidence = "insufficient_evidence"
    # contract 1.1.0: the one-package edition, sign-in and the owner's lists (P01)
    not_in_this_edition = "not_in_this_edition"
    authentication_failed = "authentication_failed"
    password_policy = "password_policy"
    range_too_large = "range_too_large"
    maintenance_mode = "maintenance_mode"
    # contract 1.1.0: accepted proposals of the merged packages (CHANGES.md)
    impact_limit_exceeded = "impact_limit_exceeded"
    diff_limit_exceeded = "diff_limit_exceeded"
    graph_limit_exceeded = "graph_limit_exceeded"
    recalc_timeout = "recalc_timeout"
    engine_unavailable = "engine_unavailable"
    new_hidden_sheet = "new_hidden_sheet"
    invalid_rule = "invalid_rule"
    audit_chain_broken = "audit_chain_broken"
    evidence_integrity_failed = "evidence_integrity_failed"
    unsafe_file = "unsafe_file"
    locked_cell = "locked_cell"
    array_formula_range = "array_formula_range"
    table_structure_cell = "table_structure_cell"
    pivot_table_cell = "pivot_table_cell"
    ambiguous_op = "ambiguous_op"
    unsafe_package = "unsafe_package"
    url_not_allowed = "url_not_allowed"
    model_output_invalid = "model_output_invalid"
    model_unavailable = "model_unavailable"
    model_context_exceeded = "model_context_exceeded"
    model_auth_failed = "model_auth_failed"
    model_error = "model_error"
    ladder_exhausted = "ladder_exhausted"
    checker_same_family = "checker_same_family"
    pdf_malformed = "pdf_malformed"
    pdf_encrypted = "pdf_encrypted"
    pdf_limit_exceeded = "pdf_limit_exceeded"
    pdf_timeout = "pdf_timeout"


# ---------------------------------------------------------------------------
# Common small shapes
# ---------------------------------------------------------------------------


class LocalizedText(Contract):
    """Text in one or more of the three interface languages. At least one language is present."""

    model_config = ConfigDict(json_schema_extra={"minProperties": 1})

    en: str | None = d("English text.", default=None)
    fa: str | None = d("Persian text.", default=None)
    ar: str | None = d("Arabic text.", default=None)

    @model_validator(mode="after")
    def _one(self) -> LocalizedText:
        if self.en is None and self.fa is None and self.ar is None:
            raise ValueError("LocalizedText needs at least one language")
        return self


class MessageTemplate(Contract):
    """A translatable message: a template key from the Desk app's catalogue plus parameters.
    The app renders it in the user's language using the workbook's own header names in params."""

    key: str = d(
        "Dotted template key, e.g. rule.row_arithmetic or finding.orphan_code.",
        pattern=r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$",
        max_length=128,
    )
    params: dict[str, JsonScalar] = d(
        "Template parameters. Header names and values are given as written in the source.",
        default_factory=dict,
    )


class Principal(Contract):
    """A person or a group, as known to the Desk identity backend."""

    kind: PrincipalKind = d("User or group.")
    id: PrincipalRef = d(
        "Internal subject id (usr_...) for a user; group id (grp_...) for a group. Ids never change; external "
        "identities are linked to them."
    )
    display_name: str | None = d("Name to show, in any script.", default=None)


class Actor(Contract):
    """Who performed an action."""

    kind: ActorKind = d("Person, AI employee or the service.")
    id: PrincipalRef = d(
        "Internal subject id usr_... (person), employee id emp_... (AI employee) or component name (service). "
        "Always filled by the server from the authenticated caller or the stored record, never from bot input."
    )
    display_name: str | None = d("Name to show, in any script.", default=None)


class ModelInfo(Contract):
    """Which model produced something. Pinned so replay can compare like with like."""

    alias: ModelAlias = d("Gateway alias the call went through.")
    model: str = d("Served model name, e.g. GLM-5.3-Flash.", min_length=1)
    family: str = d(
        "Model family used for the checker-family rule, e.g. glm, qwen, deepseek, kimi, gemma.",
        pattern=r"^[a-z][a-z0-9_-]*$",
    )
    weights_sha256: Sha256 | None = d("Hash of the served weights, when known.", default=None)
    prompt_version: str | None = d("Version tag of the prompt or step definition used.", default=None)


class ReaderInfo(Contract):
    """Which document reader produced a reading."""

    engine: ReaderEngine = d("Reader engine.")
    version: str = d("Engine or model version string.", min_length=1)
    family: str = d(
        "Independence family; two readers of one family do not count as independent.", min_length=1
    )


class Reason(Contract):
    """A machine-readable reason with optional location. Also used as the op issue shape (OpIssue)."""

    code: ReasonCode = d("Reason code.")
    message: str = d(
        "Short English explanation for logs and bots; the app translates by code.", max_length=2000
    )
    params: dict[str, JsonScalar] = d(
        "Values the message refers to, e.g. threshold and actual.", default_factory=dict
    )
    op_index: int | None = d(
        "Index of the operation in the change set this concerns, if any.", default=None, ge=0
    )
    row_offset: int | None = d(
        "Index of the row within an append_rows operation, if any.", default=None, ge=0
    )
    column_id: Slug | None = d("Column of the workbook model this concerns, if any.", default=None)
    address: CellAddress | None = d("Cell this concerns, if any.", default=None)
    table_id: Slug | None = d("Table of the workbook model this concerns, if any.", default=None)
    row_key: RowKey | None = d("Row (by key) this concerns, if any.", default=None)


class Support(Contract):
    """How often a rule or link holds: rows (or cells) where it held out of those tested."""

    held: int = d("Number of tested rows where it held.", ge=0)
    tested: int = d("Number of rows tested.", ge=0)

    @model_validator(mode="after")
    def _bounds(self) -> Support:
        if self.held > self.tested:
            raise ValueError("held cannot exceed tested")
        return self


class Review(Contract):
    """A person's review of a model item."""

    status: ItemStatus = d("Review state after this review.")
    by: Actor | None = d("Who reviewed; absent while inferred.", default=None)
    at: AwareDatetime | None = d("When it was reviewed.", default=None)
    edited: bool = d("True if the person edited the item before confirming it.", default=False)
    note: str | None = d("Free-text note by the reviewer.", default=None, max_length=2000)


# ---------------------------------------------------------------------------
# Values and addresses
# ---------------------------------------------------------------------------


class EmptyValue(Contract):
    """An empty cell."""

    type: Literal["empty"] = d("Value type.")


class NumberValue(Contract):
    """A numeric cell value."""

    type: Literal["number"] = d("Value type.")
    value: DecimalStr = d("The number, exact, as a decimal string.")


class TextValue(Contract):
    """A text cell value, exactly as stored (digits and letters untouched)."""

    type: Literal["text"] = d("Value type.")
    value: str = d("The text as stored.", max_length=32767)


class BoolValue(Contract):
    """A boolean cell value."""

    type: Literal["bool"] = d("Value type.")
    value: bool = d("The boolean.")


class DateCellValue(Contract):
    """A date or date-time cell (a serial number with a date format in the file)."""

    type: Literal["date"] = d("Value type.")
    value: str = d(
        "ISO Gregorian date (YYYY-MM-DD) or local date-time (YYYY-MM-DDTHH:MM:SS).",
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(T[0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?)?$",
    )
    serial: DecimalStr | None = d("Excel serial number as stored (1900 date system), if known.", default=None)


class ErrorValue(Contract):
    """An Excel error value."""

    type: Literal["error"] = d("Value type.")
    value: ExcelError = d("The error code.")


CellValue = TypeAliasType(
    "CellValue",
    Annotated[
        EmptyValue | NumberValue | TextValue | BoolValue | DateCellValue | ErrorValue,
        Field(discriminator="type"),
    ],
)


class CellAddress(Contract):
    """One cell. file_id is absent when the workbook is clear from context."""

    file_id: FileId | None = d("Workbook, when not clear from context.", default=None)
    sheet: SheetName = d("Worksheet name as in the workbook.")
    cell: CellRef = d("A1 reference of the cell.")


class RangeAddress(Contract):
    """A cell range, whole column or whole row. file_id is absent when clear from context."""

    file_id: FileId | None = d("Workbook, when not clear from context.", default=None)
    sheet: SheetName = d("Worksheet name as in the workbook.")
    range: RangeRef = d("A1 range, e.g. B2:B1201, C:C or 5:5.")


class Amount(Contract):
    """A parsed amount (N1 parse_amount). raw is always kept; value is None when parsing failed."""

    raw: str = d("The text exactly as written, any script.")
    value: DecimalStr | None = d(
        "Parsed value in the currency's base unit after unit and multiplier were applied "
        "(Toman amounts become Rial x10). None when it could not be parsed; flags say why.",
        default=None,
    )
    currency: Currency | None = d("Currency, if known.", default=None)
    unit: str | None = d("Unit as written or detected, e.g. toman, rial, ریال, درهم.", default=None)
    multiplier: DecimalStr = d(
        "Header multiplier applied (e.g. 1000 for 'in thousands').", default=Decimal("1")
    )
    flags: list[Flag] = d("Normalisation flags raised while parsing.", default_factory=list)


class DateValue(Contract):
    """A parsed date (N2 parse_date). raw is always kept; iso is None when it could not be decided."""

    raw: str = d("The text exactly as written, any script and calendar.")
    iso: _dt.date | None = d("ISO Gregorian date, or None when unknown or ambiguous.", default=None)
    calendar: Calendar = d("Calendar the raw text was written in; unknown when ambiguous.")
    flags: list[Flag] = d("Normalisation flags raised while parsing.", default_factory=list)


class Money(Contract):
    """An exact amount of money in a currency."""

    value: DecimalStr = d("Amount in the currency's base unit.")
    currency: Currency = d("ISO 4217 currency.")


class FileVersionRef(Contract):
    """One exact version of a library file."""

    file_id: FileId = d("Library file.")
    version_id: FileVersionId = d("Version of that file.")
    sha256: Sha256 = d("Hash of the version's bytes.")
    name: FileName | None = d("File name at that version, for display (server-filled).", default=None)
    path: LibraryPath | None = d(
        "Path relative to its attached folder at that version, for display (server-filled).", default=None
    )


class DocumentRef(Contract):
    """A source document (PDF or image) identified by content."""

    sha256: Sha256 = d("Hash of the document bytes; the primary identity of a document.")
    file_id: FileId | None = d("Library file it came from, if any.", default=None)
    version_id: FileVersionId | None = d("Library version it came from, if any.", default=None)
    name: FileName | None = d("File name for display.", default=None)
    pages: int | None = d("Number of pages.", default=None, ge=1)


class Box(Contract):
    """A rectangle on a page in normalised coordinates: fractions of page width and height, origin at the
    top-left of the page as displayed (after the page's rotation)."""

    x0: float = d("Left edge, 0..1.", ge=0.0, le=1.0)
    y0: float = d("Top edge, 0..1.", ge=0.0, le=1.0)
    x1: float = d("Right edge, 0..1, greater than x0.", ge=0.0, le=1.0)
    y1: float = d("Bottom edge, 0..1, greater than y0.", ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _ordered(self) -> Box:
        if not (self.x1 > self.x0 and self.y1 > self.y0):
            raise ValueError("box must have x1 > x0 and y1 > y0")
        return self


RowKey = TypeAliasType("RowKey", Annotated[dict[Slug, str | int], Field(min_length=1)])
"""Row key: key column id to key value as written (matched with folded match keys)."""

_TYPE_ALIAS_DOCS["RowKey"] = (
    "Identifies one row of a table: key column id to the key value as written. Values are matched with "
    "N3 match keys (Persian/Arabic letters and digit sets folded), stored values are never changed."
)
_TYPE_ALIAS_DOCS["CellValue"] = "A typed cell value: empty, number, text, bool, date or error."


# ---------------------------------------------------------------------------
# Citations and extraction (P3)
# ---------------------------------------------------------------------------


class Citation(Contract):
    """Where a value came from: document, page, box and the text as written."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: CitationId = d("Citation id.")
    document: DocumentRef = d("The source document.")
    page: int = d("1-based page number.", ge=1)
    box: Box = d("Region of the value on the page.")
    text_as_written: str = d("The value's text exactly as it appears, any script.")
    normalized: str | None = d(
        "Normalised text (ASCII digits, folded separators), if different.", default=None
    )
    method: Literal["text_layer", "reader_consensus", "classic_reread", "person"] = d(
        "How the value was established: trusted text layer, two readers agreeing, a classic reader "
        "re-reading the crop, or a person resolving a dispute."
    )
    readers: list[ReaderInfo] = d("Readers whose reading supports this value.", default_factory=list)
    crop_sha256: Sha256 | None = d(
        "Evidence-store hash of the cropped region image, if stored.", default=None
    )
    created_at: AwareDatetime = d("When the citation was recorded.")


class TextFieldValue(Contract):
    """A text field value."""

    kind: Literal["text"] = d("Field value kind.")
    value: str = d("The text as written.")


class AmountFieldValue(Contract):
    """An amount field value."""

    kind: Literal["amount"] = d("Field value kind.")
    amount: Amount = d("Parsed amount.")


class DateFieldValue(Contract):
    """A date field value."""

    kind: Literal["date"] = d("Field value kind.")
    date: DateValue = d("Parsed date.")


class NumberFieldValue(Contract):
    """A plain number (quantity, rate) field value."""

    kind: Literal["number"] = d("Field value kind.")
    raw: str = d("Text as written.")
    value: DecimalStr | None = d("Parsed number, or None when unparseable.", default=None)
    flags: list[Flag] = d("Normalisation flags.", default_factory=list)


class IdentifierFieldValue(Contract):
    """An identifier field value with its checksum result."""

    kind: Literal["identifier"] = d("Field value kind.")
    scheme: Literal["iban", "card", "ir_national_id", "uae_trn", "invoice_number", "other"] = d(
        "Identifier scheme."
    )
    raw: str = d("Text as written.")
    normalized: str = d("Normalised form (ASCII digits, no spaces) used for matching.")
    valid: bool | None = d("Checksum or format result; None when the scheme has no check.", default=None)


FieldValue = TypeAliasType(
    "FieldValue",
    Annotated[
        TextFieldValue | AmountFieldValue | DateFieldValue | NumberFieldValue | IdentifierFieldValue,
        Field(discriminator="kind"),
    ],
)
_TYPE_ALIAS_DOCS["FieldValue"] = "A typed extracted value: text, amount, date, number or identifier."


class ReaderRead(Contract):
    """One reader's reading of one field."""

    reader: ReaderInfo = d("The reader.")
    raw: str | None = d("What the reader read, as written; None if it read nothing.", default=None)
    normalized: str | None = d("The reading after normalisation.", default=None)
    agrees: bool | None = d(
        "Whether it agrees with the accepted value; None if no value accepted.", default=None
    )


class ExtractedField(Contract):
    """One field of a document as extracted, with its provenance."""

    name: str = d(
        "Field name from the document type's schema, e.g. invoice_number, total, vat, issue_date.",
        pattern=r"^[a-z][a-z0-9_]{0,63}$",
    )
    status: Literal["accepted", "disputed", "missing"] = d(
        "accepted: two independent readers agree and gates pass; disputed: unresolved, a decision is open; "
        "missing: not found."
    )
    value: FieldValue | None = d("Accepted value; None when disputed or missing.", default=None)
    citation_id: CitationId | None = d("Citation of the accepted value.", default=None)
    reads: list[ReaderRead] = d("Every reader's reading of this field.", default_factory=list)
    flags: list[Flag] = d("Flags raised for the field.", default_factory=list)
    decision_id: DecisionId | None = d("Decision opened for a disputed field.", default=None)


class ExtractedRow(Contract):
    """One row of a repeated section (invoice lines, statement transactions)."""

    section: str = d("Section name, e.g. lines or transactions.", pattern=r"^[a-z][a-z0-9_]{0,63}$")
    index: int = d("0-based row index in the section, in document order.", ge=0)
    fields: list[ExtractedField] = d("Fields of the row.")


class DocumentCheck(Contract):
    """A self-consistency gate on the document: arithmetic, checksums, bilingual agreement."""

    check: Literal[
        "line_sum", "vat", "total", "running_balance", "bilingual_match", "checksum", "page_count"
    ] = d("Which gate.")
    ok: bool = d("Whether it passed.")
    detail: MessageTemplate | None = d("Explanation, e.g. the expected and found totals.", default=None)


class Extraction(Contract):
    """Everything read from one document, with a citation per accepted value."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: ExtractionId = d("Extraction id.")
    desk_id: DeskId = d("Desk that owns it.")
    document: DocumentRef = d("The document.")
    doc_type: Literal["invoice", "bank_statement", "letter", "unknown"] = d("Classified document type.")
    languages: list[Lang] = d("Languages detected on the document.", default_factory=list)
    status: Literal["complete", "partial", "disputed", "failed"] = d(
        "complete: all required fields accepted; partial: some missing; disputed: at least one decision open; "
        "failed: could not be read."
    )
    fields: list[ExtractedField] = d("Header-level fields.", default_factory=list)
    rows: list[ExtractedRow] = d("Repeated sections.", default_factory=list)
    checks: list[DocumentCheck] = d("Self-consistency gates.", default_factory=list)
    citations: list[Citation] = d(
        "Citations referenced by citation_id in fields and rows.", default_factory=list
    )
    pipeline_version: str = d("Version of the extraction pipeline; part of the cache key with the hash.")
    created_at: AwareDatetime = d("When the extraction finished.")


# ---------------------------------------------------------------------------
# Rules (W2, W6)
# ---------------------------------------------------------------------------


class Tolerance(Contract):
    """Numeric tolerance: a comparison holds when |a - b| <= max(absolute, relative * |b|)."""

    absolute: DecimalStr = d("Absolute tolerance.", default=Decimal("0"))
    relative: DecimalStr = d("Relative tolerance as a fraction, e.g. 0.0001.", default=Decimal("0"))


class RuleViolation(Contract):
    """One place where a rule does not hold."""

    table_id: Slug | None = d("Table of the row, if row-based.", default=None)
    row_key: RowKey | None = d("Key of the row, if the table has one.", default=None)
    row: int | None = d(
        "Sheet row number (1-based), for display and when there is no key.", default=None, ge=1
    )
    cells: list[CellAddress] = d("Cells involved.", default_factory=list)
    expected: CellValue | None = d("Value the rule expects, if it computes one.", default=None)
    actual: CellValue | None = d("Value found.", default=None)
    detail: MessageTemplate | None = d("Explanation, e.g. the transition that is not allowed.", default=None)


class RuleSource(Contract):
    """Where a rule was mined from."""

    kind: Literal["formula", "data_fit", "version_history", "link", "validation_list", "label", "person"] = d(
        "Source kind."
    )
    detail: str | None = d("Evidence, e.g. the formula or the label text.", default=None, max_length=2000)
    region_ids: list[Slug] = d("Formula regions it was derived from.", default_factory=list)


class _RuleBase(Contract):
    id: RuleId = d("Rule id, stable while the rule's content is unchanged.")
    file_ids: list[FileId] = d(
        "Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home.",
        min_length=1,
    )
    status: ItemStatus = d("Review state; only confirmed rules block changes.")
    support: Support = d("Rows where it held out of rows tested, in the model's base version.")
    exceptions: list[RuleViolation] = d(
        "Places where it does not hold in the base version (at most 200 listed).", default_factory=list
    )
    exception_count: int = d("Total number of exceptions, including those not listed.", default=0, ge=0)
    source: RuleSource = d("Where it was mined from.")
    template: MessageTemplate = d(
        "Plain-language sentence key and params (header names as written) for RuleSentence rendering."
    )
    text: LocalizedText | None = d(
        "Model-written sentence in the users' languages, display only.", default=None
    )
    confidence: Ratio = d("Miner's confidence.", default=1.0)
    review: Review | None = d("Latest review.", default=None)


class RowArithmeticRule(_RuleBase):
    """target column = expression over other columns of the same row, within tolerance."""

    kind: Literal["row_arithmetic"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    target_column: Slug = d("Column whose value the expression must equal.")
    expression: Expression = d("Expression over column ids, e.g. qty * unit_price.")
    tolerance: Tolerance = d("Numeric tolerance.", default_factory=Tolerance)


class TotalCoverageRule(_RuleBase):
    """A total cell aggregates a column and its range covers every data row, including appended rows."""

    kind: Literal["total_coverage"] = d("Rule kind.")
    total: CellAddress = d("The total cell.")
    table_id: Slug = d("Aggregated table.")
    column_id: Slug = d("Aggregated column.")
    function: Literal["sum", "sumifs", "count", "countifs", "subtotal", "average", "aggregate"] = d(
        "Aggregation function."
    )
    criteria_columns: list[Slug] = d("Criteria columns for the IFS forms.", default_factory=list)
    tolerance: Tolerance = d("Numeric tolerance.", default_factory=Tolerance)


class RunningBalanceRule(_RuleBase):
    """balance = expression of the previous balance and this row's movements, per partition and order."""

    kind: Literal["running_balance"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    balance_column: Slug = d("Balance column.")
    expression: Expression = d("Expression using prev(column), e.g. prev(balance) + debit - credit.")
    partition_by: list[Slug] = d(
        "Columns that separate independent balances, e.g. supplier code.", default_factory=list
    )
    order_by: list[Slug] = d("Columns giving row order; empty means sheet order.", default_factory=list)
    opening_balance: DecimalStr | None = d("Balance before the first row, if not zero.", default=None)
    tolerance: Tolerance = d("Numeric tolerance.", default_factory=Tolerance)


class CellQuantity(Contract):
    """A single cell as one side of an equality."""

    kind: Literal["cell"] = d("Quantity kind.")
    address: CellAddress = d("The cell (file_id set when cross-workbook).")


class AggregateQuantity(Contract):
    """An aggregate of a column, optionally grouped by a column."""

    kind: Literal["aggregate"] = d("Quantity kind.")
    file_id: FileId = d("Workbook.")
    table_id: Slug = d("Table.")
    column_id: Slug = d("Aggregated column.")
    function: Literal["sum", "count", "min", "max"] = d("Aggregation.")
    group_by: Slug | None = d("Grouping column; groups are matched to the other side's key.", default=None)
    where: Condition | None = d("Row filter.", default=None)


class ColumnQuantity(Contract):
    """Per-row values of a column, keyed by a key column (the other side must be grouped)."""

    kind: Literal["column"] = d("Quantity kind.")
    file_id: FileId = d("Workbook.")
    table_id: Slug = d("Table.")
    column_id: Slug = d("Value column.")
    key_column: Slug = d("Column matched against the other side's groups.")


Quantity = TypeAliasType(
    "Quantity",
    Annotated[CellQuantity | AggregateQuantity | ColumnQuantity, Field(discriminator="kind")],
)
_TYPE_ALIAS_DOCS["Quantity"] = (
    "One side of a cross_equality rule: a cell, an aggregate, or keyed column values."
)


class CrossEqualityRule(_RuleBase):
    """Two quantities in different sheets or workbooks are equal (per group when grouped)."""

    kind: Literal["cross_equality"] = d("Rule kind.")
    left: Quantity = d("Left side.")
    right: Quantity = d("Right side.")
    tolerance: Tolerance = d("Numeric tolerance.", default_factory=Tolerance)


class CheckCellRule(_RuleBase):
    """A check cell must hold its expected value (usually 0 or TRUE)."""

    kind: Literal["check_cell"] = d("Rule kind.")
    cell: CellAddress = d("The check cell.")
    expected: CellValue = d("Expected value.")
    tolerance: Tolerance = d("Numeric tolerance.", default_factory=Tolerance)


class FormulaUniformityRule(_RuleBase):
    """Every row of a calculated column carries the same relative (R1C1) formula."""

    kind: Literal["formula_uniformity"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    column_id: Slug = d("Calculated column.")
    formula_r1c1: str = d("The column's formula in R1C1 form.", min_length=1)


class UniqueRule(_RuleBase):
    """The column combination is unique across rows."""

    kind: Literal["unique"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    columns: list[Slug] = d("Columns that together must be unique.", min_length=1)
    match: Literal["exact", "match_key"] = d("Compare exactly or by folded match key.", default="match_key")


class SequenceRule(_RuleBase):
    """Values of a column increase in row order, optionally without gaps, optionally with a pattern."""

    kind: Literal["sequence"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    column_id: Slug = d("Sequenced column.")
    order: Literal["increasing", "strictly_increasing"] = d("Required order.")
    gaps_allowed: bool = d("Whether numeric gaps are allowed.", default=True)
    pattern: str | None = d(
        "A template with one {n} for the number (PO-{n}), or else a restricted regular expression (literals, '.', "
        "\\d \\w \\s, escaped punctuation, simple classes, ? * + {m} {m,n} up to 64, ^ $; no groups, alternation, "
        "backreferences or lookaround), matched in linear time; the sequence number is the last run of digits.",
        default=None,
    )
    partition_by: list[Slug] = d("Columns separating independent sequences.", default_factory=list)


class ReferentialRule(_RuleBase):
    """Every value of the columns exists in the target table's key."""

    kind: Literal["referential"] = d("Rule kind.")
    table_id: Slug = d("Referencing table.")
    columns: list[Slug] = d("Referencing columns.", min_length=1)
    target: LinkEnd = d("Referenced table and key columns (file_id set when cross-workbook).")
    link_id: Slug | None = d("Link of the model this rule was derived from.", default=None)
    match: Literal["exact", "match_key"] = d("Compare exactly or by folded match key.", default="match_key")
    where: Condition | None = d("Only rows meeting this condition are tested.", default=None)


class DateOrderRule(_RuleBase):
    """Dates in the listed columns are in order within each row (e.g. order <= ship <= delivery)."""

    kind: Literal["date_order"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    columns: list[Slug] = d("Date columns in their required order.", min_length=2)
    allow_equal: bool = d("Whether equal dates are allowed.", default=True)
    skip_empty: bool = d("Whether empty dates are skipped instead of failing.", default=True)


class StatusDomainRule(_RuleBase):
    """A status column takes one of a fixed set of values."""

    kind: Literal["status_domain"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    column_id: Slug = d("Status column.")
    values: list[str] = d("Allowed values as written.", min_length=1)
    match: Literal["exact", "match_key"] = d("Compare exactly or by folded match key.", default="match_key")


class StatusTransition(Contract):
    """One allowed status change between consecutive versions."""

    from_state: str = d("Status before, as written.")
    to_state: str = d("Status after, as written.")


class StatusTransitionRule(_RuleBase):
    """A row's status changes only along allowed transitions between workbook versions."""

    kind: Literal["status_transition"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    column_id: Slug = d("Status column.")
    key_columns: list[Slug] = d("Columns identifying the row across versions.", min_length=1)
    states: list[str] = d("States in their natural order.", min_length=2)
    allowed: list[StatusTransition] = d("Allowed transitions.", min_length=1)
    allow_unchanged: bool = d("Whether staying in the same state is allowed.", default=True)


class UnitConsistencyRule(_RuleBase):
    """Columns use one currency or unit, or a selector column says which."""

    kind: Literal["unit_consistency"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    column_ids: list[Slug] = d("Amount columns.", min_length=1)
    currency: Currency | None = d("Expected currency, if fixed.", default=None)
    unit: str | None = d("Expected display unit, e.g. rial or toman, if fixed.", default=None)
    selector_column: Slug | None = d("Column that selects the currency per row, if any.", default=None)


class RequiredRule(_RuleBase):
    """Columns must be filled, optionally only when a condition holds."""

    kind: Literal["required"] = d("Rule kind.")
    table_id: Slug = d("Table.")
    columns: list[Slug] = d("Required columns.", min_length=1)
    when: Condition | None = d("Condition under which they are required, e.g. present(amount).", default=None)


Rule = TypeAliasType(
    "Rule",
    Annotated[
        RowArithmeticRule
        | TotalCoverageRule
        | RunningBalanceRule
        | CrossEqualityRule
        | CheckCellRule
        | FormulaUniformityRule
        | UniqueRule
        | SequenceRule
        | ReferentialRule
        | DateOrderRule
        | StatusDomainRule
        | StatusTransitionRule
        | UnitConsistencyRule
        | RequiredRule,
        Field(discriminator="kind"),
    ],
)

RULE_GRAMMAR = r"""
Lexical rules (whitespace between tokens is ignored):
NUMBER    := DIGIT+ ("." DIGIT+)?             ASCII digits only, at most 30 digits
IDENT     := [a-z][a-z0-9_]{0,63}             a column id of the rule's table, or a defined name (below)
STRING    := '"' CHAR* '"' | "'" CHAR* "'"    no escapes, no control characters, at most 256 characters
keywords  := and or not in true false         reserved: never read as column ids
Grammar (lowest precedence first; comparisons do not chain, so a < b < c is rejected):
or_expr   := and_expr ("or" and_expr)*
and_expr  := not_expr ("and" not_expr)*
not_expr  := "not" not_expr | cmp_expr
cmp_expr  := add_expr [ CMPOP add_expr | ["not"] "in" "[" literal ("," literal)* "]" ]
CMPOP     := "=" | "==" | "!=" | "<>" | "<" | "<=" | ">" | ">="      (== is =, <> is !=)
add_expr  := mul_expr (("+" | "-") mul_expr)*
mul_expr  := unary (("*" | "/") unary)*
unary     := ("-" | "+") unary | atom
atom      := NUMBER | STRING | "true" | "false" | IDENT | call | "(" or_expr ")"
call      := FUNC "(" [or_expr ("," or_expr)*] ")"
literal   := ["-"] NUMBER | STRING | "true" | "false"                (1-64 per list)
Functions: round(x) and round(x, n) (n an integer literal -15..15, half away from zero as Excel), abs(x),
min(a, b, ...) and max(a, b, ...) (2-16 arguments), coalesce(a, b, ...) (first non-empty, 2-16), present(col)
and empty(col) (conditions), prev(col) (value of col in the previous row of the same partition; running_balance
only).
Typing: a condition (required.when, aggregate.where, referential.where) is a comparison, an in test,
present/empty, true/false, or not/and/or of those; an expression is a value. row_arithmetic and running_balance
expressions may be written as the right-hand side alone (qty * unit_price) or as an equation with the target
column on one side (amount == qty * unit_price); both mean the same rule. Text literals are not allowed in
arithmetic.
Identifiers resolve to column ids of the rule's table, then (case-insensitively) to an ASCII defined name of the
home workbook whose refers_to is a number or one cell.
Limits: 500 characters, 200 tokens, nesting depth 32, 256 tree nodes; evaluation work (rows x nodes) is bounded
per rule.
Values: exact decimal arithmetic (34 digits); numeric comparisons at 15 significant digits (Excel precision)
before the tolerance; an empty cell is 0 in arithmetic and "" against text; error values propagate through
arithmetic and make comparisons false; a checked value that is an error value is a violation.
"""
_TYPE_ALIAS_DOCS["Rule"] = (
    "A machine-checkable invariant of a workbook, discriminated by kind. Expressions and conditions use "
    "this grammar (no other syntax is accepted; W2 rejects malformed expressions at load):\n" + RULE_GRAMMAR
)


# ---------------------------------------------------------------------------
# Workbook model (W4-W9, X1, X3, X5)
# ---------------------------------------------------------------------------


class ColumnType(StrEnum):
    """Value type of a column."""

    text = "text"
    integer = "integer"
    decimal = "decimal"
    amount = "amount"
    percent = "percent"
    date = "date"
    datetime = "datetime"
    identifier = "identifier"
    status = "status"
    boolean = "boolean"
    mixed = "mixed"
    empty = "empty"


class ColumnLocale(Contract):
    """How values of a column are written."""

    digit_set: DigitSet = d("Digits used where numbers or dates are stored as text.", default=DigitSet.ascii)
    calendar: Calendar | None = d("Calendar of date values; None for non-date columns.", default=None)
    date_storage: Literal["serial", "text"] | None = d(
        "Dates stored as Excel serials or as text; None for non-date columns.", default=None
    )
    date_order: Literal["dmy", "mdy", "ymd"] | None = d("Field order of text dates.", default=None)
    currency: Currency | None = d("Fixed currency of an amount column.", default=None)
    currency_column: Slug | None = d("Column that gives the currency per row.", default=None)
    unit: str | None = d("Display unit of amounts, e.g. rial or toman.", default=None)
    multiplier: DecimalStr = d("Header multiplier, e.g. 1000 for 'in thousands'.", default=Decimal("1"))
    number_format: str | None = d("Dominant number format code.", default=None)


class ColumnModel(Contract):
    """One column of a table."""

    id: Slug = d("Column id, stable across versions.")
    header: str = d("Header text as written; multi-row headers joined with ' / '.")
    header_cells: list[str] = d("Header text of each header row, top to bottom.", default_factory=list)
    letter: str = d("Column letter in the sheet.", pattern=r"^[A-Z]{1,3}$")
    type: ColumnType = d("Value type.")
    role: Literal["input", "calculated", "mixed"] = d(
        "input: typed values; calculated: one relative formula; mixed: formulas with typed-over cells "
        "(an exception of formula_uniformity)."
    )
    formula_r1c1: str | None = d(
        "The column's relative formula (R1C1), for calculated columns.", default=None
    )
    required: bool = d("Whether rows normally have a value.", default=False)
    identifier_scheme: Literal["iban", "card", "ir_national_id", "uae_trn", "other"] | None = d(
        "Identifier scheme of an identifier column.", default=None
    )
    locale: ColumnLocale = d("How values are written.", default_factory=ColumnLocale)
    non_empty: int = d("Number of non-empty data cells.", default=0, ge=0)
    distinct: int = d("Number of distinct values.", default=0, ge=0)
    display_name: LocalizedText | None = d("Model-written name in the users' languages.", default=None)
    confidence: Ratio = d("Discovery confidence.", default=1.0)
    review: Review | None = d("Latest review.", default=None)


class KeyModel(Contract):
    """A column combination that identifies a row."""

    id: Slug = d("Key id.")
    columns: list[Slug] = d("Key columns.", min_length=1)
    kind: Literal["primary", "candidate"] = d("primary: used to address rows; candidate: alternative.")
    unique_ratio: Ratio = d("Share of rows whose key is unique in the base version.")
    stable_across_versions: bool | None = d(
        "Whether keys kept their rows across past versions.", default=None
    )
    confidence: Ratio = d("Discovery confidence.", default=1.0)
    review: Review | None = d("Latest review.", default=None)


class TableModel(Contract):
    """One table region on a sheet."""

    id: Slug = d("Table id, stable across versions; what bots use to address the table.")
    name: str = d("Table name: the Excel table object name, or the sheet name plus position.")
    sheet: SheetName = d("Sheet holding the table.")
    range: RangeRef = d("Whole table range including headers and totals, in the base version.")
    header_rows: list[int] = d("Sheet row numbers of header rows.", min_length=1)
    first_data_row: int = d("First data row (sheet row number).", ge=1)
    last_data_row: int = d("Last data row (sheet row number); first_data_row - 1 when empty.", ge=0)
    totals_rows: list[int] = d("Sheet row numbers of totals rows.", default_factory=list)
    table_object: str | None = d("Excel table object (ListObject) name, if the region is one.", default=None)
    source: Literal["table_object", "inferred"] = d("Found from a table part or inferred from cells.")
    columns: list[ColumnModel] = d("Columns left to right.", min_length=1)
    keys: list[KeyModel] = d("Keys; at most one primary.", default_factory=list)
    row_count: int = d("Number of data rows.", ge=0)
    display_name: LocalizedText | None = d("Model-written name in the users' languages.", default=None)
    confidence: Ratio = d("Discovery confidence.", default=1.0)
    review: Review | None = d("Latest review.", default=None)


class LinkEnd(Contract):
    """One end of a link: a table's columns, or a raw range when not in a table."""

    file_id: FileId = d("Workbook.")
    table_id: Slug | None = d("Table, if the end lies in one.", default=None)
    column_ids: list[Slug] = d("Columns of the table.", default_factory=list)
    range: RangeAddress | None = d(
        "Range, when the end is not a table (e.g. a validation list).", default=None
    )


class LinkException(Contract):
    """A value of the source side not found in the target side."""

    row_key: RowKey | None = d("Key of the source row.", default=None)
    cell: CellAddress | None = d("Source cell.", default=None)
    value: str = d("The value as written.")
    kind: Literal["orphan", "lookalike_mismatch"] = d(
        "orphan: no match; lookalike_mismatch: matches only after folding letters or digits (e.g. ي vs ی)."
    )


class Link(Contract):
    """A relation between tables, within or across workbooks."""

    id: Slug = d("Link id.")
    kind: Literal["formula_lookup", "validation_list", "value_inclusion"] = d(
        "formula_lookup: from lookup formulas; validation_list: from a data-validation list; "
        "value_inclusion: values of one column contained in another table's key."
    )
    source: LinkEnd = d("Referencing side (e.g. PO_Lines supplier code).")
    target: LinkEnd = d("Referenced side (e.g. Suppliers code).")
    cross_workbook: bool = d("True when source and target are in different workbooks.")
    function: str | None = d("Lookup function for formula links, e.g. XLOOKUP.", default=None)
    coverage: Ratio | None = d("Share of source values found in the target.", default=None)
    exceptions: list[LinkException] = d("Source values not found (at most 200 listed).", default_factory=list)
    evidence: list[str] = d("Sample formulas or ranges supporting the link.", default_factory=list)
    confidence: Ratio = d("Discovery confidence.", default=1.0)
    review: Review | None = d("Latest review.", default=None)


class SheetModel(Contract):
    """One worksheet."""

    name: SheetName = d("Sheet name as in the workbook.")
    index: int = d("0-based position.", ge=0)
    state: Literal["visible", "hidden", "very_hidden"] = d("Visibility.")
    rtl: bool = d("Right-to-left sheet view; the patcher never changes it.")
    used_range: RangeRef | None = d("Used range, None for an empty sheet.", default=None)
    protected: bool = d("Sheet protection on.", default=False)
    table_ids: list[Slug] = d("Tables on this sheet.", default_factory=list)


class DefinedName(Contract):
    """A defined name of the workbook."""

    name: str = d("Name as defined.")
    refers_to: str = d("Formula or reference it stands for, as stored.")
    scope_sheet: SheetName | None = d("Sheet scope; None for workbook scope.", default=None)
    hidden: bool = d("Hidden name.", default=False)


class FormulaRegion(Contract):
    """A run of cells carrying one relative formula (a node of the dependency graph)."""

    id: Slug = d("Region id.")
    sheet: SheetName = d("Sheet.")
    range: RangeRef = d("Cells of the region.")
    formula_r1c1: str = d("The shared relative formula.")
    cell_count: int = d("Number of formula cells.", ge=1)
    table_id: Slug | None = d("Table the region lies in.", default=None)
    column_id: Slug | None = d("Column the region fills.", default=None)
    reads: list[RangeAddress] = d("Ranges it reads (file_id set for other workbooks).", default_factory=list)
    functions: list[str] = d("Functions used, upper case without _xlfn.", default_factory=list)
    volatile: bool = d("Uses volatile functions (NOW, RAND, OFFSET ...).", default=False)
    dynamic: bool = d("Uses INDIRECT, OFFSET or unknown functions; references not resolvable.", default=False)


class ExternalWorkbook(Contract):
    """An external link of the workbook."""

    index: int = d("Number of the externalLink part.", ge=1)
    target: str = d(
        "Target as stored in the link, verbatim and untrusted (may be absolute, a URL or contain '..'). "
        "Display only: never used as a library path; links resolve only through file_id.",
        max_length=2048,
    )
    file_id: FileId | None = d("Library file the target resolved to.", default=None)
    resolved: bool = d("Whether the target was found in the library.")
    sheet_names: list[SheetName] = d(
        "Sheet names of the linked workbook as cached in the link.", default_factory=list
    )


class UnresolvedItem(Contract):
    """Something the model could not resolve. Any change that could reach it goes to T3."""

    id: Slug = d("Item id.")
    kind: Literal[
        "indirect",
        "offset",
        "macro",
        "addin_function",
        "unknown_function",
        "missing_linked_file",
        "external_data_connection",
        "pivot_source",
        "circular_reference",
        "other",
    ] = d("What could not be resolved.")
    location: RangeAddress = d("Where it is.")
    formula: str | None = d("The formula, if any.", default=None)
    reach: list[RangeAddress] = d("Conservative set of ranges it might read.", default_factory=list)
    reaches_everything: bool = d("True when its reach cannot be bounded at all.", default=False)
    detail: str | None = d("Explanation.", default=None)


class GraphVerification(Contract):
    """Check of the dependency graph against an engine's own precedent tracing."""

    engine: Engine = d("Engine used.")
    sampled_cells: int = d("Cells compared.", ge=0)
    mismatches: int = d("Cells whose precedents differed.", ge=0)
    verified_at: AwareDatetime = d("When it ran.")


class DependencySummary(Contract):
    """Summary of the formula dependency graph (W3 to_summary)."""

    formula_cells: int = d("Formula cells in the workbook.", ge=0)
    region_count: int = d("Formula regions.", ge=0)
    input_ranges: int = d("Input ranges (graph leaves).", ge=0)
    edges: int = d("Edges between nodes.", ge=0)
    cross_sheet_edges: int = d("Edges between sheets.", ge=0)
    cross_workbook_edges: int = d("Edges to other workbooks.", ge=0)
    regions: list[FormulaRegion] = d("Formula regions.", default_factory=list)
    external_workbooks: list[ExternalWorkbook] = d("External links.", default_factory=list)
    verification: list[GraphVerification] = d("Engine verifications.", default_factory=list)
    cycles: int = d("Circular reference groups found.", default=0, ge=0)


class SheetCounts(Contract):
    """Per-sheet counts of the fingerprint."""

    sheet: SheetName = d("Sheet.")
    cells: int = d("Non-empty cells.", ge=0)
    formulas: int = d("Formula cells.", ge=0)
    errors: int = d("Cells holding an error value.", ge=0)
    merges: int = d("Merged ranges.", ge=0)
    validations: int = d("Data-validation ranges.", ge=0)
    conditional_formats: int = d("Conditional-format ranges.", ge=0)
    tables: int = d("Table objects.", ge=0)
    charts: int = d("Charts.", ge=0)
    pivots: int = d("Pivot tables.", ge=0)
    images: int = d("Images.", ge=0)
    comments: int = d("Comments and notes.", ge=0)
    hyperlinks: int = d("Hyperlinks.", ge=0)
    content_sha256: Sha256 | None = d(
        "Content hash of this sheet (as Fingerprint.content_sha256).", default=None
    )


class Fingerprint(Contract):
    """Fingerprint of a workbook package (X1)."""

    sha256: Sha256 = d("Hash of the whole file.")
    parts: dict[str, Sha256] = d("Hash of every package part, by part name (e.g. xl/worksheets/sheet1.xml).")
    sheets: list[SheetCounts] = d("Counts per sheet.")
    defined_names: int = d("Number of defined names.", ge=0)
    external_links: int = d("Number of external links.", ge=0)
    has_macros: bool = d("Has a VBA project part.")
    workbook_protected: bool = d("Workbook structure protection on.", default=False)
    content_sha256: Sha256 | None = d(
        "Hash of cell content (type, exact value, formula with shared formulas expanded), merges, validations, "
        "conditional formats, tables, hyperlink and comment positions; unchanged by zip order, timestamps, "
        "document properties, styles-only edits or string re-serialisation.",
        default=None,
    )


class SelfTestStep(Contract):
    """One step of the engine self-test."""

    ok: bool = d("Whether it passed.")
    detail: str | None = d("What failed.", default=None)


class EngineCheck(Contract):
    """Whether an engine could open and recalculate the workbook."""

    engine: Engine = d("Engine.")
    version: str = d("Engine version.")
    opened: bool = d("Opened the copy.")
    recalculated: bool = d("Recalculated it.")
    uncomputed_cells: int = d("Formula cells it could not compute.", default=0, ge=0)
    disagreements: int = d("Cells where it disagreed with the cached values.", default=0, ge=0)
    error: str | None = d("Error, if it failed.", default=None)


class EngineSelfTest(Contract):
    """Engine self-test at onboarding (X5 self_test plus both engines)."""

    ok: bool = d("All steps passed; otherwise the workbook is read-only for AI.")
    ran_at: AwareDatetime = d("When it ran.")
    noop_patch: SelfTestStep = d("No-op patch passes the proof.")
    reversible_patch: SelfTestStep = d(
        "A patch and its reverse both pass the proof and restore the original content (X1 content fingerprint, "
        "the cell's value and style)."
    )
    engines: list[EngineCheck] = d("Per-engine results.", default_factory=list)


class AiAccess(Contract):
    """Whether AI employees may propose writes to this workbook."""

    level: Literal["read_write", "read_only"] = d("read_only blocks every change set on the workbook.")
    reasons: list[Reason] = d("Why read-only.", default_factory=list)


class CompatibilityFeature(Contract):
    """A workbook feature and how well the browser editor supports it."""

    feature: str = d(
        "Feature slug, e.g. pivot, slicer, macro, jalali_format, rtl_sheet, external_link, dynamic_array.",
        pattern=r"^[a-z][a-z0-9_]{0,63}$",
    )
    count: int = d("How many times it occurs.", ge=0)
    support: Literal["supported", "partial", "unsupported", "unknown"] = d("Editor support.")
    note: MessageTemplate | None = d("What the user should know.", default=None)


class CompatibilityNote(Contract):
    """Editor compatibility note: when to use desktop Excel instead of the browser editor."""

    editor: str = d("Browser editor, e.g. onlyoffice.")
    editor_version: str | None = d("Editor version the note was built for.", default=None)
    verdict: Literal["browser_ok", "browser_with_care", "desktop_excel_recommended"] = d("Overall advice.")
    features: list[CompatibilityFeature] = d("Features found.", default_factory=list)


class DiscoveryInfo(Contract):
    """How a model version was discovered."""

    started_at: AwareDatetime = d("Discovery start.")
    finished_at: AwareDatetime = d("Discovery end.")
    component_versions: dict[str, str] = d(
        "Versions of discovery components and engines.", default_factory=dict
    )
    history_versions_used: int = d("Past file versions mined for rules.", default=0, ge=0)
    linked_file_ids: list[FileId] = d("Linked workbooks read during discovery.", default_factory=list)


class WorkbookModel(Contract):
    """The discovered and confirmed definition of one workbook version: tables, columns, keys, links,
    dependency graph summary, rules, unresolved items, self-test and compatibility. Immutable per version."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: ModelVersionId = d("Model version id.")
    version_number: int = d("1 for the first model of the file, then increasing.", ge=1)
    previous_id: ModelVersionId | None = d("Model version this one replaces.", default=None)
    desk_id: DeskId = d("Desk.")
    file: FileVersionRef = d("Workbook version the model describes.")
    status: Literal["draft", "confirmed", "superseded"] = d(
        "draft: awaiting the owner's confirmation; confirmed: in force; superseded: replaced by a newer version."
    )
    created_at: AwareDatetime = d("When it was saved.")
    discovery: DiscoveryInfo = d("Discovery run.")
    sheets: list[SheetModel] = d("Worksheets.")
    tables: list[TableModel] = d("Tables.", default_factory=list)
    links: list[Link] = d("Links between tables and workbooks.", default_factory=list)
    defined_names: list[DefinedName] = d("Defined names.", default_factory=list)
    dependency_summary: DependencySummary = d("Formula dependency graph summary.")
    rules: list[Rule] = d("Rules.", default_factory=list)
    unresolved: list[UnresolvedItem] = d("Unresolved items.", default_factory=list)
    self_test: EngineSelfTest | None = d("Engine self-test; None before it ran.", default=None)
    ai_access: AiAccess = d("Whether AI may propose writes.")
    compatibility: CompatibilityNote | None = d("Browser-editor compatibility note.", default=None)
    fingerprint: Fingerprint = d("Fingerprint of the described version.")


class ModelChange(Contract):
    """One added, removed or changed item between two model versions."""

    entity: Literal[
        "sheet", "table", "column", "key", "link", "region", "rule", "unresolved", "defined_name"
    ] = d("Kind of item.")
    change: Literal["added", "removed", "changed"] = d("What happened.")
    id: str = d("Item id (slug, rule id or sheet name).")
    table_id: Slug | None = d("Table the item belongs to.", default=None)
    fields_changed: list[str] = d("Changed fields for 'changed'.", default_factory=list)
    before: dict[str, Any] | None = d("Item before (its JSON), None when added.", default=None)
    after: dict[str, Any] | None = d("Item after (its JSON), None when removed.", default=None)
    summary: MessageTemplate | None = d("Plain-language summary.", default=None)


class SupportChange(Contract):
    """Change of a rule's support between versions."""

    rule_id: RuleId = d("Rule.")
    before: Support = d("Support before.")
    after: Support = d("Support after.")


class ModelDiff(Contract):
    """Difference between two model versions of one workbook (W7)."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    file_id: FileId = d("Workbook.")
    from_model: ModelVersionId = d("Older model version.")
    to_model: ModelVersionId | None = d(
        "Newer model version; None for a candidate not yet saved.", default=None
    )
    from_file_version: FileVersionId = d("File version of the older model.")
    to_file_version: FileVersionId = d("File version compared.")
    classification: Literal["rows_only", "additive", "structural"] = d(
        "rows_only: only rows added or changed (no new model version); additive: new columns, sheets, rules "
        "or links; structural: anything moved, removed or changed. additive and structural raise a drift decision."
    )
    changes: list[ModelChange] = d("Item changes.", default_factory=list)
    support_changes: list[SupportChange] = d("Rule support changes.", default_factory=list)
    affected_tables: list[Slug] = d(
        "Tables whose AI writes are held until the diff is accepted.", default_factory=list
    )


# ---------------------------------------------------------------------------
# Operations (change-set content) and resolved operations
# ---------------------------------------------------------------------------


class CitationEvidence(Contract):
    """The value comes from a document region."""

    kind: Literal["citation"] = d("Evidence kind.")
    citation_id: CitationId = d("Citation from get_extraction.")


class InstructionEvidence(Contract):
    """The value was given by a person. A bot only points at the stored record that holds the instruction;
    it never states who the person was or what they said. The server resolves the reference (it must belong
    to this desk and, for a decision, be answered), and stores who, what and when in ChangeSet.instructions.
    A work item must be one the proposing employee has claimed; a decision must belong to that work item or
    the employee's own ask_human. Every person cited this way is barred from approving the change set."""

    model_config = ConfigDict(
        json_schema_extra={
            "oneOf": [
                {
                    "properties": {"decision_id": {"type": "string", "description": "Given."}},
                    "required": ["decision_id"],
                },
                {
                    "properties": {"work_item_id": {"type": "string", "description": "Given."}},
                    "required": ["work_item_id"],
                },
            ]
        }
    )

    kind: Literal["instruction"] = d("Evidence kind.")
    decision_id: DecisionId | None = d("Answered decision (ask_human answer) that gave it.", default=None)
    work_item_id: WorkItemId | None = d(
        "Work item whose person-written instructions gave it (decision_id preferred).", default=None
    )

    @model_validator(mode="after")
    def _exactly_one(self) -> InstructionEvidence:
        if (self.decision_id is None) == (self.work_item_id is None):
            raise ValueError("give exactly one of decision_id or work_item_id")
        return self


class ResolvedInstruction(Contract):
    """Server-filled record of a person's instruction cited by a change set. Never accepted from a bot."""

    decision_id: DecisionId | None = d("Decision it came from.", default=None)
    work_item_id: WorkItemId | None = d("Work item it came from.", default=None)
    by: Actor = d("The person, from the stored record.")
    quote: str = d("The instruction as stored, verbatim.", max_length=4000)
    at: AwareDatetime = d("When it was given.")


class WorkbookEvidence(Contract):
    """The value is copied from another workbook cell. The server resolves the version's hash, name and path."""

    kind: Literal["workbook"] = d("Evidence kind.")
    file_id: FileId = d("Source workbook.")
    version_id: FileVersionId = d("Source workbook version (from checkout or file_info).")
    sheet: SheetName = d("Source sheet.")
    cell: CellRef = d("Source cell.")


EvidenceRef = TypeAliasType(
    "EvidenceRef",
    Annotated[CitationEvidence | InstructionEvidence | WorkbookEvidence, Field(discriminator="kind")],
)
_TYPE_ALIAS_DOCS["EvidenceRef"] = (
    "Where a proposed value comes from: a citation, a person's instruction or a workbook cell."
)


class ProposedValue(Contract):
    """A value a bot proposes for one column or cell, with its evidence. The resolver parses it per the
    column's type and locale (N1-N3); unparseable or mismatching values become issues, never guesses."""

    value: str | int | bool | None = d(
        'The value. Numbers as decimal strings ("1250.75") or integers, dates as ISO (2026-03-01) or as '
        "written with the column's calendar, text as it should be stored. null clears an input cell."
    )
    as_written: str | None = d("The value as it appears in the source, if different.", default=None)
    evidence: list[EvidenceRef] = d(
        "Evidence; the evidence check rejects a new value without any.", default_factory=list
    )


class UpdateRowOp(Contract):
    """Change input columns of one row, addressed by table and key."""

    op: Literal["update_row"] = d("Operation kind.")
    file_id: FileId = d("Workbook.")
    table: Slug = d("Table id from the workbook model.")
    key: RowKey = d("Key of the row (primary key columns).")
    values: dict[Slug, ProposedValue] = d("New values by input column id.", min_length=1)
    note: str | None = d("Why, in a sentence.", default=None, max_length=2000)


class SetCellOp(Contract):
    """Set one input cell outside any table (e.g. a parameter cell)."""

    op: Literal["set_cell"] = d("Operation kind.")
    file_id: FileId = d("Workbook.")
    sheet: SheetName = d("Sheet.")
    cell: CellRef = d("Cell; must be an input cell.")
    value: ProposedValue = d("New value.")
    note: str | None = d("Why, in a sentence.", default=None, max_length=2000)


class AppendRowsOp(Contract):
    """Append rows to a table; the engine extends it and fills calculated columns down."""

    op: Literal["append_rows"] = d("Operation kind.")
    file_id: FileId = d("Workbook.")
    table: Slug = d("Table id from the workbook model.")
    rows: list[dict[Slug, ProposedValue]] = d("Rows, each by input column id.", min_length=1)
    note: str | None = d("Why, in a sentence.", default=None, max_length=2000)


class InlineContent(Contract):
    """File content sent inline (small generated reports)."""

    kind: Literal["inline_base64"] = d("Content kind.")
    media_type: MediaType = d("Media type, e.g. text/csv.")
    data: str = d("Base64 bytes, at most 10 MiB decoded.", max_length=14_000_000)


class EvidenceContent(Contract):
    """File content already in the evidence store (e.g. a document being filed)."""

    kind: Literal["evidence"] = d("Content kind.")
    sha256: Sha256 = d("Evidence-store hash.")
    media_type: MediaType = d("Media type.")


FileContent = TypeAliasType(
    "FileContent", Annotated[InlineContent | EvidenceContent, Field(discriminator="kind")]
)
_TYPE_ALIAS_DOCS["FileContent"] = "Content of a new file: inline base64 or an evidence-store hash."


class FolderPath(Contract):
    """A folder inside one of the desk's attached folders."""

    folder_id: FolderId = d("Attached folder.")
    path: LibraryPath | None = d("Path inside it; None for its root.", default=None)


class AddFileOp(Contract):
    """Add a new file (reports are new files; existing files are never overwritten by this op)."""

    op: Literal["add_file"] = d("Operation kind.")
    folder: FolderPath = d("Destination folder.")
    name: FileName = d("File name.")
    content: FileContent = d("Content.")
    note: str | None = d("Why, in a sentence.", default=None, max_length=2000)


class MoveOp(Contract):
    """Move a file to another folder of the desk."""

    op: Literal["move"] = d("Operation kind.")
    file_id: FileId = d("File.")
    to: FolderPath = d("Destination folder.")
    note: str | None = d("Why, in a sentence.", default=None, max_length=2000)


class RenameOp(Contract):
    """Rename a file in place."""

    op: Literal["rename"] = d("Operation kind.")
    file_id: FileId = d("File.")
    new_name: FileName = d("New file name.")
    note: str | None = d("Why, in a sentence.", default=None, max_length=2000)


class TagOp(Contract):
    """Add or remove collaborative tags on a file."""

    op: Literal["tag"] = d("Operation kind.")
    file_id: FileId = d("File.")
    add: list[Tag] = d("Tags to add.", default_factory=list, max_length=20)
    remove: list[Tag] = d("Tags to remove.", default_factory=list, max_length=20)
    note: str | None = d("Why, in a sentence.", default=None, max_length=2000)


Op = TypeAliasType(
    "Op",
    Annotated[
        UpdateRowOp | SetCellOp | AppendRowsOp | AddFileOp | MoveOp | RenameOp | TagOp,
        Field(discriminator="op"),
    ],
)
_TYPE_ALIAS_DOCS["Op"] = (
    "An operation a bot may propose. Not available: inserting or deleting rows mid-sheet, formulas, "
    "restructuring, deleting anything."
)


class RestoreFileOp(Contract):
    """Service-only: restore a file to a pre-image (revert). Never accepted from a bot."""

    op: Literal["restore_file"] = d("Operation kind.")
    file_id: FileId = d("File.")
    pre_image_sha256: Sha256 = d("Evidence-store hash of the bytes to restore.")
    reverts: ChangeSetId = d("Change set being reverted.")


ChangeOp = TypeAliasType(
    "ChangeOp",
    Annotated[
        UpdateRowOp | SetCellOp | AppendRowsOp | AddFileOp | MoveOp | RenameOp | TagOp | RestoreFileOp,
        Field(discriminator="op"),
    ],
)
_TYPE_ALIAS_DOCS["ChangeOp"] = (
    "Any operation stored in a change set: a bot Op or a service-only restore_file."
)


class ResolvedCell(Contract):
    """One cell of an appended row."""

    cell: CellRef = d("Cell in the appended row.")
    column_id: Slug = d("Model column.")
    value: CellValue = d("Value to write.")


class WriteCellOp(Contract):
    """Patcher input: write one input cell."""

    kind: Literal["write_cell"] = d("Resolved op kind.")
    file_id: FileId = d("Workbook.")
    sheet: SheetName = d("Sheet.")
    cell: CellRef = d("Cell.")
    value: CellValue = d("Value to write.")
    op_index: int = d("Source operation index in the change set.", ge=0)
    table_id: Slug | None = d("Table, if any.", default=None)
    column_id: Slug | None = d("Column, if any.", default=None)
    row_key: RowKey | None = d("Row key, if any.", default=None)


class AppendRowOp(Contract):
    """Patcher input: append one row at a sheet row index, copying styles and filling formulas down."""

    kind: Literal["append_row"] = d("Resolved op kind.")
    file_id: FileId = d("Workbook.")
    sheet: SheetName = d("Sheet.")
    table_id: Slug = d("Table.")
    table_object: str | None = d("Excel table object to extend, if any.", default=None)
    row: int = d("Sheet row number of the new row.", ge=1)
    style_from_row: int = d("Row whose styles the new row copies.", ge=1)
    cells: list[ResolvedCell] = d("Input cells of the row.", min_length=1)
    formula_cells: list[CellRef] = d(
        "Cells of calculated columns to fill down in relative form.", default_factory=list
    )
    op_index: int = d("Source operation index.", ge=0)
    row_offset: int = d("Index of the row within the append_rows operation.", ge=0)


ResolvedOp = TypeAliasType("ResolvedOp", Annotated[WriteCellOp | AppendRowOp, Field(discriminator="kind")])
_TYPE_ALIAS_DOCS["ResolvedOp"] = (
    "Cell-level operation consumed by the surgical patcher (X2), produced by the resolver (X6)."
)


class OpResolution(Contract):
    """Result of resolving operations (X6 resolve): either resolved ops or issues, never both."""

    resolved: list[ResolvedOp] = d("Resolved operations, when there are no issues.", default_factory=list)
    issues: list[Reason] = d("Issues (OpIssue); non-empty means nothing was resolved.", default_factory=list)


# ---------------------------------------------------------------------------
# Impact report (W8)
# ---------------------------------------------------------------------------


class LookalikeNote(Contract):
    """A change that looks identical but uses different characters."""

    kind: Literal[
        "arabic_persian_letters", "digits_as_text", "mixed_digit_sets", "invisible_characters", "homoglyph"
    ] = d("Kind. homoglyph: Latin text with a Cyrillic or Greek letter that renders alike.")
    detail: str | None = d("Which characters.", default=None)


class DirectChange(Contract):
    """A cell written by the change set."""

    address: CellAddress = d("Cell (file_id set).")
    before: CellValue = d("Value before.")
    after: CellValue = d("Value after.")
    op_index: int = d("Operation that wrote it.", ge=0)
    table_id: Slug | None = d("Table.", default=None)
    column_id: Slug | None = d("Column.", default=None)
    row_key: RowKey | None = d("Row key.", default=None)
    lookalike: LookalikeNote | None = d("Set when before and after look identical.", default=None)


class EngineValue(Contract):
    """A cell's value before and after the change from one source."""

    source: ValueSource = d("cached value, or an engine's recalculation.")
    before: CellValue | None = d("Before; None if not computed.", default=None)
    after: CellValue | None = d("After; None if not computed.", default=None)


class DependentCell(Contract):
    """A formula cell that depends on a changed cell."""

    cell: CellRef = d("Cell.")
    formula: str = d("Formula as stored (A1).")
    table_id: Slug | None = d("Table.", default=None)
    column_id: Slug | None = d("Column.", default=None)
    row_key: RowKey | None = d("Row key.", default=None)
    values: list[EngineValue] = d("Values per source.", min_length=1)
    moved: bool = d("Value changed.")
    engines_agree: bool = d("Both engines computed the same after value.")


class DependentGroup(Contract):
    """Dependent formulas of one sheet of one workbook."""

    file_id: FileId = d("Workbook.")
    workbook_name: FileName = d("File name for display.")
    sheet: SheetName = d("Sheet.")
    count: int = d("Dependent cells in this group, including those not listed.", ge=0)
    cells: list[DependentCell] = d("Listed cells (moved cells first).", default_factory=list)
    truncated: bool = d("True when not every cell is listed.", default=False)


class RuleOutcome(Contract):
    """One rule's result in an impact report."""

    rule_id: RuleId = d("Rule.")
    kind: str = d("Rule kind.")
    status: ItemStatus = d("Rule review state at the time.")
    file_ids: list[FileId] = d("Workbooks the rule spans.", min_length=1)
    template: MessageTemplate = d("Rule sentence.")
    support_before: Support | None = d("Support before the change.", default=None)
    support_after: Support = d("Support after the change.")
    violations: list[RuleViolation] = d(
        "New violations (newly_violated) or existing ones (pre_existing); empty otherwise.",
        default_factory=list,
    )
    effect: Literal["blocks", "warns", "none"] = d(
        "blocks: confirmed rule newly violated; warns: unconfirmed rule (>= 99% support) newly violated."
    )


class RuleResults(Contract):
    """Every rule of every affected and linked workbook, split by outcome."""

    held: list[RuleOutcome] = d("Rules that hold before and after.", default_factory=list)
    newly_violated: list[RuleOutcome] = d("Rules the change breaks.", default_factory=list)
    newly_satisfied: list[RuleOutcome] = d("Rules the change repairs.", default_factory=list)
    pre_existing: list[RuleOutcome] = d(
        "Violations that existed before and still exist.", default_factory=list
    )


class IntegrityIssue(Contract):
    """A formula-integrity problem at a cell."""

    address: CellAddress = d("Cell.")
    detail: MessageTemplate = d("Explanation.")


class IntegrityResult(Contract):
    """One formula-integrity check."""

    check: Literal[
        "no_formula_replaced",
        "uniformity_kept",
        "aggregation_covers_rows",
        "no_reference_to_empty",
        "no_new_error_value",
    ] = d("Check.")
    ok: bool = d("Passed.")
    issues: list[IntegrityIssue] = d("Problems found.", default_factory=list)
    count: int = d("Issues found (issues may list fewer).", default=0, ge=0)


class UnresolvedReach(Contract):
    """An unresolved item the change could reach."""

    item: UnresolvedItem = d("The unresolved item.")
    reached_from: list[CellAddress] = d("Changed cells that may reach it.", default_factory=list)


class EngineDisagreement(Contract):
    """A cell where the engines disagree after the change; it goes to a person."""

    address: CellAddress = d("Cell.")
    values: list[EngineValue] = d("Each engine's values.", min_length=2)


class ImpactSummary(Contract):
    """Counts for the top of the impact tab."""

    direct_cells: int = d("Cells written.", ge=0)
    dependent_cells: int = d("Dependent formula cells.", ge=0)
    moved_cells: int = d("Dependent cells whose value changed.", ge=0)
    files_affected: int = d("Workbooks with a written cell or a dependent formula.", ge=0)
    rules_checked: int = d("Rules checked.", ge=0)
    newly_violated: int = d("Rules newly violated.", ge=0)
    unresolved: int = d("Unresolved items reached.", ge=0)
    engine_disagreements: int = d("Cells where engines disagree.", ge=0)


class ImpactReport(Contract):
    """Everything a change set affects, everywhere: direct cells, dependents in every sheet and linked
    workbook with before and after per engine, every rule re-checked, formula integrity, unresolved items."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: ImpactReportId = d("Report id.")
    desk_id: DeskId = d("Desk.")
    change_set_id: ChangeSetId | None = d("Change set; None for a preview.", default=None)
    created_at: AwareDatetime = d("When computed.")
    base_files: list[FileVersionRef] = d("Workbooks changed, at their base versions.", min_length=1)
    linked_files: list[FileVersionRef] = d("Linked workbooks recalculated with them.", default_factory=list)
    model_versions: list[ModelVersionId] = d("Model versions used.", default_factory=list)
    engines: dict[str, str] = d("Engine name to version.", default_factory=dict)
    direct: list[DirectChange] = d("Cells written.", default_factory=list)
    dependents: list[DependentGroup] = d("Dependent formulas by workbook and sheet.", default_factory=list)
    rules: RuleResults = d("Rule results.", default_factory=RuleResults)
    formula_integrity: list[IntegrityResult] = d("Formula-integrity checks.", default_factory=list)
    unresolved: list[UnresolvedReach] = d("Unresolved items reached.", default_factory=list)
    engine_disagreements: list[EngineDisagreement] = d("Engine disagreements.", default_factory=list)
    uncomputed: list[CellAddress] = d(
        "Cells no engine could compute (cached value removed).", default_factory=list
    )
    summary: ImpactSummary = d("Counts.")
    blocking: bool = d("True when the change cannot proceed (confirmed rule broken, new error value ...).")
    reasons: list[Reason] = d("Blocking reasons and warnings.", default_factory=list)


# ---------------------------------------------------------------------------
# Check results (C1, C2, X5, X6)
# ---------------------------------------------------------------------------


class ProofViolation(Contract):
    """One proof failure."""

    kind: Literal[
        "extra_cell",
        "missing_cell",
        "formula_changed",
        "style_changed",
        "part_changed",
        "count_changed",
        "value_mismatch",
    ] = d("Kind.")
    file_id: FileId = d("Workbook.")
    part: str | None = d("Package part, if part-level.", default=None)
    address: CellAddress | None = d("Cell, if cell-level.", default=None)
    expected: str | None = d("Expected (text form).", default=None)
    actual: str | None = d("Found (text form).", default=None)


class Proof(Contract):
    """Post-apply proof (X5 prove): only the planned cells differ."""

    ok: bool = d("No violation.")
    violations: list[ProofViolation] = d("Violations.", default_factory=list)


class PatchReport(Contract):
    """What the surgical patcher did (X2)."""

    file_id: FileId = d("Workbook.")
    output_sha256: Sha256 = d("Hash of the patched copy.")
    parts_changed: list[str] = d("Package parts rewritten.")
    cells_written: int = d("Cells written.", ge=0)
    rows_appended: int = d("Rows appended.", ge=0)
    tables_extended: list[str] = d("Table objects whose reference was extended.", default_factory=list)
    cells_styled: list[CellRef] = d(
        "Empty cells styled from the style row of an appended row (not written).", default_factory=list
    )


class HygieneResult(Contract):
    """One hygiene rule (X6 check_hygiene)."""

    rule: Literal[
        "protection_unchanged",
        "no_new_external_links",
        "no_new_macros",
        "no_new_volatile_functions",
        "no_data_leaking_functions",
        "defined_names_intact",
        "no_new_hidden_sheets",
        "only_cell_write_parts_changed",
    ] = d("Rule.")
    ok: bool = d("Passed.")
    addresses: list[CellAddress] = d("Offending cells.", default_factory=list)
    detail: str | None = d("Explanation.", default=None)


class ValueVerdict(Contract):
    """The checker's verdict on one proposed value."""

    op_index: int = d("Operation.", ge=0)
    row_offset: int | None = d("Row within append_rows.", default=None, ge=0)
    column_id: Slug | None = d("Column (None for set_cell).", default=None)
    proposed: str | None = d("Proposed value (text form).", default=None)
    verdict: Literal["agree", "disagree", "cannot_tell"] = d("Verdict.")
    checker_value: str | None = d("Value the checker derived from the source.", default=None)
    note: str | None = d("Short reason.", default=None)


class CheckerVerdict(Contract):
    """Checker step result (C2): a model of another family, given only the source evidence."""

    model: ModelInfo = d("Checker model.")
    maker_family: str = d("Maker's model family (must differ).")
    verdicts: list[ValueVerdict] = d("Per-value verdicts.")


class CheckResult(Contract):
    """Result of one validation step of a change set."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: CheckResultId = d("Result id.")
    change_set_id: ChangeSetId = d("Change set.")
    check: Literal["resolve", "patch", "proof", "impact", "hygiene", "evidence", "checker", "rebase"] = d(
        "Step."
    )
    status: Literal["passed", "failed", "warning", "skipped", "error"] = d(
        "failed: blocks; warning: raises the tier; error: the step itself broke (retry or incident)."
    )
    started_at: AwareDatetime = d("Start.")
    finished_at: AwareDatetime = d("End.")
    reasons: list[Reason] = d("Reasons for failure or warning.", default_factory=list)
    patch: list[PatchReport] = d("Patch reports (patch step).", default_factory=list)
    proof: Proof | None = d("Proof (proof step).", default=None)
    hygiene: list[HygieneResult] = d("Hygiene results (hygiene step).", default_factory=list)
    checker: CheckerVerdict | None = d("Checker verdict (checker step).", default=None)
    impact_report_id: ImpactReportId | None = d("Impact report (impact step).", default=None)
    evidence_sha256: list[Sha256] = d(
        "Evidence-store objects written (pre-images, proposed files).", default_factory=list
    )


# ---------------------------------------------------------------------------
# Change sets (C1-C4)
# ---------------------------------------------------------------------------


class ChangeSetState(StrEnum):
    """Change set lifecycle. draft -> validating -> (rejected_by_checks | waiting_approval | shadow) ->
    approved -> applying -> (applied | stale | failed); applied -> reverted."""

    draft = "draft"
    validating = "validating"
    rejected_by_checks = "rejected_by_checks"
    waiting_approval = "waiting_approval"
    approved = "approved"
    applying = "applying"
    applied = "applied"
    stale = "stale"
    reverted = "reverted"
    failed = "failed"
    shadow = "shadow"


class ChangeSetFile(Contract):
    """A file a change set touches, at its base version."""

    base: FileVersionRef = d("Base version the operations apply to.")
    etag: str | None = d("Library ETag recorded at checkout.", default=None)
    model_version_id: ModelVersionId | None = d("Model of the base version, for workbooks.", default=None)
    checkout_id: CheckoutId | None = d("Checkout the bot read.", default=None)


class CellSelection(Contract):
    """Part of a change set: an operation, a row of it, or one column of it."""

    op_index: int = d("Operation.", ge=0)
    row_offset: int | None = d("Row within append_rows; None for all rows.", default=None, ge=0)
    column_id: Slug | None = d("Column; None for all columns.", default=None)


class StateTransition(Contract):
    """One state change of a change set."""

    from_state: ChangeSetState | None = d("State before; None at creation.", default=None)
    to_state: ChangeSetState = d("State after.")
    at: AwareDatetime = d("When.")
    by: Actor = d("Who or what.")
    reasons: list[Reason] = d("Why.", default_factory=list)


class AppliedFile(Contract):
    """Result of applying to one file."""

    file_id: FileId = d("File.")
    new_version: FileVersionRef = d("Version written.")
    pre_image_sha256: Sha256 = d("Evidence-store hash of the bytes before.")
    proof_ok: bool = d("Post-apply proof passed.")


class ChangeSet(Contract):
    """A proposed bundle of operations with evidence, against specific file versions. Applied only after
    its checks and approvals, by the Desk service, never by a bot."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: ChangeSetId = d("Change set id.")
    desk_id: DeskId = d("Desk.")
    state: ChangeSetState = d("Current state.")
    purpose: Literal["normal", "revert", "mutation"] = d(
        "normal; revert (restores pre-images); mutation (V3 test mutant, never queued, shown or applied)."
    )
    title: str = d("Short title by the maker.", max_length=300)
    summary: str | None = d("What and why, by the maker.", default=None, max_length=8000)
    task_type: TaskType = d("Task type for autonomy accounting.")
    maker: Actor = d("AI employee (or service for reverts) that proposed it.")
    maker_model: ModelInfo | None = d("Model that produced the values.", default=None)
    on_behalf_of: Principal | None = d(
        "Person the bot acted for; can never approve it (nor can anyone in instructions[].by). Derived by the "
        "server from the work item or decision the change set answers, never taken from bot input.",
        default=None,
    )
    instructions: list[ResolvedInstruction] = d(
        "Server-resolved person instructions cited as evidence by the ops.", default_factory=list
    )
    work_item_id: WorkItemId | None = d("Work item it answers.", default=None)
    files: list[ChangeSetFile] = d("Files touched (all locked together at apply).", min_length=1)
    ops: list[ChangeOp] = d("Operations in order.", min_length=1)
    excluded: list[CellSelection] = d(
        "Parts rejected per cell by an approver (narrowing).", default_factory=list
    )
    resolved_ops: list[ResolvedOp] = d("Cell-level operations after resolution.", default_factory=list)
    shadow: bool = d("Workbook is in shadow: the set stops at state shadow.", default=False)
    tier: Tier | None = d("Risk tier once validated.", default=None)
    tier_reasons: list[Reason] = d("Why this tier.", default_factory=list)
    rejection_reasons: list[Reason] = d("Why rejected_by_checks, stale or failed.", default_factory=list)
    attempt: int = d("1 for a first proposal; resubmissions count up to the desk's limit.", default=1, ge=1)
    previous_attempt_id: ChangeSetId | None = d("Previous attempt this resubmits.", default=None)
    rebased_from_id: ChangeSetId | None = d("Change set this was re-based from.", default=None)
    reverts_id: ChangeSetId | None = d("Change set this reverts.", default=None)
    impact_report_id: ImpactReportId | None = d("Latest impact report.", default=None)
    check_result_ids: list[CheckResultId] = d("Validation step results.", default_factory=list)
    decision_ids: list[DecisionId] = d("Decisions raised for it.", default_factory=list)
    applied: list[AppliedFile] = d("Apply results per file.", default_factory=list)
    history: list[StateTransition] = d("State history, oldest first.", default_factory=list)
    created_at: AwareDatetime = d("Created.")
    updated_at: AwareDatetime = d("Last state change.")


class BaseFile(Contract):
    """A file and the version a draft is based on."""

    file_id: FileId = d("File.")
    base_version_id: FileVersionId = d("Version the bot read (from checkout or file_info).")


class ChangeSetDraft(Contract):
    """What a bot sends to preview_change_set and propose_change_set. It carries no identity: the maker is
    the authenticated employee and the on-behalf-of person is derived from work_item_id or cited decisions."""

    files: list[BaseFile] = d("Every file the ops touch, with base versions.", min_length=1)
    ops: list[Op] = d("Operations.", min_length=1, max_length=500)
    title: str = d("Short title.", min_length=1, max_length=300)
    summary: str | None = d("What and why.", default=None, max_length=8000)
    task_type: TaskType = d("Task type.")
    work_item_id: WorkItemId | None = d("Work item it answers.", default=None)
    previous_attempt_id: ChangeSetId | None = d("Rejected change set this resubmits.", default=None)


class PreviewResult(Contract):
    """Result of preview_change_set: nothing is stored."""

    issues: list[Reason] = d("Op issues; when non-empty there is no impact report.", default_factory=list)
    impact_report: ImpactReport | None = d("Impact report when the ops resolve.", default=None)
    tier_estimate: Tier | None = d("Tier it would get, before the checker.", default=None)
    tier_reasons: list[Reason] = d("Why.", default_factory=list)


class ProposeResult(Contract):
    """Result of propose_change_set."""

    change_set_id: ChangeSetId = d("Created change set; validation continues asynchronously.")
    state: ChangeSetState = d("State at return (usually validating).")
    issues: list[Reason] = d("Issues found synchronously, if any.", default_factory=list)


class ChangeSetStatus(Contract):
    """Short status of a change set for bots."""

    id: ChangeSetId = d("Change set.")
    state: ChangeSetState = d("State.")
    tier: Tier | None = d("Tier.", default=None)
    reasons: list[Reason] = d("Rejection or tier reasons.", default_factory=list)
    decision_ids: list[DecisionId] = d("Open or closed decisions.", default_factory=list)
    impact_summary: ImpactSummary | None = d("Impact counts.", default=None)
    updated_at: AwareDatetime = d("Last change.")


# ---------------------------------------------------------------------------
# Desks (DK1, DK2)
# ---------------------------------------------------------------------------


class RoleAssignment(Contract):
    """A role given to a person or group."""

    role: DeskRole = d("Role.")
    principal: Principal = d("Person or group.")


class DeskFolder(Contract):
    """A folder attached to a desk; the desk works only inside its folders."""

    id: FolderId = d("Folder id.")
    path: LibraryPath = d(
        "Nextcloud path relative to the attaching user's root (no leading '/'). Display only: the folder is "
        "addressed by nc_file_id."
    )
    nc_file_id: int = d(
        "The library's node id that pins the folder checked at attach time, for any backend: the Nextcloud file "
        "id, or the built-in library's node id (library_nodes). The name is kept for compatibility.",
        ge=1,
    )
    access: Literal["read", "write"] = d(
        "Most the desk may do here: write only if the attaching user could write. Read-only folders are never "
        "changed by the desk."
    )
    kind: Literal["team_folder", "attached", "shared_in"] = d(
        "team_folder: created for the desk; attached: an existing folder; shared_in: shared with the desk."
    )
    layout_created: bool = d(
        "Standard layout (Inbox, Documents, Books, Reports, Archive) created.", default=False
    )
    attached_at: AwareDatetime = d("When attached.")
    attached_by: Actor = d("Who attached it.")


class ThresholdScope(Contract):
    """What a threshold applies to; absent fields widen the scope."""

    file_id: FileId | None = d("Workbook.", default=None)
    table_id: Slug | None = d("Table.", default=None)
    column_id: Slug | None = d("Column.", default=None)


class Threshold(Contract):
    """Materiality thresholds: M1 (T1 ceiling), M2 (T3 floor), N (bulk cells for T3)."""

    scope: ThresholdScope = d("Scope.")
    m1: DecimalStr | None = d("Values below M1 may be T1.", default=None)
    m2: DecimalStr | None = d("Values at or above M2 are T3.", default=None)
    bulk_n: int | None = d("Change sets touching more than N cells are T3.", default=None, ge=1)
    currency: Currency | None = d("Currency of m1 and m2.", default=None)
    source: Literal["owner", "derived"] = d("Set by the owner, or derived (M2 = 95th percentile, N = 50).")
    updated_at: AwareDatetime = d("Last change.")


class AutonomyEvidence(Contract):
    """Measured evidence for an autonomy level (production data only)."""

    shadow_items: int = d("Shadow items compared.", ge=0)
    shadow_agreement: Ratio | None = d("Share of values equal to what people entered.", default=None)
    approved_values: int = d("Approved values observed.", ge=0)
    unchanged_ratio: Ratio | None = d("Share of approved values never corrected.", default=None)
    weeks_without_error: int = d("Weeks without an after-the-fact error above materiality.", ge=0)
    canary_catch: Ratio | None = d("Desk canary catch rate.", default=None)
    mutation_catch: Ratio | None = d("Workbook mutation catch rate.", default=None)
    measured_at: AwareDatetime = d("When measured.")


class AutonomyEntry(Contract):
    """Autonomy level of one workbook and task type."""

    file_id: FileId = d("Workbook.")
    task_type: TaskType = d("Task type.")
    level: AutonomyLevel = d("Level.")
    since: AwareDatetime = d("Since when.")
    set_by: Actor = d("Owner (promotion) or service (default, demotion).")
    evidence: AutonomyEvidence | None = d("Evidence at the last change.", default=None)
    reason: Reason | None = d("Reason for a demotion.", default=None)


class AiEmployee(Contract):
    """An AI employee of a desk (a Forge bot)."""

    id: EmployeeId = d("Employee id.")
    role: AiRole = d("Role.")
    display_name: str = d("Name shown to people.")
    forge_bot_id: str | None = d("Bot id in Forge.", default=None)
    model_alias: ModelAlias = d("Default model tier.")
    stopped: bool = d("Per-employee stop flag; blocks proposals.", default=False)
    stopped_reason: str | None = d("Why stopped.", default=None)


class AiTeam(Contract):
    """The desk's AI team in Forge."""

    forge_instance_id: ForgeInstanceId = d("Forge instance hosting it.")
    forge_team_id: str = d("Team id in Forge.")
    trigger_id: str | None = d("Forge trigger receiving batched events.", default=None)
    employees: list[AiEmployee] = d("Employees (at most five).", max_length=5)


class LibraryAccounts(Contract):
    """The desk's two library accounts (names only; credentials never leave the Desk service)."""

    read_account: str = d("Account used for all AI reading.")
    applier_account: str = d("Account that writes approved change sets.")


class DeskQuotas(Contract):
    """Quotas set by IT."""

    max_workbooks: int | None = d("Onboarded workbooks.", default=None, ge=0)
    max_change_sets_per_day: int | None = d("Proposals per day.", default=None, ge=0)
    max_ai_runs_per_day: int | None = d("Forge runs per day.", default=None, ge=0)
    storage_gb: int | None = d("Team folder size.", default=None, ge=0)


class ClosedPeriod(Contract):
    """A closed accounting period: changes dated within it are T3."""

    file_id: FileId | None = d("Workbook; None for all.", default=None)
    table_id: Slug | None = d("Table.", default=None)
    date_column_id: Slug | None = d("Date column deciding the period.", default=None)
    through: _dt.date = d("Closed through this date, inclusive.")


class DeskSettings(Contract):
    """Desk settings."""

    language: Lang = d("Default language for messages.", default=Lang.en)
    canary_rate: Ratio = d("Share of an approver's queue planted as canaries (0.01-0.02).", default=0.01)
    auto_sample_rate: Ratio = d("Share of auto-applied work sampled for re-performance.", default=0.03)
    approver_queue_cap: int = d("Open decisions per approver before routing elsewhere.", default=200, ge=1)
    max_resubmissions: int = d("Resubmissions before a decision is raised.", default=3, ge=0)
    closed_periods: list[ClosedPeriod] = d("Closed periods.", default_factory=list)


class Desk(Contract):
    """A team's unit of work: folders, people, workbooks, AI team and settings."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: DeskId = d("Desk id.")
    name: str = d("Name, any script.", min_length=1, max_length=200)
    description: str | None = d("Description.", default=None, max_length=4000)
    state: Literal["provisioning", "active", "suspended", "archived"] = d("Lifecycle state.")
    created_at: AwareDatetime = d("Created.")
    created_by: Principal = d("Creator.")
    roles: list[RoleAssignment] = d("Roles; at least one owner.", min_length=1)
    single_approver: bool = d("Fewer than two distinct people can approve; recorded on every approval.")
    folders: list[DeskFolder] = d("Attached folders.", default_factory=list)
    thresholds: list[Threshold] = d("Thresholds, most specific scope wins.", default_factory=list)
    autonomy: list[AutonomyEntry] = d("Autonomy per workbook and task type.", default_factory=list)
    quotas: DeskQuotas = d("Quotas.", default_factory=DeskQuotas)
    ai_team: AiTeam | None = d("AI team; None while provisioning or without Forge.", default=None)
    library_accounts: LibraryAccounts | None = d("Library account names.", default=None)
    settings: DeskSettings = d("Settings.", default_factory=DeskSettings)


# ---------------------------------------------------------------------------
# Findings (K1, H1, W9)
# ---------------------------------------------------------------------------


class FindingSubject(Contract):
    """What a finding is about."""

    file_id: FileId | None = d("Workbook or document file.", default=None)
    version_id: FileVersionId | None = d("Version where found.", default=None)
    table_id: Slug | None = d("Table.", default=None)
    row_key: RowKey | None = d("Row.", default=None)
    cells: list[CellAddress] = d("Cells.", default_factory=list)
    document_sha256: Sha256 | None = d("Document, for document-to-book findings.", default=None)


class FindingRuling(Contract):
    """A person's ruling on a finding."""

    verdict: Literal["fix_needed", "not_a_problem", "waive_rule"] = d("Ruling.")
    by: Actor = d("Who.")
    at: AwareDatetime = d("When.")
    note: str | None = d("Note.", default=None)


class Finding(Contract):
    """A discrepancy found by a rule, a declared check, a human edit or an AI employee."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: FindingId = d("Finding id.")
    desk_id: DeskId = d("Desk.")
    key: str = d("Stable key: reruns update the same finding.", min_length=1, max_length=512)
    source: Literal["rule_exception", "reconciliation", "human_change", "onboarding", "ai_employee"] = d(
        "Origin."
    )
    rule_id: RuleId | None = d("Rule, for rule exceptions.", default=None)
    model_version_id: ModelVersionId | None = d("Model version, for rule exceptions.", default=None)
    check_id: str | None = d("Declared reconciliation check.", default=None)
    match_rule_id: str | None = d("Reconciliation match rule.", default=None)
    severity: Literal["info", "low", "medium", "high"] = d("Severity.")
    status: Literal["open", "resolved", "not_a_problem", "closed_not_reproduced", "waived"] = d("Status.")
    title: MessageTemplate = d("Title.")
    subject: FindingSubject = d("Subject.")
    citations: list[CitationId] = d("Supporting citations.", default_factory=list)
    amount: Money | None = d("Amount at stake.", default=None)
    opened_by: Actor = d("Who opened it.")
    opened_at: AwareDatetime = d("First seen.")
    last_seen_at: AwareDatetime = d("Last reproduced.")
    run_count: int = d("Runs that reproduced it.", default=1, ge=1)
    closed_at: AwareDatetime | None = d("Closed.", default=None)
    ruling: FindingRuling | None = d("Ruling.", default=None)
    decision_id: DecisionId | None = d("Ruling decision.", default=None)


class OpenFindingRequest(Contract):
    """open_finding tool input."""

    title: str = d("Title.", min_length=1, max_length=300)
    detail: str = d("What is wrong and why.", max_length=8000)
    severity: Literal["info", "low", "medium", "high"] = d("Severity.")
    subject: FindingSubject = d("Subject.")
    citations: list[CitationId] = d("Supporting citations.", default_factory=list)
    amount: Money | None = d("Amount at stake.", default=None)


# ---------------------------------------------------------------------------
# Decisions (C3)
# ---------------------------------------------------------------------------


class DecisionKind(StrEnum):
    """Kinds of things waiting for a person."""

    change_approval = "change_approval"
    disputed_reading = "disputed_reading"
    finding_ruling = "finding_ruling"
    model_confirmation = "model_confirmation"
    model_drift = "model_drift"
    filing_ambiguity = "filing_ambiguity"
    question = "question"
    shadow_disagreement = "shadow_disagreement"


class DecisionRefs(Contract):
    """What a decision is about; which fields are set depends on the kind."""

    change_set_id: ChangeSetId | None = d("change_approval.", default=None)
    extraction_id: ExtractionId | None = d("disputed_reading.", default=None)
    field_name: str | None = d("disputed_reading: field, or section.index.field for rows.", default=None)
    finding_id: FindingId | None = d("finding_ruling.", default=None)
    file_id: FileId | None = d("model_confirmation, model_drift, filing_ambiguity.", default=None)
    model_version_id: ModelVersionId | None = d(
        "model_confirmation, model_drift (new version).", default=None
    )
    from_model_version_id: ModelVersionId | None = d("model_drift: version in force.", default=None)
    shadow_comparison_id: ShadowComparisonId | None = d("shadow_disagreement.", default=None)
    work_item_id: WorkItemId | None = d("question: the item the bot was working on.", default=None)
    employee_id: EmployeeId | None = d("question: the asking employee.", default=None)


class DecisionOption(Contract):
    """A choice offered to the person."""

    id: str = d("Option id.", pattern=r"^[a-z0-9_]{1,64}$")
    label: MessageTemplate = d("Label.")
    value: str | None = d("Value the option stands for (e.g. a reader's reading).", default=None)


class KeyFigure(Contract):
    """The figure a T3 approver must type; the expected value is never sent to the client."""

    label: MessageTemplate = d("What to type, e.g. the invoice total.")
    selection: CellSelection = d("Where the figure is in the change set.")


class ApprovalPolicy(Contract):
    """Who must approve (DK1 approval_policy)."""

    approvals_required: int = d("Distinct approvals needed (2 for T3, 1 in single-approver mode).", ge=0)
    second_approver_required: bool = d("One approval must come from a second approver.", default=False)
    requires_typed_figure: bool = d("Approver must type the key figure.", default=False)
    key_figure: KeyFigure | None = d("Key figure spec.", default=None)
    eligible: list[Principal] = d("Who may approve.", default_factory=list)
    excluded_user_ids: list[str] = d(
        "Never eligible: maker's principal and on-behalf-of user.", default_factory=list
    )
    single_approver_mode: bool = d("Desk runs in single-approver mode.", default=False)


class CellVerdict(Contract):
    """Per-cell accept or reject, optionally with a correction."""

    selection: CellSelection = d("Part of the change set.")
    verdict: Literal["accept", "reject"] = d("Verdict.")
    corrected_value: str | None = d(
        "Correct value, when the person supplies it (a strong label).", default=None
    )


class Approval(Contract):
    """One person's action on an approval decision."""

    by: Principal = d("Approver (a user).")
    at: AwareDatetime = d("When.")
    verdict: Literal["approve", "reject", "partial"] = d(
        "partial: some cells rejected; the set narrows and re-validates."
    )
    typed_figure_ok: bool | None = d("Typed figure matched (T3).", default=None)
    cell_verdicts: list[CellVerdict] = d("Per-cell verdicts.", default_factory=list)
    comment: str | None = d("Comment.", default=None)
    delegated_from: Principal | None = d("Approver who delegated to this one.", default=None)
    single_approver_mode: bool = d("Recorded under single-approver mode.", default=False)


class DecisionResolution(Contract):
    """Answer to a non-approval decision."""

    option_id: str | None = d("Chosen option.", default=None)
    value: str | None = d("Free value (e.g. the correct reading).", default=None)
    note: str | None = d("Note.", default=None)
    by: Actor = d("Who.")
    at: AwareDatetime = d("When.")


class Escalation(Contract):
    """Escalation state; decisions never expire silently."""

    level: int = d("0 until escalated, then 1, 2 ...", default=0, ge=0)
    escalate_at: AwareDatetime | None = d("Next escalation time.", default=None)
    escalated_to: list[Principal] = d("Who it was escalated to.", default_factory=list)


class Decision(Contract):
    """Something waiting for a person. Canary status is never part of this shape."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: DecisionId = d("Decision id.")
    desk_id: DeskId = d("Desk.")
    kind: DecisionKind = d("Kind.")
    status: Literal["open", "decided", "cancelled"] = d("Status.")
    optional: bool = d("May be ignored without consequence (shadow disagreements).", default=False)
    title: MessageTemplate = d("Title.")
    tier: Tier | None = d("Tier, for change approvals.", default=None)
    amount: Money | None = d("Largest amount involved, for ranking.", default=None)
    refs: DecisionRefs = d("What it is about.")
    question: str | None = d("Question text, for kind question.", default=None, max_length=4000)
    options: list[DecisionOption] = d("Choices offered.", default_factory=list)
    policy: ApprovalPolicy | None = d("Approval policy, for change approvals.", default=None)
    approvals: list[Approval] = d("Approvals so far.", default_factory=list)
    resolution: DecisionResolution | None = d("Answer, for non-approval kinds.", default=None)
    assigned_to: list[Principal] = d("Who it is routed to.", default_factory=list)
    delegated_to: Principal | None = d("Delegate.", default=None)
    escalation: Escalation = d("Escalation.", default_factory=Escalation)
    created_at: AwareDatetime = d("Created.")
    decided_at: AwareDatetime | None = d("Decided or cancelled.", default=None)


class DecisionAction(Contract):
    """An action a person takes on a decision (API)."""

    action: Literal["approve", "reject", "partial", "resolve", "delegate", "cancel"] = d("Action.")
    typed_figure: str | None = d("Typed key figure (T3).", default=None)
    cell_verdicts: list[CellVerdict] = d("Per-cell verdicts (partial).", default_factory=list)
    option_id: str | None = d("Chosen option (resolve).", default=None)
    value: str | None = d("Free value (resolve).", default=None)
    delegate_to: Principal | None = d("Delegate (delegate).", default=None)
    note: str | None = d("Comment.", default=None, max_length=4000)


# ---------------------------------------------------------------------------
# Library, workbooks, human changes (NC1, NC2, X1, H1, M1)
# ---------------------------------------------------------------------------


class LibraryEntry(Contract):
    """A file or folder in the desk's library."""

    file_id: FileId = d("File id (also for folders).")
    kind: Literal["file", "folder"] = d("Kind.")
    name: FileName = d("Name.")
    folder_id: FolderId = d("Attached folder it lies in.")
    path: LibraryPath = d("Path relative to the attached folder, ending in name.")
    media_type: MediaType | None = d("Media type, for files.", default=None)
    size: int | None = d("Bytes, for files.", default=None, ge=0)
    modified_at: AwareDatetime = d("Last modification.")
    version_id: FileVersionId | None = d("Current version.", default=None)
    etag: str | None = d("Library ETag.", default=None)
    tags: list[Tag] = d("Collaborative tags.", default_factory=list)
    onboarded: bool = d("A workbook with a model.", default=False)


class LibraryPage(Contract):
    """A page of library entries."""

    items: list[LibraryEntry] = d("Entries.")
    next_cursor: Cursor | None = d("Cursor for the next page.", default=None)


class FileVersion(Contract):
    """One stored version of a file."""

    id: FileVersionId = d("Version id.")
    file_id: FileId = d("File.")
    sha256: Sha256 = d("Hash.")
    size: int = d("Bytes.", ge=0)
    etag: str | None = d("Library ETag.", default=None)
    created_at: AwareDatetime = d("When stored.")
    author: Actor | None = d("Who wrote it, if known.", default=None)
    label: str | None = d("Version label (e.g. change set id and employee).", default=None)
    change_set_id: ChangeSetId | None = d("Change set that wrote it, for AI applies.", default=None)


class LockState(Contract):
    """Library lock and editor state of a file."""

    locked: bool = d("Locked.")
    locked_by: str | None = d("Lock owner.", default=None)
    editing_sessions: int = d("Open editor sessions.", default=0, ge=0)


class TableHold(Contract):
    """AI writes to a table are held (model drift not yet accepted)."""

    table_id: Slug = d("Table.")
    reason: Reason = d("Why.")
    decision_id: DecisionId | None = d("Drift decision.", default=None)


class WorkbookStatus(Contract):
    """Onboarding and model state of a workbook."""

    file_id: FileId = d("Workbook.")
    name: FileName = d("File name.")
    onboarding: Literal[
        "not_onboarded",
        "queued",
        "discovering",
        "awaiting_confirmation",
        "active",
        "read_only_for_ai",
        "failed",
    ] = d("Onboarding state.")
    progress: Ratio | None = d("Discovery progress.", default=None)
    model_version_id: ModelVersionId | None = d("Model in force.", default=None)
    draft_model_version_id: ModelVersionId | None = d("Model awaiting confirmation.", default=None)
    ai_access: AiAccess | None = d("AI access.", default=None)
    holds: list[TableHold] = d("Held tables.", default_factory=list)
    autonomy: list[AutonomyEntry] = d("Autonomy per task type.", default_factory=list)
    linked_file_ids: list[FileId] = d("Linked workbooks.", default_factory=list)
    error: str | None = d("Onboarding error.", default=None)


class FileInfo(Contract):
    """Everything about one library file."""

    entry: LibraryEntry = d("Entry.")
    versions: list[FileVersion] = d("Recent versions, newest first.", default_factory=list)
    lock: LockState | None = d("Lock state.", default=None)
    workbook: WorkbookStatus | None = d("Workbook state, for workbooks.", default=None)
    extraction_ids: list[ExtractionId] = d("Extractions, for documents.", default_factory=list)


class Checkout(Contract):
    """A read-only copy prepared for a bot; the download id works once."""

    id: CheckoutId = d("One-time download id.")
    file: FileVersionRef = d("Version checked out.")
    etag: str | None = d("Library ETag at checkout.", default=None)
    media_type: MediaType = d("Media type.")
    size: int = d("Bytes.", ge=0)
    download_path: str = d(
        "Server-generated URL path to fetch the bytes once, relative to the Desk service.",
        pattern=r"^/api/v1/checkouts/cko_[0-9A-Za-z][0-9A-Za-z_-]{0,63}/content$",
    )
    expires_at: AwareDatetime = d("Expiry.")


class InspectCell(Contract):
    """One cell as seen by xlsx_inspect."""

    cell: CellRef = d("Cell.")
    value: CellValue = d("Value.")
    formula: str | None = d("Formula (A1), if any.", default=None)
    number_format: str | None = d("Number format.", default=None)
    merged_in: RangeRef | None = d("Merged range it belongs to.", default=None)
    table_id: Slug | None = d("Model table.", default=None)
    column_id: Slug | None = d("Model column.", default=None)
    has_comment: bool = d("Has a comment.", default=False)


class InspectResult(Contract):
    """xlsx_inspect output."""

    file: FileVersionRef = d("Version inspected.")
    sheet: SheetName = d("Sheet.")
    range: RangeRef = d("Range inspected.")
    rtl: bool = d("Sheet is right-to-left.")
    cells: list[InspectCell] = d("Non-empty cells, row by row.")
    truncated: bool = d("More cells exist than returned.", default=False)


class CellDiff(Contract):
    """One differing cell between two versions (X4)."""

    address: CellAddress = d("Cell.")
    kind: Literal["direct", "ripple", "format_only", "added", "removed"] = d("Kind of difference.")
    before: CellValue | None = d("Before.", default=None)
    after: CellValue | None = d("After.", default=None)
    table_id: Slug | None = d("Table.", default=None)
    column_id: Slug | None = d("Column.", default=None)
    row_key: RowKey | None = d("Row.", default=None)
    lookalike: LookalikeNote | None = d("Looks identical, different characters.", default=None)
    overwrote_change_set_id: ChangeSetId | None = d(
        "AI change set whose value a person overwrote.", default=None
    )
    formula_before: str | None = d("Formula before (A1 text as stored, leading '=').", default=None)
    formula_after: str | None = d("Formula after (A1 text as stored, leading '=').", default=None)
    before_address: CellAddress | None = d(
        "Where the cell was before its row or column moved; absent for added cells.", default=None
    )
    changed: list[Literal["value", "formula", "format"]] = d(
        "What changed in this cell (empty when unknown).", default_factory=list
    )


class HumanChange(Contract):
    """A person's write to an onboarded workbook (H1)."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: HumanChangeId = d("Id.")
    desk_id: DeskId = d("Desk.")
    file_id: FileId = d("Workbook.")
    from_version: FileVersionRef = d("Previous version.")
    to_version: FileVersionRef = d("New version.")
    by: Actor = d("The person.")
    at: AwareDatetime = d("When written.")
    cells: list[CellDiff] = d("Differing cells.", default_factory=list)
    rows_added: int = d("Rows appended.", default=0, ge=0)
    structural: bool = d("Structure changed (raises model drift).", default=False)
    finding_ids: list[FindingId] = d("Findings opened for new rule violations.", default_factory=list)
    rebased_change_set_ids: list[ChangeSetId] = d(
        "Waiting change sets marked for re-basing.", default_factory=list
    )


class TimelineEntry(Contract):
    """One entry of a file's timeline."""

    at: AwareDatetime = d("When.")
    kind: Literal["version", "human_change", "change_set_applied", "revert", "model_version"] = d("Kind.")
    version_id: FileVersionId | None = d("File version.", default=None)
    human_change_id: HumanChangeId | None = d("Human change.", default=None)
    change_set_id: ChangeSetId | None = d("Change set.", default=None)
    model_version_id: ModelVersionId | None = d("Model version.", default=None)
    actor: Actor | None = d("Who.", default=None)


# ---------------------------------------------------------------------------
# Work items and questions (B1, M1)
# ---------------------------------------------------------------------------


WorkItemKind = TypeAliasType(
    "WorkItemKind",
    Literal[
        "document_received",
        "extraction_ready",
        "entry_needed",
        "change_set_rejected",
        "decision_returned",
        "finding_to_investigate",
        "reconciliation_leftover",
        "question_answered",
        "report_due",
        "other",
        "person_request",
    ],
)
_TYPE_ALIAS_DOCS["WorkItemKind"] = (
    "Kind of work item. person_request: a person asked the desk (POST requests)."
)


class WorkRefs(Contract):
    """Objects a work item or question refers to."""

    file_id: FileId | None = d("File.", default=None)
    document_sha256: Sha256 | None = d("Document.", default=None)
    extraction_id: ExtractionId | None = d("Extraction.", default=None)
    change_set_id: ChangeSetId | None = d("Change set.", default=None)
    finding_id: FindingId | None = d("Finding.", default=None)
    decision_id: DecisionId | None = d("Decision.", default=None)


class WorkItem(Contract):
    """A unit of work for an AI employee, pulled with next_items."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: WorkItemId = d("Item id.")
    desk_id: DeskId = d("Desk.")
    kind: WorkItemKind = d("Kind.")
    status: Literal["queued", "claimed", "done", "skipped", "needs_person"] = d("Status.")
    priority: int = d("0 (highest) to 9.", ge=0, le=9)
    role: AiRole | None = d("Role expected to handle it.", default=None)
    title: MessageTemplate = d("Title.")
    instructions: str | None = d("Instructions for the bot (English).", default=None, max_length=8000)
    refs: WorkRefs = d("Referenced objects.", default_factory=WorkRefs)
    claimed_by: EmployeeId | None = d("Claiming employee.", default=None)
    claim_expires_at: AwareDatetime | None = d(
        "Claim expiry; then the item returns to the queue.", default=None
    )
    created_at: AwareDatetime = d("Created.")
    request: str | None = d(
        "The person's request as written (any language), for person_request items.",
        default=None,
        max_length=8000,
    )
    requested_by: Actor | None = d(
        "The person who asked, filled by the server from the session (person_request items). Barred from "
        "approving change sets that cite this item (separation of duties).",
        default=None,
    )


class NextItemsRequest(Contract):
    """next_items tool input: claim up to limit items for the calling employee."""

    limit: int = d("Items to claim.", default=5, ge=1, le=50)
    kinds: list[WorkItemKind] = d("Only these kinds; empty for any.", default_factory=list)


class WorkItemList(Contract):
    """Claimed items."""

    items: list[WorkItem] = d("Items, highest priority first.")


class CompleteItemRequest(Contract):
    """complete_item tool input."""

    item_id: WorkItemId = d("Item.")
    outcome: Literal["done", "skipped", "needs_person"] = d("Outcome.")
    note: str | None = d("What was done.", default=None, max_length=8000)
    change_set_ids: list[ChangeSetId] = d("Change sets proposed for it.", default_factory=list)
    finding_ids: list[FindingId] = d("Findings opened for it.", default_factory=list)
    decision_ids: list[DecisionId] = d("Questions asked for it.", default_factory=list)


class AskHumanRequest(Contract):
    """ask_human tool input: raises a question decision."""

    question: str = d("The question, in the desk's language if known.", min_length=1, max_length=4000)
    options: list[str] = d("Up to six suggested answers.", default_factory=list, max_length=6)
    refs: WorkRefs = d("Context.", default_factory=WorkRefs)
    work_item_id: WorkItemId | None = d("Item being worked on.", default=None)
    urgency: Literal["normal", "high"] = d("Urgency.", default="normal")


class AskHumanResult(Contract):
    """ask_human tool output."""

    decision_id: DecisionId = d("The question decision; the answer comes back as a work item.")


# ---------------------------------------------------------------------------
# Events, audit, triggers (S3, A1, B1)
# ---------------------------------------------------------------------------


class EventType(StrEnum):
    """Event types on the audit chain and the live stream. Data keys of the 1.1.0 types:
    feedback.created {feedback_id, kind, screen} (service-wide, no desk_id, no feedback text);
    system.updated {from_version, to_version, alembic_head, rolled_back} (service-wide, appended by the updater);
    system.migrated {from_edition, to_edition, files, versions} (service-wide, appended by MG1)."""

    change_set_created = "change_set.created"
    change_set_state_changed = "change_set.state_changed"
    decision_created = "decision.created"
    decision_updated = "decision.updated"
    finding_opened = "finding.opened"
    finding_updated = "finding.updated"
    file_version_added = "file.version_added"
    human_change_recorded = "human_change.recorded"
    onboarding_progress = "onboarding.progress"
    model_version_saved = "model.version_saved"
    model_item_reviewed = "model.item_reviewed"
    autonomy_changed = "autonomy.changed"
    employee_activity = "employee.activity"
    extraction_completed = "extraction.completed"
    work_item_changed = "work_item.changed"
    desk_changed = "desk.changed"
    audit_checkpoint = "audit.checkpoint"
    feedback_created = "feedback.created"
    system_updated = "system.updated"
    system_migrated = "system.migrated"


class SubjectRef(Contract):
    """The object an event is about."""

    kind: Literal[
        "change_set",
        "decision",
        "finding",
        "file",
        "workbook_model",
        "desk",
        "employee",
        "extraction",
        "work_item",
        "human_change",
        "audit",
        "feedback",
        "system",
    ] = d("Kind.")
    id: str = d("Its id.")


class Event(Contract):
    """An event: appended to the audit chain and pushed on the desk's live stream.
    data carries the event's payload; its fields per type are documented in EventType's catalogue in
    office/contracts/README.md and never include secrets or document text beyond short labels."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: EventId = d("Event id.")
    seq: int = d("Per-desk stream sequence; clients replay from a cursor (Last-Event-ID).", ge=0)
    type: EventType = d("Type.")
    at: AwareDatetime = d("When.")
    desk_id: DeskId | None = d("Desk; None for service-wide events.", default=None)
    actor: Actor = d("Who or what caused it.")
    subject: SubjectRef = d("Object it is about.")
    data: dict[str, JsonScalar | list[JsonScalar]] = d(
        "Payload: small scalar fields, e.g. from_state, to_state, tier, progress.", default_factory=dict
    )


class AuditEntry(Contract):
    """One row of the hash-linked audit chain (S3)."""

    seq: int = d("Chain sequence, from 1.", ge=1)
    prev_hash: Sha256 = d("Hash of the previous entry (64 zeros for the first).")
    hash: Sha256 = d("sha256(prev_hash || canonical JSON of event).")
    event: Event = d("The event.")


class Checkpoint(Contract):
    """A signed audit checkpoint, written to the evidence store."""

    seq: int = d("Last sequence covered.", ge=1)
    root_hash: Sha256 = d("Hash of the entry at seq.")
    at: AwareDatetime = d("When signed.")
    key_id: str = d("Signing key id.")
    signature: str = d("Base64 Ed25519 signature over 'seq:root_hash:at'.")
    evidence_sha256: Sha256 | None = d("Evidence-store object holding the checkpoint.", default=None)


class ForgeTriggerPayload(Contract):
    """Body of the batched event posted to a desk's Forge trigger (B1). At most 256 KB, 120 per hour."""

    desk_id: DeskId = d("Desk.")
    idempotency_key: str = d("Key; duplicates are ignored.", min_length=8, max_length=128)
    items_waiting: int = d("Queued items.", ge=0)
    by_kind: dict[str, int] = d("Queued items per work-item kind.", default_factory=dict)
    oldest_at: AwareDatetime | None = d("Oldest queued item.", default=None)
    message: str = d(
        "One line for the bot, e.g. '12 items need attention; call next_items'.", max_length=1000
    )


# ---------------------------------------------------------------------------
# Quality: evaluation examples, shadow comparisons, metrics (V1, V2, Q1, G1)
# ---------------------------------------------------------------------------


class EvalInputs(Contract):
    """Inputs of an evaluation example, by reference (resolved from the evidence store only)."""

    document_sha256: Sha256 | None = d("Document.", default=None)
    page: int | None = d("Page.", default=None, ge=1)
    box: Box | None = d("Region.", default=None)
    extraction_id: ExtractionId | None = d("Extraction.", default=None)
    field_name: str | None = d("Field.", default=None)
    file: FileVersionRef | None = d("Workbook version.", default=None)
    model_version_id: ModelVersionId | None = d("Workbook model version.", default=None)
    change_set_id: ChangeSetId | None = d("Change set.", default=None)
    selection: CellSelection | None = d("Part of the change set.", default=None)
    rule_id: RuleId | None = d("Rule, for rule-relaxation examples.", default=None)
    finding_id: FindingId | None = d("Finding.", default=None)
    decision_id: DecisionId | None = d("Decision that produced the label.", default=None)


class ProducedValue(Contract):
    """What the AI produced."""

    value: str | None = d("Value (text form).", default=None)
    model: ModelInfo | None = d("Model.", default=None)
    reader: ReaderInfo | None = d("Reader.", default=None)


class EvalLabel(Contract):
    """The label: the right value or choice."""

    value: str | None = d("Right value.", default=None)
    choice: str | None = d("Right choice, e.g. a reader engine or a verdict.", default=None)
    by: Actor = d("Who provided it.")
    at: AwareDatetime = d("When.")


class ComponentVersions(Contract):
    """Versions in force when the example was captured."""

    models: list[ModelInfo] = d("Models.", default_factory=list)
    readers: list[ReaderInfo] = d("Readers.", default_factory=list)
    prompt_version: str | None = d("Prompt version.", default=None)
    skill_version: str | None = d("Skill version.", default=None)
    pipeline_version: str | None = d("Pipeline version.", default=None)


class EvalExample(Contract):
    """A labelled example captured from normal use (V1). Production data only."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: EvalExampleId = d("Id.")
    desk_id: DeskId = d("Desk.")
    data_kind: Literal["production"] = d("Always production: synthetic data is never stored as examples.")
    source: Literal[
        "approval_uncorrected",
        "rejection",
        "cell_correction",
        "dispute_resolution",
        "ai_cell_overwrite",
        "second_approval",
        "reperformance",
        "finding_not_a_problem",
    ] = d("Event that yielded it.")
    strength: Literal["weak", "strong"] = d("weak only for an uncorrected approval.")
    task: Literal["extraction_field", "book_value", "reader_choice", "rule_relaxation"] = d(
        "What it evaluates."
    )
    inputs: EvalInputs = d("Inputs.")
    produced: ProducedValue | None = d("What the AI produced.", default=None)
    label: EvalLabel = d("Label.")
    ai_was_correct: bool | None = d("Whether produced equals the label after normalisation.", default=None)
    versions: ComponentVersions = d("Component versions.", default_factory=ComponentVersions)
    created_at: AwareDatetime = d("Captured.")

    @model_validator(mode="after")
    def _strength(self) -> EvalExample:
        if (self.source == "approval_uncorrected") != (self.strength == "weak"):
            raise ValueError("strength is weak exactly when source is approval_uncorrected")
        return self


class ShadowCell(Contract):
    """One compared cell."""

    column_id: Slug = d("Column.")
    address: CellAddress | None = d("Cell the person wrote.", default=None)
    ai_value: CellValue | None = d("AI's proposed value.", default=None)
    human_value: CellValue | None = d("Person's value.", default=None)
    equal: bool = d("Equal after normalisation.")


class ShadowComparison(Contract):
    """A shadow proposal compared with what a person actually entered (V2)."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: ShadowComparisonId = d("Id.")
    desk_id: DeskId = d("Desk.")
    file_id: FileId = d("Workbook.")
    task_type: TaskType = d("Task type.")
    match: Literal["matched", "ai_only", "human_only"] = d(
        "Whether both sides exist for this document and row."
    )
    change_set_id: ChangeSetId | None = d("Shadow change set.", default=None)
    human_change_id: HumanChangeId | None = d("Human change.", default=None)
    document_sha256: Sha256 | None = d("Source document.", default=None)
    table_id: Slug | None = d("Table.", default=None)
    row_key: RowKey | None = d("Row.", default=None)
    cells: list[ShadowCell] = d("Compared cells.", default_factory=list)
    compared: int = d("Cells compared.", ge=0)
    agreed: int = d("Cells equal.", ge=0)
    candidate: bool = d("From a candidate model running beside the incumbent.", default=False)
    model: ModelInfo | None = d("Model of the proposal.", default=None)
    question_decision_id: DecisionId | None = d("Optional disagreement question.", default=None)
    created_at: AwareDatetime = d("Created.")


class MetricValue(Contract):
    """One measured figure, always labelled with its data kind."""

    name: Literal[
        "shadow_agreement",
        "straight_through_rate",
        "override_rate",
        "mutation_catch_rate",
        "canary_catch_rate",
        "checker_disagreement_rate",
        "reader_agreement",
        "approval_time_median_s",
        "fast_approval_share",
        "after_the_fact_errors",
        "unreconciled_items",
        "proposals",
        "applied",
        "rejected_by_checks",
        "tokens_per_task",
        "gpu_seconds_per_task",
    ] = d("Metric.")
    value: float | None = d("Value; None when the denominator is zero.", default=None)
    numerator: int | None = d("Numerator of a rate.", default=None, ge=0)
    denominator: int | None = d("Denominator of a rate.", default=None, ge=0)
    data_kind: DataKind = d("Data kind; only production may be called accuracy.")
    file_id: FileId | None = d("Workbook scope.", default=None)
    task_type: TaskType | None = d("Task-type scope.", default=None)
    employee_id: EmployeeId | None = d("Employee scope.", default=None)


class DeskMetrics(Contract):
    """Programme metrics of a desk for a period (Q1)."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    desk_id: DeskId = d("Desk.")
    data_kind: DataKind = d("Data kind of every figure in this document.")
    period_start: AwareDatetime = d("Period start.")
    period_end: AwareDatetime = d("Period end.")
    generated_at: AwareDatetime = d("When computed.")
    metrics: list[MetricValue] = d("Figures.")


# ---------------------------------------------------------------------------
# Tool and API request shapes
# ---------------------------------------------------------------------------


class LibrarySearchRequest(Contract):
    """library_search tool input."""

    query: str = d("Words to find in names and paths (any script).", min_length=1, max_length=500)
    folder_id: FolderId | None = d("Limit to one attached folder.", default=None)
    media_types: list[MediaType] = d("Limit to media types.", default_factory=list, max_length=20)
    modified_after: AwareDatetime | None = d("Only files modified after.", default=None)
    limit: int = d("Results.", default=20, ge=1, le=100)


class LibraryListRequest(Contract):
    """library_list tool input."""

    folder_id: FolderId | None = d("Attached folder; None lists the attached folders.", default=None)
    path: LibraryPath | None = d("Path inside it; None for its root (needs folder_id).", default=None)
    recursive: bool = d("Include subfolders.", default=False)
    cursor: Cursor | None = d("Cursor from a previous page.", default=None)
    limit: int = d("Entries.", default=100, ge=1, le=500)


class FileRequest(Contract):
    """Input naming one file (file_info)."""

    file_id: FileId = d("File.")


class CheckoutRequest(Contract):
    """checkout tool input."""

    file_id: FileId = d("File.")
    version_id: FileVersionId | None = d("Version; None for the current one.", default=None)


class WorkbookModelRequest(Contract):
    """workbook_model tool input."""

    file_id: FileId = d("Workbook.")
    version_id: FileVersionId | None = d(
        "Model of this file version; None for the model in force.", default=None
    )
    confirmed_rules_only: bool = d("Only confirmed rules.", default=False)


class GetExtractionRequest(Contract):
    """get_extraction tool input: give extraction_id, or a document hash or file."""

    extraction_id: ExtractionId | None = d("Extraction.", default=None)
    document_sha256: Sha256 | None = d("Document hash.", default=None)
    file_id: FileId | None = d("Document file (current version).", default=None)

    @model_validator(mode="after")
    def _one(self) -> GetExtractionRequest:
        if not (self.extraction_id or self.document_sha256 or self.file_id):
            raise ValueError("give extraction_id, document_sha256 or file_id")
        return self


class XlsxInspectRequest(Contract):
    """xlsx_inspect tool input; at most 5,000 cells are returned."""

    file_id: FileId = d("Workbook.")
    version_id: FileVersionId | None = d("Version; None for current.", default=None)
    sheet: SheetName = d("Sheet.")
    range: RangeRef = d("Range.")
    include_formulas: bool = d("Return formulas.", default=True)


class ChangeSetRef(Contract):
    """Input naming a change set (change_set_status)."""

    change_set_id: ChangeSetId = d("Change set.")


class DeskMetricsRequest(Contract):
    """desk_metrics tool input."""

    period_days: int = d("Days back from now.", default=30, ge=1, le=366)
    file_id: FileId | None = d("Limit to a workbook.", default=None)


class ApiError(Contract):
    """Error body of every non-2xx API response."""

    code: str = d("Error code, e.g. not_found, invalid_request, conflict, forbidden.", pattern=r"^[a-z_]+$")
    message: str = d("English message.")
    reasons: list[Reason] = d("Machine-readable details.", default_factory=list)
    request_id: str | None = d("Request id for support.", default=None)


class DeskMembership(Contract):
    """A desk the user belongs to."""

    desk_id: DeskId = d("Desk.")
    desk_name: str = d("Desk name.")
    roles: list[DeskRole] = d("User's roles.")


class Me(Contract):
    """The signed-in user."""

    user: Principal = d("User.")
    language: Lang = d("Preferred language (from the identity backend).")
    desks: list[DeskMembership] = d("Desks.")
    can_create_desk: bool = d("May create desks.", default=True)
    is_it_admin: bool = d("Sees all desks and quotas.", default=False)
    username: Username | None = d("Sign-in name, when the backend has one.", default=None)
    groups: list[Principal] = d("Groups the user belongs to.", default_factory=list)
    is_admin: bool = d(
        "Instance admin: manages accounts and groups and sees feedback, errors, usage and health. Sees a desk's "
        "content only as a member of that desk.",
        default=False,
    )
    password_change_required: bool = d(
        "The user must choose a new password (POST /auth/password) before anything else.", default=False
    )


class Health(Contract):
    """Service health."""

    status: Literal["ok", "degraded", "down"] = d("Status.")
    version: str = d("Service version.")
    contract_version: str = d("Contract version (CONTRACT_VERSION).")


class DeskCreate(Contract):
    """Create a desk."""

    name: str = d("Name.", min_length=1, max_length=200)
    description: str | None = d("Description.", default=None)
    owners: list[Principal] = d("Owners; defaults to the creator.", default_factory=list)
    approvers: list[Principal] = d("Approvers.", default_factory=list)
    second_approvers: list[Principal] = d("Second approvers.", default_factory=list)
    folder: Literal["new_team_folder", "attach_existing"] = d("Create a team folder or attach one.")
    attach_path: LibraryPath | None = d(
        "Folder to attach for attach_existing, relative to the creating user's Nextcloud root. The server "
        "checks the creating user can read it, as that user, before attaching.",
        default=None,
    )

    @model_validator(mode="after")
    def _attach_path_iff_attach(self) -> DeskCreate:
        if (self.folder == "attach_existing") != (self.attach_path is not None):
            raise ValueError("attach_path is required for attach_existing and not allowed otherwise")
        return self


class DeskUpdate(Contract):
    """Change desk name, description, settings or quotas (quotas: IT only)."""

    name: str | None = d("Name.", default=None)
    description: str | None = d("Description.", default=None)
    settings: DeskSettings | None = d("Settings.", default=None)
    quotas: DeskQuotas | None = d("Quotas (IT only).", default=None)


class RolesUpdate(Contract):
    """Replace the desk's roles (owners only)."""

    roles: list[RoleAssignment] = d("All role assignments.", min_length=1)


class AttachFolderRequest(Contract):
    """Attach a folder to the desk."""

    path: LibraryPath = d(
        "Folder to attach, relative to the calling user's Nextcloud root. The server checks the caller can "
        "read it, as that user (never as a service account), before attaching; otherwise folder_access_denied."
    )
    create_layout: bool = d("Create the standard layout in it.", default=False)


class ThresholdsUpdate(Contract):
    """Replace owner-set thresholds."""

    thresholds: list[Threshold] = d("Thresholds.")


class StopRequest(Contract):
    """Stop or resume an AI employee."""

    reason: str | None = d("Why.", default=None)


class ModelItemReview(Contract):
    """Review of one model item."""

    entity: Literal["table", "column", "key", "link", "rule", "unresolved"] = d("Item kind.")
    id: str = d(
        "Item id (slug or rule id).", pattern=r"^([a-z][a-z0-9_]{0,63}|rul_[0-9A-Za-z][0-9A-Za-z_-]{0,63})$"
    )
    table_id: Slug | None = d("Table, for columns and keys.", default=None)
    action: Literal["confirm", "reject", "waive", "edit"] = d("Action.")
    edit: dict[str, Any] | None = d(
        "New field values for edit (validated against the item's shape).", default=None
    )
    note: str | None = d("Note.", default=None)


class ModelReviewRequest(Contract):
    """Review model items; optionally confirm everything above a support threshold."""

    items: list[ModelItemReview] = d("Item reviews.", default_factory=list)
    confirm_all_above: Ratio | None = d(
        "Confirm every inferred rule with support at or above this.", default=None
    )
    accept_model: bool = d(
        "Accept the model version (confirmation or drift) after these reviews.", default=False
    )


class AutonomyChange(Contract):
    """Owner sets an autonomy level (promotion needs the evidence)."""

    task_type: TaskType = d("Task type.")
    level: AutonomyLevel = d("Level.")


class RevertRequest(Contract):
    """Request a revert of an applied change set."""

    reason: str = d("Why.", min_length=1, max_length=4000)


class FindingRulingRequest(Contract):
    """Rule on a finding."""

    verdict: Literal["fix_needed", "not_a_problem", "waive_rule"] = d("Ruling.")
    note: str | None = d("Note.", default=None)


class DependentRegion(Contract):
    """A region that depends on (or is read by) a cell."""

    address: RangeAddress = d("Range (file_id set).")
    formula_r1c1: str | None = d("Region formula.", default=None)
    depth: int = d("Distance in the graph from the cell.", ge=1)


class DependentsResult(Contract):
    """Dependents explorer result."""

    address: CellAddress = d("Cell asked about.")
    precedents: list[DependentRegion] = d("What it reads.", default_factory=list)
    dependents: list[DependentRegion] = d("What depends on it, transitively.", default_factory=list)
    unresolved: list[UnresolvedItem] = d("Unresolved items that may depend on it.", default_factory=list)


# ---------------------------------------------------------------------------
# Sign-in, people and groups (contract 1.1.0; ID1, A1a, FW0, FW5)
#
# Passwords travel only in request bodies (writeOnly) and never in a response, log, event or export. The
# session secret travels only in the __Host-office_session cookie; responses carry the public SessionId.
# ---------------------------------------------------------------------------

_NO_CONTROL = r"^[^\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]{1,300}$"


class LoginRequest(Contract):
    """Sign in (POST /auth/login). On success the server sets the session cookie __Host-office_session
    (HttpOnly, Secure, SameSite=Strict, Path=/); the session secret never appears in a response body. Ten wrong
    attempts from one address within 15 minutes make that address wait (429, reason rate_limited). An unknown
    user, a wrong password and a disabled account give the same answer (401, reason authentication_failed)."""

    username: Username = d("Sign-in name.")
    password: Password = d("Password as typed.", repr=False)


class AuthSession(Contract):
    """A sign-in session as its owner sees it. Carries the public handle only, never the session secret."""

    id: SessionId = d("Public session handle (for DELETE /auth/sessions/{session_id}).")
    created_at: AwareDatetime = d("Signed in.")
    last_seen_at: AwareDatetime = d("Last request.")
    idle_expires_at: AwareDatetime = d("Ends at this time unless used (12 hours after the last request).")
    expires_at: AwareDatetime = d("Ends at this time at the latest (7 days after sign-in).")
    current: bool = d("The session making this request.", default=False)
    client: str | None = d(
        "Short label of the browser and system, derived from the User-Agent.",
        default=None,
        pattern=_NO_CONTROL,
        max_length=200,
    )
    address: str | None = d(
        "Network address the session signed in from.", default=None, pattern=r"^[0-9A-Fa-f:.]{2,45}$"
    )


class LoginResult(Contract):
    """Answer to a successful sign-in (the cookie is in the Set-Cookie header, not here)."""

    me: Me = d("The signed-in user, their desks and groups.")
    session: AuthSession = d("The new session.")


class PasswordChange(Contract):
    """Change one's own password (POST /auth/password). Every other session of the user ends."""

    current_password: Password = d("The current password.", repr=False)
    new_password: NewPassword = d("The new password, at least 12 characters.", repr=False)


class ExternalIdentity(Contract):
    """An external identity linked to an internal subject id (identity_links). Linking never changes the
    internal id, so approvals and the audit chain keep naming the same person."""

    provider: str = d(
        "Identity provider, e.g. keycloak or active_directory.", pattern=r"^[a-z][a-z0-9_-]{0,31}$"
    )
    subject: PrincipalRef = d("The provider's subject id or account name.")
    linked_at: AwareDatetime = d("When linked.")


class User(Contract):
    """A person's account as an instance admin sees it. Never carries a password or a password hash."""

    id: UserId = d("Internal subject id; never changes.")
    username: Username = d("Sign-in name.")
    display_name: str = d("Name to show, any script.", min_length=1, max_length=200)
    email: Email | None = d("E-mail address.", default=None)
    locale: Lang = d("Preferred language.", default=Lang.en)
    is_admin: bool = d("Instance admin.", default=False)
    disabled: bool = d(
        "Disabled: cannot sign in, and every session ended when it was disabled.", default=False
    )
    password_change_required: bool = d("Must choose a new password at the next sign-in.", default=False)
    groups: list[GroupId] = d("Groups the user belongs to.", default_factory=list)
    external_identities: list[ExternalIdentity] = d("Linked external identities.", default_factory=list)
    created_at: AwareDatetime = d("Created.")
    last_sign_in_at: AwareDatetime | None = d("Last successful sign-in.", default=None)


class UserCreate(Contract):
    """Create an account (POST /admin/users, instance admin). The internal subject id is assigned by the server."""

    username: Username = d("Sign-in name; unique (name_conflict otherwise).")
    display_name: str = d("Name to show, any script.", min_length=1, max_length=200)
    email: Email | None = d("E-mail address.", default=None)
    locale: Lang = d("Preferred language.", default=Lang.en)
    is_admin: bool = d("Instance admin.", default=False)
    initial_password: NewPassword = d("First password, at least 12 characters.", repr=False)
    password_change_required: bool = d("Must choose a new password at the first sign-in.", default=True)
    groups: list[GroupId] = d("Groups to add the user to.", default_factory=list)


class UserUpdate(Contract):
    """Change an account (PATCH /admin/users/{sub}, instance admin). Absent fields are unchanged. Disabling ends
    every session of the user at once; a password reset ends every session too."""

    display_name: str | None = d("Name to show.", default=None, min_length=1, max_length=200)
    email: Email | None = d("E-mail address.", default=None)
    locale: Lang | None = d("Preferred language.", default=None)
    is_admin: bool | None = d("Instance admin.", default=None)
    disabled: bool | None = d("Disable or enable the account.", default=None)
    new_password: NewPassword | None = d("Reset the password.", default=None, repr=False)
    password_change_required: bool | None = d("Require a new password at the next sign-in.", default=None)


class Group(Contract):
    """A local group of people (the one-package edition's stand-in for a directory group). Desk roles may be
    given to a group."""

    id: GroupId = d("Group id; never changes.")
    name: GroupName = d("Name; unique.")
    description: str | None = d("Description.", default=None, max_length=2000)
    members: list[UserId] = d("Members.", default_factory=list)
    external_group: PrincipalRef | None = d(
        "Directory group this group maps to after the enterprise migration.", default=None
    )
    created_at: AwareDatetime = d("Created.")


class GroupCreate(Contract):
    """Create a group (POST /admin/groups, instance admin)."""

    name: GroupName = d("Name; unique (name_conflict otherwise).")
    description: str | None = d("Description.", default=None, max_length=2000)
    members: list[UserId] = d("First members.", default_factory=list, max_length=10000)


class GroupMembersUpdate(Contract):
    """Replace a group's members (PUT /admin/groups/{group_id}/members, instance admin)."""

    members: list[UserId] = d("All members.", max_length=10000)


# ---------------------------------------------------------------------------
# Feedback, client errors, usage and health (contract 1.1.0; FB1, FW5, U2)
# ---------------------------------------------------------------------------

FeedbackKind = TypeAliasType("FeedbackKind", Literal["bug", "idea", "question"])
FeedbackStatus = TypeAliasType("FeedbackStatus", Literal["new", "planned", "fixed", "declined"])
_TYPE_ALIAS_DOCS["FeedbackKind"] = "Kind of feedback: a bug, an idea or a question."
_TYPE_ALIAS_DOCS["FeedbackStatus"] = (
    "Owner's status of a feedback item: new, planned, fixed (in a named version) or declined."
)


class ScreenshotUpload(Contract):
    """A pasted or attached screenshot, base64 in the request (at most about 5 MB of image). The server stores
    the bytes by hash in the evidence store and keeps only the hash on the feedback item."""

    media_type: Literal["image/png", "image/jpeg", "image/webp"] = d(
        "Image type (the server sniffs it again)."
    )
    data_base64: str = d(
        "Image bytes, standard base64.", pattern=r"^[A-Za-z0-9+/]+={0,2}$", max_length=7_000_000
    )


class FeedbackContext(Contract):
    """What the user was looking at, filled automatically by the app. The server keeps only ids the user may
    see (ids of desks the user is not a member of are dropped)."""

    screen: ScreenId = d("Screen in view.")
    desk_id: DeskId | None = d("Desk in view.", default=None)
    change_set_id: ChangeSetId | None = d("Change set in view.", default=None)
    decision_id: DecisionId | None = d("Decision in view.", default=None)
    file_id: FileId | None = d("File in view.", default=None)
    finding_id: FindingId | None = d("Finding in view.", default=None)
    work_item_id: WorkItemId | None = d("Work item in view.", default=None)
    app_version: AppVersion = d("App version.")
    language: Lang = d("Interface language.")
    browser: str | None = d("Browser and system label.", default=None, pattern=_NO_CONTROL)


class FeedbackCreate(Contract):
    """Send feedback (POST /feedback): any signed-in user, from any Office screen."""

    kind: FeedbackKind = d("Bug, idea or question.")
    text: str = d("What happened or what is wanted, in any language.", min_length=1, max_length=8000)
    screenshot: ScreenshotUpload | None = d("Optional screenshot.", default=None)
    context: FeedbackContext = d("Screen and objects in view.")


def _fixed_needs_version(status: str | None, version: str | None) -> None:
    if (status == "fixed") != (version is not None):
        raise ValueError("fixed_in_version is given exactly when status is fixed")


class Feedback(Contract):
    """A feedback item in the owner's list (FB1)."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    id: FeedbackId = d("Feedback id.")
    kind: FeedbackKind = d("Bug, idea or question.")
    text: str = d("The user's text, as written.", min_length=1, max_length=8000)
    status: FeedbackStatus = d("Owner's status.")
    fixed_in_version: AppVersion | None = d("Version that fixed it (status fixed only).", default=None)
    owner_note: str | None = d("Owner's note.", default=None, max_length=4000)
    screenshot_sha256: Sha256 | None = d("Screenshot in the evidence store.", default=None)
    context: FeedbackContext = d("Screen and objects in view when sent.")
    by: Actor = d("Who sent it, filled by the server from the session.")
    created_at: AwareDatetime = d("Sent.")
    updated_at: AwareDatetime = d("Last status change.")

    @model_validator(mode="after")
    def _fixed(self) -> Feedback:
        _fixed_needs_version(self.status, self.fixed_in_version)
        return self


class FeedbackUpdate(Contract):
    """Set a feedback item's status (PATCH /admin/feedback/{feedback_id}, instance admin)."""

    status: FeedbackStatus = d("New status.")
    fixed_in_version: AppVersion | None = d("Version that fixed it (status fixed only).", default=None)
    owner_note: str | None = d("Owner's note.", default=None, max_length=4000)

    @model_validator(mode="after")
    def _fixed(self) -> FeedbackUpdate:
        _fixed_needs_version(self.status, self.fixed_in_version)
        return self


class ClientErrorReport(Contract):
    """An error seen by the web app (POST /client-errors): an error boundary, an unhandled rejection or a 5xx
    answer. The app sends no workbook value, request or response body, password or cookie in it."""

    kind: Literal["render_error", "unhandled_rejection", "http_error"] = d("Kind of error.")
    message: str = d("Error message.", min_length=1, max_length=2000)
    stack: str | None = d("Stack trace.", default=None, max_length=16000)
    screen: ScreenId = d("Screen where it happened.")
    http_status: int | None = d("HTTP status, for http_error.", default=None, ge=400, le=599)
    operation_id: str | None = d(
        "API operation, for http_error.", default=None, pattern=r"^[A-Za-z][A-Za-z0-9]{0,63}$"
    )
    app_version: AppVersion = d("App version.")
    language: Lang = d("Interface language.")
    browser: str | None = d("Browser and system label.", default=None, pattern=_NO_CONTROL)
    occurred_at: AwareDatetime = d("When it happened (client clock).")


class ClientErrorRecord(Contract):
    """A distinct client error in the owner's list; repeats are counted, not stored again."""

    fingerprint: Sha256 = d("Hash of kind, message, screen and the first stack frame.")
    report: ClientErrorReport = d("The latest report.")
    count: int = d("Reports received.", ge=1)
    first_seen_at: AwareDatetime = d("First received.")
    last_seen_at: AwareDatetime = d("Last received.")
    user_id: UserId | None = d("Who reported it last; None when signed out.", default=None)


class UsageRecord(Contract):
    """One API request in the usage table: route, person, desk, duration, status. Never a payload."""

    at: AwareDatetime = d("When.")
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = d("HTTP method.")
    route: RouteTemplate = d("Route template (no ids, no query).")
    operation_id: str | None = d("API operation.", default=None, pattern=r"^[A-Za-z][A-Za-z0-9]{0,63}$")
    status: int = d("HTTP status.", ge=100, le=599)
    duration_ms: int = d("Duration in milliseconds.", ge=0)
    user_id: UserId | None = d("Signed-in person, if any.", default=None)
    desk_id: DeskId | None = d("Desk of the route, if any.", default=None)


class AuditVerification(Contract):
    """Result of verifying the audit chain (S3): every entry's hash recomputed over a stretch of the chain and
    the last signed checkpoint checked. GET /desks/{desk_id}/audit/verify covers the stretch holding that
    desk's entries; the health screen shows the latest stretch."""

    desk_id: DeskId | None = d("Desk asked about; None for the whole chain.", default=None)
    ok: bool = d("Every entry and the checkpoint verified.")
    from_seq: int = d("First chain sequence checked.", ge=1)
    to_seq: int = d("Last chain sequence checked.", ge=0)
    entries_checked: int = d("Entries recomputed.", ge=0)
    head_hash: Sha256 | None = d("Hash of the entry at to_seq.", default=None)
    checkpoint: Checkpoint | None = d("Latest checkpoint at or before to_seq.", default=None)
    checkpoint_ok: bool | None = d("The checkpoint's signature and hash verified.", default=None)
    first_bad_seq: int | None = d("First entry that failed, if any.", default=None, ge=1)
    reason: Reason | None = d("Why it failed (audit_chain_broken).", default=None)
    verified_at: AwareDatetime = d("When verified.")

    @model_validator(mode="after")
    def _reason_when_failed(self) -> AuditVerification:
        if not self.ok and self.reason is None:
            raise ValueError("a failed verification carries a reason")
        return self


class DeadJob(Contract):
    """A queue job that failed for good."""

    id: int = d("Job id.", ge=1)
    kind: JobKind = d("Job kind.")
    desk_id: DeskId | None = d("Desk.", default=None)
    attempts: int = d("Attempts made.", ge=0)
    error: str = d("Last error (no document content).", max_length=2000)
    failed_at: AwareDatetime = d("When it failed for good.")


class DiskUsage(Contract):
    """Space on one of the package's volumes."""

    volume: Literal["library", "evidence", "backups", "logs", "database"] = d("Volume.")
    total_bytes: int = d("Size.", ge=0)
    free_bytes: int = d("Free.", ge=0)


class AdminHealth(Contract):
    """The owner's health screen (GET /admin/health, instance admin)."""

    status: Literal["ok", "degraded", "down"] = d("Overall status.")
    version: AppVersion = d("Installed version of the package.")
    contract_version: str = d("Contract version (CONTRACT_VERSION).", pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    edition: Literal["one_package", "enterprise"] = d("Edition.")
    maintenance: bool = d("Maintenance flag set: no job is claimed.")
    queue_depth: int = d("Jobs waiting.", ge=0)
    running_jobs: int = d("Jobs running.", ge=0)
    dead_jobs_total: int = d("Jobs failed for good.", ge=0)
    dead_jobs: list[DeadJob] = d("The latest dead jobs, newest first.", default_factory=list, max_length=50)
    last_backup_at: AwareDatetime | None = d("Last backup.", default=None)
    last_backup_ok: bool | None = d("Last backup passed its checks.", default=None)
    audit: AuditVerification | None = d("Latest audit-chain verification.", default=None)
    disk: list[DiskUsage] = d("Space per volume.", default_factory=list)
    model_gateway: Literal["ok", "unreachable", "not_configured"] = d(
        "The owner's model gateway (unreachable is a warning, not a failure of the package)."
    )
    checked_at: AwareDatetime = d("When checked.")


class BusyStatus(Contract):
    """Whether the Desk service is busy (GET /admin/busy): the updater waits until busy is false."""

    busy: bool = d("A job is running or a change set is applying.")
    running_jobs: int = d("Jobs running.", ge=0)
    applying_change_sets: int = d("Change sets in state applying.", ge=0)
    maintenance: bool = d("Maintenance flag set.")
    maintenance_reason: str | None = d("Why, as set.", default=None, max_length=500)


class MaintenanceRequest(Contract):
    """Set or clear the maintenance flag (POST /admin/maintenance). While set, no job is claimed and writes
    answer 503 with reason maintenance_mode; reads keep working."""

    enabled: bool = d("Set (true) or clear (false).")
    reason: str | None = d("Why (shown to users).", default=None, max_length=500)


class FeedbackExport(Contract):
    """The owner's export (GET /admin/feedback/export): feedback and client errors, to carry off an air-gapped
    server. Screenshots are referenced by hash only. No password, cookie or workbook value."""

    schema_version: Literal[1] = d("Contract schema version of this document.", default=1)
    generated_at: AwareDatetime = d("When exported.")
    version: AppVersion = d("Installed version of the package.")
    contract_version: str = d("Contract version.", pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    feedback: list[Feedback] = d("Feedback items.", default_factory=list)
    client_errors: list[ClientErrorRecord] = d("Distinct client errors.", default_factory=list)


# ---------------------------------------------------------------------------
# Library upload and the workbook viewer (contract 1.1.0; LB1, A1b, FW1, FW2)
# ---------------------------------------------------------------------------


class LibraryUploadResult(Contract):
    """Result of a person's upload (POST /desks/{desk_id}/library/upload): a new file or a new version."""

    entry: LibraryEntry = d("The file after the upload.")
    version: FileVersion = d("The version the upload created.")
    created: bool = d("True for a new file; false for a new version of an existing file.")


class FolderCreateRequest(Contract):
    """Create a folder in an attached folder (POST /desks/{desk_id}/library/folders)."""

    folder_id: FolderId = d("Attached folder.")
    path: LibraryPath = d("Path of the new folder inside the attached folder, ending in its name.")


class CellStyle(Contract):
    """What the viewer draws of a cell's style."""

    bold: bool = d("Bold.", default=False)
    italic: bool = d("Italic.", default=False)
    underline: bool = d("Underlined.", default=False)
    strike: bool = d("Struck through.", default=False)
    font_color: str | None = d("Font colour, RGB hex.", default=None, pattern=r"^[0-9A-F]{6}$")
    fill_color: str | None = d("Fill colour, RGB hex.", default=None, pattern=r"^[0-9A-F]{6}$")
    h_align: Literal["general", "left", "center", "right", "justify", "fill", "distributed"] | None = d(
        "Horizontal alignment.", default=None
    )
    v_align: Literal["top", "center", "bottom"] | None = d("Vertical alignment.", default=None)
    wrap: bool = d("Wrap text.", default=False)
    indent: int | None = d("Indent level.", default=None, ge=0, le=250)


class ViewerSheet(Contract):
    """One sheet of a workbook as the viewer lists it."""

    index: int = d("0-based position in the workbook; the viewer addresses sheets by index.", ge=0)
    name: SheetName = d("Sheet name as in the workbook.")
    kind: Literal["worksheet", "chartsheet", "dialogsheet", "macrosheet"] = d(
        "Sheet kind.", default="worksheet"
    )
    visibility: Literal["visible", "hidden", "very_hidden"] = d("Visibility.", default="visible")
    rtl: bool = d("Right-to-left sheet.", default=False)
    used_range: RangeRef | None = d("Range holding content; None for an empty sheet.", default=None)
    max_row: int = d("Last used row (0 when empty).", ge=0)
    max_column: int = d("Last used column number (0 when empty).", ge=0)
    frozen_rows: int = d("Frozen rows.", default=0, ge=0)
    frozen_columns: int = d("Frozen columns.", default=0, ge=0)
    not_shown: list[
        Literal[
            "chart",
            "pivot_table",
            "image",
            "shape",
            "comment",
            "sparkline",
            "form_control",
            "conditional_format",
        ]
    ] = d(
        "Content on this sheet the viewer does not draw; the app says so and offers Download.",
        default_factory=list,
    )


class SheetList(Contract):
    """Sheets of a workbook version (GET /desks/{desk_id}/files/{file_id}/sheets)."""

    file: FileVersionRef = d("Version listed (the base version when change_set_id is given).")
    change_set_id: ChangeSetId | None = d(
        "Change set whose proposed file is listed, if asked for.", default=None
    )
    sheets: list[ViewerSheet] = d("Sheets in workbook order.")


class ViewerCell(Contract):
    """One cell of a viewer window."""

    cell: CellRef = d("Cell.")
    value: CellValue = d("Value (the proposed value when a change set is shown).")
    text: str | None = d(
        "The value formatted with its number format, as the server renders it.", default=None, max_length=1024
    )
    formula: str | None = d("Formula (A1, leading '='), if any.", default=None, max_length=8192)
    number_format: str | None = d("Number format code.", default=None, max_length=255)
    style: CellStyle | None = d("Style, when not default.", default=None)
    merge: RangeRef | None = d("Merged range anchored at this cell (on the anchor only).", default=None)
    change: Literal["direct", "added", "dependent"] | None = d(
        "With a change set: written by it, in an appended row, or a formula whose value moved.", default=None
    )
    before: CellValue | None = d("With a change set: the value in the base version.", default=None)


class CellOverlay(Contract):
    """The change set drawn over a viewer window."""

    change_set_id: ChangeSetId = d("Change set.")
    state: ChangeSetState = d("Its state.")
    proposed_sha256: Sha256 = d("Proposed file the values come from (evidence store).")
    direct_cells: int = d("Cells in this window written by the change set.", ge=0)
    moved_cells: int = d("Formula cells in this window whose value moved.", ge=0)


class CellWindow(Contract):
    """A window of cells for the viewer (GET /desks/{desk_id}/files/{file_id}/sheets/{index}/cells). At most
    5,000 cells: a larger range is refused (422, range_too_large)."""

    file: FileVersionRef = d("Version read (the base version when a change set is shown).")
    sheet_index: int = d("Sheet index.", ge=0)
    sheet: SheetName = d("Sheet name.")
    range: RangeRef = d("Range of the window.")
    rtl: bool = d("Right-to-left sheet.")
    cells: list[ViewerCell] = d("Non-empty and changed cells, row by row.", max_length=5000)
    merged: list[RangeRef] = d("Merged ranges intersecting the window.", default_factory=list)
    overlay: CellOverlay | None = d("The change set shown, if asked for.", default=None)


# ---------------------------------------------------------------------------
# AI team and people's requests (contract 1.1.0; BR1, FW5)
# ---------------------------------------------------------------------------


class TeamProvisionRequest(Contract):
    """Add the desk's AI team (POST /desks/{desk_id}/team, owner). Idempotent: a rerun changes nothing."""

    roles: list[AiRole] = d(
        "Roles to create, at most one employee each.",
        default_factory=lambda: list(AiRole),
        min_length=1,
        max_length=5,
    )

    @model_validator(mode="after")
    def _unique(self) -> TeamProvisionRequest:
        if len(set(self.roles)) != len(self.roles):
            raise ValueError("each role at most once")
        return self


class TeamStatus(Contract):
    """Provisioning state of the desk's AI team."""

    desk_id: DeskId = d("Desk.")
    state: Literal["queued", "provisioning", "ready", "failed"] = d("State.")
    team: AiTeam | None = d("The team, once ready.", default=None)
    reason: Reason | None = d("Why it failed.", default=None)
    updated_at: AwareDatetime = d("Last change.")


class DeskRequest(Contract):
    """'Ask the desk' (POST /desks/{desk_id}/requests): a person's request becomes a work item of kind
    person_request; the server records who asked from the session."""

    text: str = d("The request, in any language.", min_length=1, max_length=8000)
    refs: WorkRefs = d("Objects it is about.", default_factory=WorkRefs)
    priority: int = d("0 (highest) to 9.", default=5, ge=0, le=9)
    role: AiRole | None = d("Role that should handle it; None lets the desk manager decide.", default=None)


def _page(name: str, item: Any, doc: str) -> type[Contract]:
    return type(
        name,
        (Contract,),
        {
            "__doc__": doc,
            "__module__": __name__,
            "__annotations__": {"items": list[item], "next_cursor": Cursor | None},
            "items": d("Items."),
            "next_cursor": d("Cursor for the next page; None at the end.", default=None),
        },
    )


DeskPage = _page("DeskPage", Desk, "A page of desks.")
ChangeSetPage = _page("ChangeSetPage", ChangeSet, "A page of change sets.")
DecisionPage = _page("DecisionPage", Decision, "A page of decisions.")
FindingPage = _page("FindingPage", Finding, "A page of findings.")
EventPage = _page("EventPage", Event, "A page of events, in sequence order.")
WorkbookStatusPage = _page("WorkbookStatusPage", WorkbookStatus, "A page of workbooks.")
TimelinePage = _page("TimelinePage", TimelineEntry, "A page of timeline entries, newest first.")
ShadowComparisonPage = _page("ShadowComparisonPage", ShadowComparison, "A page of shadow comparisons.")
CheckResultPage = _page("CheckResultPage", CheckResult, "Check results of a change set.")
AiEmployeePage = _page("AiEmployeePage", AiEmployee, "AI employees of a desk.")
UserPage = _page("UserPage", User, "A page of accounts.")
GroupPage = _page("GroupPage", Group, "A page of groups.")
DirectoryPage = _page("DirectoryPage", Principal, "People and groups matching a directory search.")
AuthSessionPage = _page("AuthSessionPage", AuthSession, "The caller's sign-in sessions.")
FeedbackPage = _page("FeedbackPage", Feedback, "A page of feedback items, newest first.")
ClientErrorPage = _page(
    "ClientErrorPage", ClientErrorRecord, "A page of distinct client errors, latest first."
)
UsagePage = _page("UsagePage", UsageRecord, "A page of usage records, newest first.")
FileVersionPage = _page("FileVersionPage", FileVersion, "A page of a file's versions, newest first.")
WorkItemPage = _page("WorkItemPage", WorkItem, "A page of work items.")

OpIssue = Reason
"""PLAN name for an operation issue; the wire shape is Reason."""

# Resolve forward references.
for _m in list(globals().values()):
    if isinstance(_m, type) and issubclass(_m, BaseModel) and _m is not BaseModel:
        _m.model_rebuild()

TYPE_ALIAS_DOCS = _TYPE_ALIAS_DOCS

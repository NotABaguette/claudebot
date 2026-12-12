/* eslint-disable */
// GENERATED from office/contracts/*.schema.json and openapi.yaml by web/scripts/gen-types.mjs. Do not edit.
// Change the contract in office/desk/desk/types.py (see office/contracts/CHANGES.md), run
// `uv run python -m desk.contractgen` in office/desk, then `node web/scripts/gen-types.mjs` in server/.

export const CONTRACT_VERSION = "1.1.0";

/** Who performed an action. */
export type Actor = {
    /** Person, AI employee or the service. */
    kind: ActorKind;
    /** Internal subject id usr_... (person), employee id emp_... (AI employee) or component name (service). Always filled by the server from the authenticated caller or the stored record, never from bot input. */
    id: PrincipalRef;
    /** Name to show, in any script. */
    display_name?: string | null;
};

/** Who did something: a person, an AI employee, or the Desk service itself. */
export type ActorKind = "person" | "ai_employee" | "service";

/** Add a new file (reports are new files; existing files are never overwritten by this op). */
export type AddFileOp = {
    /** Operation kind. */
    op: "add_file";
    /** Destination folder. */
    folder: FolderPath;
    /** File name. */
    name: FileName;
    /** Content. */
    content: FileContent;
    /** Why, in a sentence. */
    note?: string | null;
};

/** The owner's health screen (GET /admin/health, instance admin). */
export type AdminHealth = {
    /** Overall status. */
    status: "ok" | "degraded" | "down";
    /** Installed version of the package. */
    version: AppVersion;
    /** Contract version (CONTRACT_VERSION). */
    contract_version: string;
    /** Edition. */
    edition: "one_package" | "enterprise";
    /** Maintenance flag set: no job is claimed. */
    maintenance: boolean;
    /** Jobs waiting. */
    queue_depth: number;
    /** Jobs running. */
    running_jobs: number;
    /** Jobs failed for good. */
    dead_jobs_total: number;
    /** The latest dead jobs, newest first. */
    dead_jobs?: DeadJob[];
    /** Last backup. */
    last_backup_at?: string | null;
    /** Last backup passed its checks. */
    last_backup_ok?: boolean | null;
    /** Latest audit-chain verification. */
    audit?: AuditVerification | null;
    /** Space per volume. */
    disk?: DiskUsage[];
    /** The owner's model gateway (unreachable is a warning, not a failure of the package). */
    model_gateway: "ok" | "unreachable" | "not_configured";
    /** When checked. */
    checked_at: string;
};

/** An aggregate of a column, optionally grouped by a column. */
export type AggregateQuantity = {
    /** Quantity kind. */
    kind: "aggregate";
    /** Workbook. */
    file_id: FileId;
    /** Table. */
    table_id: Slug;
    /** Aggregated column. */
    column_id: Slug;
    /** Aggregation. */
    function: "sum" | "count" | "min" | "max";
    /** Grouping column; groups are matched to the other side's key. */
    group_by?: Slug | null;
    /** Row filter. */
    where?: Condition | null;
};

/** Whether AI employees may propose writes to this workbook. */
export type AiAccess = {
    /** read_only blocks every change set on the workbook. */
    level: "read_write" | "read_only";
    /** Why read-only. */
    reasons?: Reason[];
};

/** An AI employee of a desk (a Forge bot). */
export type AiEmployee = {
    /** Employee id. */
    id: EmployeeId;
    /** Role. */
    role: AiRole;
    /** Name shown to people. */
    display_name: string;
    /** Bot id in Forge. */
    forge_bot_id?: string | null;
    /** Default model tier. */
    model_alias: ModelAlias;
    /** Per-employee stop flag; blocks proposals. */
    stopped?: boolean;
    /** Why stopped. */
    stopped_reason?: string | null;
};

/** Role of an AI employee in a desk team. */
export type AiRole = "desk_manager" | "intake_clerk" | "bookkeeper" | "reconciler" | "archivist";

/** The desk's AI team in Forge. */
export type AiTeam = {
    /** Forge instance hosting it. */
    forge_instance_id: ForgeInstanceId;
    /** Team id in Forge. */
    forge_team_id: string;
    /** Forge trigger receiving batched events. */
    trigger_id?: string | null;
    /** Employees (at most five). */
    employees: AiEmployee[];
};

/** A parsed amount (N1 parse_amount). raw is always kept; value is None when parsing failed. */
export type Amount = {
    /** The text exactly as written, any script. */
    raw: string;
    /** Parsed value in the currency's base unit after unit and multiplier were applied (Toman amounts become Rial x10). None when it could not be parsed; flags say why. */
    value?: DecimalStr | null;
    /** Currency, if known. */
    currency?: Currency | null;
    /** Unit as written or detected, e.g. toman, rial, ریال, درهم. */
    unit?: string | null;
    /** Header multiplier applied (e.g. 1000 for 'in thousands'). */
    multiplier?: DecimalStr;
    /** Normalisation flags raised while parsing. */
    flags?: Flag[];
};

/** An amount field value. */
export type AmountFieldValue = {
    /** Field value kind. */
    kind: "amount";
    /** Parsed amount. */
    amount: Amount;
};

/** Version label of the app or service, e.g. 1.1.0 or 2026.12.12-3. */
export type AppVersion = string;

/** Patcher input: append one row at a sheet row index, copying styles and filling formulas down. */
export type AppendRowOp = {
    /** Resolved op kind. */
    kind: "append_row";
    /** Workbook. */
    file_id: FileId;
    /** Sheet. */
    sheet: SheetName;
    /** Table. */
    table_id: Slug;
    /** Excel table object to extend, if any. */
    table_object?: string | null;
    /** Sheet row number of the new row. */
    row: number;
    /** Row whose styles the new row copies. */
    style_from_row: number;
    /** Input cells of the row. */
    cells: ResolvedCell[];
    /** Cells of calculated columns to fill down in relative form. */
    formula_cells?: CellRef[];
    /** Source operation index. */
    op_index: number;
    /** Index of the row within the append_rows operation. */
    row_offset: number;
};

/** Append rows to a table; the engine extends it and fills calculated columns down. */
export type AppendRowsOp = {
    /** Operation kind. */
    op: "append_rows";
    /** Workbook. */
    file_id: FileId;
    /** Table id from the workbook model. */
    table: Slug;
    /** Rows, each by input column id. */
    rows: { [key: string]: ProposedValue }[];
    /** Why, in a sentence. */
    note?: string | null;
};

/** Result of applying to one file. */
export type AppliedFile = {
    /** File. */
    file_id: FileId;
    /** Version written. */
    new_version: FileVersionRef;
    /** Evidence-store hash of the bytes before. */
    pre_image_sha256: Sha256;
    /** Post-apply proof passed. */
    proof_ok: boolean;
};

/** One person's action on an approval decision. */
export type Approval = {
    /** Approver (a user). */
    by: Principal;
    /** When. */
    at: string;
    /** partial: some cells rejected; the set narrows and re-validates. */
    verdict: "approve" | "reject" | "partial";
    /** Typed figure matched (T3). */
    typed_figure_ok?: boolean | null;
    /** Per-cell verdicts. */
    cell_verdicts?: CellVerdict[];
    /** Comment. */
    comment?: string | null;
    /** Approver who delegated to this one. */
    delegated_from?: Principal | null;
    /** Recorded under single-approver mode. */
    single_approver_mode?: boolean;
};

/** Who must approve (DK1 approval_policy). */
export type ApprovalPolicy = {
    /** Distinct approvals needed (2 for T3, 1 in single-approver mode). */
    approvals_required: number;
    /** One approval must come from a second approver. */
    second_approver_required?: boolean;
    /** Approver must type the key figure. */
    requires_typed_figure?: boolean;
    /** Key figure spec. */
    key_figure?: KeyFigure | null;
    /** Who may approve. */
    eligible?: Principal[];
    /** Never eligible: maker's principal and on-behalf-of user. */
    excluded_user_ids?: string[];
    /** Desk runs in single-approver mode. */
    single_approver_mode?: boolean;
};

/** ask_human tool input: raises a question decision. */
export type AskHumanRequest = {
    /** The question, in the desk's language if known. */
    question: string;
    /** Up to six suggested answers. */
    options?: string[];
    /** Context. */
    refs?: WorkRefs;
    /** Item being worked on. */
    work_item_id?: WorkItemId | null;
    /** Urgency. */
    urgency?: "normal" | "high";
};

/** ask_human tool output. */
export type AskHumanResult = {
    /** The question decision; the answer comes back as a work item. */
    decision_id: DecisionId;
};

/** Attach a folder to the desk. */
export type AttachFolderRequest = {
    /** Folder to attach, relative to the calling user's Nextcloud root. The server checks the caller can read it, as that user (never as a service account), before attaching; otherwise folder_access_denied. */
    path: LibraryPath;
    /** Create the standard layout in it. */
    create_layout?: boolean;
};

/** One row of the hash-linked audit chain (S3). */
export type AuditEntry = {
    /** Chain sequence, from 1. */
    seq: number;
    /** Hash of the previous entry (64 zeros for the first). */
    prev_hash: Sha256;
    /** sha256(prev_hash || canonical JSON of event). */
    hash: Sha256;
    /** The event. */
    event: Event;
};

/** Result of verifying the audit chain (S3): every entry's hash recomputed over a stretch of the chain and */
export type AuditVerification = {
    /** Desk asked about; None for the whole chain. */
    desk_id?: DeskId | null;
    /** Every entry and the checkpoint verified. */
    ok: boolean;
    /** First chain sequence checked. */
    from_seq: number;
    /** Last chain sequence checked. */
    to_seq: number;
    /** Entries recomputed. */
    entries_checked: number;
    /** Hash of the entry at to_seq. */
    head_hash?: Sha256 | null;
    /** Latest checkpoint at or before to_seq. */
    checkpoint?: Checkpoint | null;
    /** The checkpoint's signature and hash verified. */
    checkpoint_ok?: boolean | null;
    /** First entry that failed, if any. */
    first_bad_seq?: number | null;
    /** Why it failed (audit_chain_broken). */
    reason?: Reason | null;
    /** When verified. */
    verified_at: string;
};

/** A sign-in session as its owner sees it. Carries the public handle only, never the session secret. */
export type AuthSession = {
    /** Public session handle (for DELETE /auth/sessions/{session_id}). */
    id: SessionId;
    /** Signed in. */
    created_at: string;
    /** Last request. */
    last_seen_at: string;
    /** Ends at this time unless used (12 hours after the last request). */
    idle_expires_at: string;
    /** Ends at this time at the latest (7 days after sign-in). */
    expires_at: string;
    /** The session making this request. */
    current?: boolean;
    /** Short label of the browser and system, derived from the User-Agent. */
    client?: string | null;
    /** Network address the session signed in from. */
    address?: string | null;
};

/** Autonomy level of one workbook and task type. */
export type AutonomyEntry = {
    /** Workbook. */
    file_id: FileId;
    /** Task type. */
    task_type: TaskType;
    /** Level. */
    level: AutonomyLevel;
    /** Since when. */
    since: string;
    /** Owner (promotion) or service (default, demotion). */
    set_by: Actor;
    /** Evidence at the last change. */
    evidence?: AutonomyEvidence | null;
    /** Reason for a demotion. */
    reason?: Reason | null;
};

/** Measured evidence for an autonomy level (production data only). */
export type AutonomyEvidence = {
    /** Shadow items compared. */
    shadow_items: number;
    /** Share of values equal to what people entered. */
    shadow_agreement?: Ratio | null;
    /** Approved values observed. */
    approved_values: number;
    /** Share of approved values never corrected. */
    unchanged_ratio?: Ratio | null;
    /** Weeks without an after-the-fact error above materiality. */
    weeks_without_error: number;
    /** Desk canary catch rate. */
    canary_catch?: Ratio | null;
    /** Workbook mutation catch rate. */
    mutation_catch?: Ratio | null;
    /** When measured. */
    measured_at: string;
};

/** Autonomy ladder per workbook and task type (DESIGN section 5). */
export type AutonomyLevel = "shadow" | "assisted" | "batch" | "auto";

/** A file and the version a draft is based on. */
export type BaseFile = {
    /** File. */
    file_id: FileId;
    /** Version the bot read (from checkout or file_info). */
    base_version_id: FileVersionId;
};

/** A boolean cell value. */
export type BoolValue = {
    /** Value type. */
    type: "bool";
    /** The boolean. */
    value: boolean;
};

/** A rectangle on a page in normalised coordinates: fractions of page width and height, origin at the */
export type Box = {
    /** Left edge, 0..1. */
    x0: number;
    /** Top edge, 0..1. */
    y0: number;
    /** Right edge, 0..1, greater than x0. */
    x1: number;
    /** Bottom edge, 0..1, greater than y0. */
    y1: number;
};

/** Whether the Desk service is busy (GET /admin/busy): the updater waits until busy is false. */
export type BusyStatus = {
    /** A job is running or a change set is applying. */
    busy: boolean;
    /** Jobs running. */
    running_jobs: number;
    /** Change sets in state applying. */
    applying_change_sets: number;
    /** Maintenance flag set. */
    maintenance: boolean;
    /** Why, as set. */
    maintenance_reason?: string | null;
};

/** Calendar of a date as written. hijri means Umm al-Qura. unknown: could not be decided (never guessed). */
export type Calendar = "gregorian" | "jalali" | "hijri" | "unknown";

/** One cell. file_id is absent when the workbook is clear from context. */
export type CellAddress = {
    /** Workbook, when not clear from context. */
    file_id?: FileId | null;
    /** Worksheet name as in the workbook. */
    sheet: SheetName;
    /** A1 reference of the cell. */
    cell: CellRef;
};

/** One differing cell between two versions (X4). */
export type CellDiff = {
    /** Cell. */
    address: CellAddress;
    /** Kind of difference. */
    kind: "direct" | "ripple" | "format_only" | "added" | "removed";
    /** Before. */
    before?: CellValue | null;
    /** After. */
    after?: CellValue | null;
    /** Table. */
    table_id?: Slug | null;
    /** Column. */
    column_id?: Slug | null;
    /** Row. */
    row_key?: RowKey | null;
    /** Looks identical, different characters. */
    lookalike?: LookalikeNote | null;
    /** AI change set whose value a person overwrote. */
    overwrote_change_set_id?: ChangeSetId | null;
    /** Formula before (A1 text as stored, leading '='). */
    formula_before?: string | null;
    /** Formula after (A1 text as stored, leading '='). */
    formula_after?: string | null;
    /** Where the cell was before its row or column moved; absent for added cells. */
    before_address?: CellAddress | null;
    /** What changed in this cell (empty when unknown). */
    changed?: ("value" | "formula" | "format")[];
};

/** The change set drawn over a viewer window. */
export type CellOverlay = {
    /** Change set. */
    change_set_id: ChangeSetId;
    /** Its state. */
    state: ChangeSetState;
    /** Proposed file the values come from (evidence store). */
    proposed_sha256: Sha256;
    /** Cells in this window written by the change set. */
    direct_cells: number;
    /** Formula cells in this window whose value moved. */
    moved_cells: number;
};

/** A single cell as one side of an equality. */
export type CellQuantity = {
    /** Quantity kind. */
    kind: "cell";
    /** The cell (file_id set when cross-workbook). */
    address: CellAddress;
};

/** A1 cell reference, optionally absolute, e.g. B7 or $B$7. */
export type CellRef = string;

/** Part of a change set: an operation, a row of it, or one column of it. */
export type CellSelection = {
    /** Operation. */
    op_index: number;
    /** Row within append_rows; None for all rows. */
    row_offset?: number | null;
    /** Column; None for all columns. */
    column_id?: Slug | null;
};

/** What the viewer draws of a cell's style. */
export type CellStyle = {
    /** Bold. */
    bold?: boolean;
    /** Italic. */
    italic?: boolean;
    /** Underlined. */
    underline?: boolean;
    /** Struck through. */
    strike?: boolean;
    /** Font colour, RGB hex. */
    font_color?: string | null;
    /** Fill colour, RGB hex. */
    fill_color?: string | null;
    /** Horizontal alignment. */
    h_align?: "general" | "left" | "center" | "right" | "justify" | "fill" | "distributed" | null;
    /** Vertical alignment. */
    v_align?: "top" | "center" | "bottom" | null;
    /** Wrap text. */
    wrap?: boolean;
    /** Indent level. */
    indent?: number | null;
};

/** A typed cell value: empty, number, text, bool, date or error. */
export type CellValue = EmptyValue | NumberValue | TextValue | BoolValue | DateCellValue | ErrorValue;

/** Per-cell accept or reject, optionally with a correction. */
export type CellVerdict = {
    /** Part of the change set. */
    selection: CellSelection;
    /** Verdict. */
    verdict: "accept" | "reject";
    /** Correct value, when the person supplies it (a strong label). */
    corrected_value?: string | null;
};

/** A window of cells for the viewer (GET /desks/{desk_id}/files/{file_id}/sheets/{index}/cells). At most */
export type CellWindow = {
    /** Version read (the base version when a change set is shown). */
    file: FileVersionRef;
    /** Sheet index. */
    sheet_index: number;
    /** Sheet name. */
    sheet: SheetName;
    /** Range of the window. */
    range: RangeRef;
    /** Right-to-left sheet. */
    rtl: boolean;
    /** Non-empty and changed cells, row by row. */
    cells: ViewerCell[];
    /** Merged ranges intersecting the window. */
    merged?: RangeRef[];
    /** The change set shown, if asked for. */
    overlay?: CellOverlay | null;
};

/** Any operation stored in a change set: a bot Op or a service-only restore_file. */
export type ChangeOp = UpdateRowOp | SetCellOp | AppendRowsOp | AddFileOp | MoveOp | RenameOp | TagOp | RestoreFileOp;

/** A proposed bundle of operations with evidence, against specific file versions. Applied only after */
export type ChangeSet = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Change set id. */
    id: ChangeSetId;
    /** Desk. */
    desk_id: DeskId;
    /** Current state. */
    state: ChangeSetState;
    /** normal; revert (restores pre-images); mutation (V3 test mutant, never queued, shown or applied). */
    purpose: "normal" | "revert" | "mutation";
    /** Short title by the maker. */
    title: string;
    /** What and why, by the maker. */
    summary?: string | null;
    /** Task type for autonomy accounting. */
    task_type: TaskType;
    /** AI employee (or service for reverts) that proposed it. */
    maker: Actor;
    /** Model that produced the values. */
    maker_model?: ModelInfo | null;
    /** Person the bot acted for; can never approve it (nor can anyone in instructions[].by). Derived by the server from the work item or decision the change set answers, never taken from bot input. */
    on_behalf_of?: Principal | null;
    /** Server-resolved person instructions cited as evidence by the ops. */
    instructions?: ResolvedInstruction[];
    /** Work item it answers. */
    work_item_id?: WorkItemId | null;
    /** Files touched (all locked together at apply). */
    files: ChangeSetFile[];
    /** Operations in order. */
    ops: ChangeOp[];
    /** Parts rejected per cell by an approver (narrowing). */
    excluded?: CellSelection[];
    /** Cell-level operations after resolution. */
    resolved_ops?: ResolvedOp[];
    /** Workbook is in shadow: the set stops at state shadow. */
    shadow?: boolean;
    /** Risk tier once validated. */
    tier?: Tier | null;
    /** Why this tier. */
    tier_reasons?: Reason[];
    /** Why rejected_by_checks, stale or failed. */
    rejection_reasons?: Reason[];
    /** 1 for a first proposal; resubmissions count up to the desk's limit. */
    attempt?: number;
    /** Previous attempt this resubmits. */
    previous_attempt_id?: ChangeSetId | null;
    /** Change set this was re-based from. */
    rebased_from_id?: ChangeSetId | null;
    /** Change set this reverts. */
    reverts_id?: ChangeSetId | null;
    /** Latest impact report. */
    impact_report_id?: ImpactReportId | null;
    /** Validation step results. */
    check_result_ids?: CheckResultId[];
    /** Decisions raised for it. */
    decision_ids?: DecisionId[];
    /** Apply results per file. */
    applied?: AppliedFile[];
    /** State history, oldest first. */
    history?: StateTransition[];
    /** Created. */
    created_at: string;
    /** Last state change. */
    updated_at: string;
};

/** What a bot sends to preview_change_set and propose_change_set. It carries no identity: the maker is */
export type ChangeSetDraft = {
    /** Every file the ops touch, with base versions. */
    files: BaseFile[];
    /** Operations. */
    ops: Op[];
    /** Short title. */
    title: string;
    /** What and why. */
    summary?: string | null;
    /** Task type. */
    task_type: TaskType;
    /** Work item it answers. */
    work_item_id?: WorkItemId | null;
    /** Rejected change set this resubmits. */
    previous_attempt_id?: ChangeSetId | null;
};

/** A file a change set touches, at its base version. */
export type ChangeSetFile = {
    /** Base version the operations apply to. */
    base: FileVersionRef;
    /** Library ETag recorded at checkout. */
    etag?: string | null;
    /** Model of the base version, for workbooks. */
    model_version_id?: ModelVersionId | null;
    /** Checkout the bot read. */
    checkout_id?: CheckoutId | null;
};

/** Change set identifier (prefix cs_). */
export type ChangeSetId = string;

/** Change set lifecycle. draft -> validating -> (rejected_by_checks | waiting_approval | shadow) -> */
export type ChangeSetState = "draft" | "validating" | "rejected_by_checks" | "waiting_approval" | "approved" | "applying" | "applied" | "stale" | "reverted" | "failed" | "shadow";

/** Short status of a change set for bots. */
export type ChangeSetStatus = {
    /** Change set. */
    id: ChangeSetId;
    /** State. */
    state: ChangeSetState;
    /** Tier. */
    tier?: Tier | null;
    /** Rejection or tier reasons. */
    reasons?: Reason[];
    /** Open or closed decisions. */
    decision_ids?: DecisionId[];
    /** Impact counts. */
    impact_summary?: ImpactSummary | null;
    /** Last change. */
    updated_at: string;
};

/** A check cell must hold its expected value (usually 0 or TRUE). */
export type CheckCellRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "check_cell";
    /** The check cell. */
    cell: CellAddress;
    /** Expected value. */
    expected: CellValue;
    /** Numeric tolerance. */
    tolerance?: Tolerance;
};

/** Result of one validation step of a change set. */
export type CheckResult = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Result id. */
    id: CheckResultId;
    /** Change set. */
    change_set_id: ChangeSetId;
    /** Step. */
    check: "resolve" | "patch" | "proof" | "impact" | "hygiene" | "evidence" | "checker" | "rebase";
    /** failed: blocks; warning: raises the tier; error: the step itself broke (retry or incident). */
    status: "passed" | "failed" | "warning" | "skipped" | "error";
    /** Start. */
    started_at: string;
    /** End. */
    finished_at: string;
    /** Reasons for failure or warning. */
    reasons?: Reason[];
    /** Patch reports (patch step). */
    patch?: PatchReport[];
    /** Proof (proof step). */
    proof?: Proof | null;
    /** Hygiene results (hygiene step). */
    hygiene?: HygieneResult[];
    /** Checker verdict (checker step). */
    checker?: CheckerVerdict | null;
    /** Impact report (impact step). */
    impact_report_id?: ImpactReportId | null;
    /** Evidence-store objects written (pre-images, proposed files). */
    evidence_sha256?: Sha256[];
};

/** Check result identifier (prefix chk_). */
export type CheckResultId = string;

/** Checker step result (C2): a model of another family, given only the source evidence. */
export type CheckerVerdict = {
    /** Checker model. */
    model: ModelInfo;
    /** Maker's model family (must differ). */
    maker_family: string;
    /** Per-value verdicts. */
    verdicts: ValueVerdict[];
};

/** A read-only copy prepared for a bot; the download id works once. */
export type Checkout = {
    /** One-time download id. */
    id: CheckoutId;
    /** Version checked out. */
    file: FileVersionRef;
    /** Library ETag at checkout. */
    etag?: string | null;
    /** Media type. */
    media_type: MediaType;
    /** Bytes. */
    size: number;
    /** Server-generated URL path to fetch the bytes once, relative to the Desk service. */
    download_path: string;
    /** Expiry. */
    expires_at: string;
};

/** One-time checkout (download) identifier (prefix cko_). */
export type CheckoutId = string;

/** A signed audit checkpoint, written to the evidence store. */
export type Checkpoint = {
    /** Last sequence covered. */
    seq: number;
    /** Hash of the entry at seq. */
    root_hash: Sha256;
    /** When signed. */
    at: string;
    /** Signing key id. */
    key_id: string;
    /** Base64 Ed25519 signature over 'seq:root_hash:at'. */
    signature: string;
    /** Evidence-store object holding the checkpoint. */
    evidence_sha256?: Sha256 | null;
};

/** Where a value came from: document, page, box and the text as written. */
export type Citation = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Citation id. */
    id: CitationId;
    /** The source document. */
    document: DocumentRef;
    /** 1-based page number. */
    page: number;
    /** Region of the value on the page. */
    box: Box;
    /** The value's text exactly as it appears, any script. */
    text_as_written: string;
    /** Normalised text (ASCII digits, folded separators), if different. */
    normalized?: string | null;
    /** How the value was established: trusted text layer, two readers agreeing, a classic reader re-reading the crop, or a person resolving a dispute. */
    method: "text_layer" | "reader_consensus" | "classic_reread" | "person";
    /** Readers whose reading supports this value. */
    readers?: ReaderInfo[];
    /** Evidence-store hash of the cropped region image, if stored. */
    crop_sha256?: Sha256 | null;
    /** When the citation was recorded. */
    created_at: string;
};

/** The value comes from a document region. */
export type CitationEvidence = {
    /** Evidence kind. */
    kind: "citation";
    /** Citation from get_extraction. */
    citation_id: CitationId;
};

/** Citation identifier (prefix cit_). */
export type CitationId = string;

/** A distinct client error in the owner's list; repeats are counted, not stored again. */
export type ClientErrorRecord = {
    /** Hash of kind, message, screen and the first stack frame. */
    fingerprint: Sha256;
    /** The latest report. */
    report: ClientErrorReport;
    /** Reports received. */
    count: number;
    /** First received. */
    first_seen_at: string;
    /** Last received. */
    last_seen_at: string;
    /** Who reported it last; None when signed out. */
    user_id?: UserId | null;
};

/** An error seen by the web app (POST /client-errors): an error boundary, an unhandled rejection or a 5xx */
export type ClientErrorReport = {
    /** Kind of error. */
    kind: "render_error" | "unhandled_rejection" | "http_error";
    /** Error message. */
    message: string;
    /** Stack trace. */
    stack?: string | null;
    /** Screen where it happened. */
    screen: ScreenId;
    /** HTTP status, for http_error. */
    http_status?: number | null;
    /** API operation, for http_error. */
    operation_id?: string | null;
    /** App version. */
    app_version: AppVersion;
    /** Interface language. */
    language: Lang;
    /** Browser and system label. */
    browser?: string | null;
    /** When it happened (client clock). */
    occurred_at: string;
};

/** A closed accounting period: changes dated within it are T3. */
export type ClosedPeriod = {
    /** Workbook; None for all. */
    file_id?: FileId | null;
    /** Table. */
    table_id?: Slug | null;
    /** Date column deciding the period. */
    date_column_id?: Slug | null;
    /** Closed through this date, inclusive. */
    through: string;
};

/** How values of a column are written. */
export type ColumnLocale = {
    /** Digits used where numbers or dates are stored as text. */
    digit_set?: DigitSet;
    /** Calendar of date values; None for non-date columns. */
    calendar?: Calendar | null;
    /** Dates stored as Excel serials or as text; None for non-date columns. */
    date_storage?: "serial" | "text" | null;
    /** Field order of text dates. */
    date_order?: "dmy" | "mdy" | "ymd" | null;
    /** Fixed currency of an amount column. */
    currency?: Currency | null;
    /** Column that gives the currency per row. */
    currency_column?: Slug | null;
    /** Display unit of amounts, e.g. rial or toman. */
    unit?: string | null;
    /** Header multiplier, e.g. 1000 for 'in thousands'. */
    multiplier?: DecimalStr;
    /** Dominant number format code. */
    number_format?: string | null;
};

/** One column of a table. */
export type ColumnModel = {
    /** Column id, stable across versions. */
    id: Slug;
    /** Header text as written; multi-row headers joined with ' / '. */
    header: string;
    /** Header text of each header row, top to bottom. */
    header_cells?: string[];
    /** Column letter in the sheet. */
    letter: string;
    /** Value type. */
    type: ColumnType;
    /** input: typed values; calculated: one relative formula; mixed: formulas with typed-over cells (an exception of formula_uniformity). */
    role: "input" | "calculated" | "mixed";
    /** The column's relative formula (R1C1), for calculated columns. */
    formula_r1c1?: string | null;
    /** Whether rows normally have a value. */
    required?: boolean;
    /** Identifier scheme of an identifier column. */
    identifier_scheme?: "iban" | "card" | "ir_national_id" | "uae_trn" | "other" | null;
    /** How values are written. */
    locale?: ColumnLocale;
    /** Number of non-empty data cells. */
    non_empty?: number;
    /** Number of distinct values. */
    distinct?: number;
    /** Model-written name in the users' languages. */
    display_name?: LocalizedText | null;
    /** Discovery confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
};

/** Per-row values of a column, keyed by a key column (the other side must be grouped). */
export type ColumnQuantity = {
    /** Quantity kind. */
    kind: "column";
    /** Workbook. */
    file_id: FileId;
    /** Table. */
    table_id: Slug;
    /** Value column. */
    column_id: Slug;
    /** Column matched against the other side's groups. */
    key_column: Slug;
};

/** Value type of a column. */
export type ColumnType = "text" | "integer" | "decimal" | "amount" | "percent" | "date" | "datetime" | "identifier" | "status" | "boolean" | "mixed" | "empty";

/** A workbook feature and how well the browser editor supports it. */
export type CompatibilityFeature = {
    /** Feature slug, e.g. pivot, slicer, macro, jalali_format, rtl_sheet, external_link, dynamic_array. */
    feature: string;
    /** How many times it occurs. */
    count: number;
    /** Editor support. */
    support: "supported" | "partial" | "unsupported" | "unknown";
    /** What the user should know. */
    note?: MessageTemplate | null;
};

/** Editor compatibility note: when to use desktop Excel instead of the browser editor. */
export type CompatibilityNote = {
    /** Browser editor, e.g. onlyoffice. */
    editor: string;
    /** Editor version the note was built for. */
    editor_version?: string | null;
    /** Overall advice. */
    verdict: "browser_ok" | "browser_with_care" | "desktop_excel_recommended";
    /** Features found. */
    features?: CompatibilityFeature[];
};

/** complete_item tool input. */
export type CompleteItemRequest = {
    /** Item. */
    item_id: WorkItemId;
    /** Outcome. */
    outcome: "done" | "skipped" | "needs_person";
    /** What was done. */
    note?: string | null;
    /** Change sets proposed for it. */
    change_set_ids?: ChangeSetId[];
    /** Findings opened for it. */
    finding_ids?: FindingId[];
    /** Questions asked for it. */
    decision_ids?: DecisionId[];
};

/** Versions in force when the example was captured. */
export type ComponentVersions = {
    /** Models. */
    models?: ModelInfo[];
    /** Readers. */
    readers?: ReaderInfo[];
    /** Prompt version. */
    prompt_version?: string | null;
    /** Skill version. */
    skill_version?: string | null;
    /** Pipeline version. */
    pipeline_version?: string | null;
};

/** Row condition in the rule grammar documented on Rule. */
export type Condition = string;

/** Two quantities in different sheets or workbooks are equal (per group when grouped). */
export type CrossEqualityRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "cross_equality";
    /** Left side. */
    left: Quantity;
    /** Right side. */
    right: Quantity;
    /** Numeric tolerance. */
    tolerance?: Tolerance;
};

/** ISO 4217 currency code, e.g. AED, IRR, USD. Toman is a display unit of IRR (x10), not a currency. */
export type Currency = string;

/** Opaque page cursor issued by the server (base64url, at most 512 characters). */
export type Cursor = string;

/** Kind of data a figure was computed on. Only production figures may be called accuracy. */
export type DataKind = "production" | "synthetic" | "public";

/** A date or date-time cell (a serial number with a date format in the file). */
export type DateCellValue = {
    /** Value type. */
    type: "date";
    /** ISO Gregorian date (YYYY-MM-DD) or local date-time (YYYY-MM-DDTHH:MM:SS). */
    value: string;
    /** Excel serial number as stored (1900 date system), if known. */
    serial?: DecimalStr | null;
};

/** A date field value. */
export type DateFieldValue = {
    /** Field value kind. */
    kind: "date";
    /** Parsed date. */
    date: DateValue;
};

/** Dates in the listed columns are in order within each row (e.g. order <= ship <= delivery). */
export type DateOrderRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "date_order";
    /** Table. */
    table_id: Slug;
    /** Date columns in their required order. */
    columns: Slug[];
    /** Whether equal dates are allowed. */
    allow_equal?: boolean;
    /** Whether empty dates are skipped instead of failing. */
    skip_empty?: boolean;
};

/** A parsed date (N2 parse_date). raw is always kept; iso is None when it could not be decided. */
export type DateValue = {
    /** The text exactly as written, any script and calendar. */
    raw: string;
    /** ISO Gregorian date, or None when unknown or ambiguous. */
    iso?: string | null;
    /** Calendar the raw text was written in; unknown when ambiguous. */
    calendar: Calendar;
    /** Normalisation flags raised while parsing. */
    flags?: Flag[];
};

/** A queue job that failed for good. */
export type DeadJob = {
    /** Job id. */
    id: number;
    /** Job kind. */
    kind: JobKind;
    /** Desk. */
    desk_id?: DeskId | null;
    /** Attempts made. */
    attempts: number;
    /** Last error (no document content). */
    error: string;
    /** When it failed for good. */
    failed_at: string;
};

/** Exact decimal number as a string with ASCII digits, e.g. "-1250.75". Never a JSON float. */
export type DecimalStr = string;

/** Something waiting for a person. Canary status is never part of this shape. */
export type Decision = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Decision id. */
    id: DecisionId;
    /** Desk. */
    desk_id: DeskId;
    /** Kind. */
    kind: DecisionKind;
    /** Status. */
    status: "open" | "decided" | "cancelled";
    /** May be ignored without consequence (shadow disagreements). */
    optional?: boolean;
    /** Title. */
    title: MessageTemplate;
    /** Tier, for change approvals. */
    tier?: Tier | null;
    /** Largest amount involved, for ranking. */
    amount?: Money | null;
    /** What it is about. */
    refs: DecisionRefs;
    /** Question text, for kind question. */
    question?: string | null;
    /** Choices offered. */
    options?: DecisionOption[];
    /** Approval policy, for change approvals. */
    policy?: ApprovalPolicy | null;
    /** Approvals so far. */
    approvals?: Approval[];
    /** Answer, for non-approval kinds. */
    resolution?: DecisionResolution | null;
    /** Who it is routed to. */
    assigned_to?: Principal[];
    /** Delegate. */
    delegated_to?: Principal | null;
    /** Escalation. */
    escalation?: Escalation;
    /** Created. */
    created_at: string;
    /** Decided or cancelled. */
    decided_at?: string | null;
};

/** An action a person takes on a decision (API). */
export type DecisionAction = {
    /** Action. */
    action: "approve" | "reject" | "partial" | "resolve" | "delegate" | "cancel";
    /** Typed key figure (T3). */
    typed_figure?: string | null;
    /** Per-cell verdicts (partial). */
    cell_verdicts?: CellVerdict[];
    /** Chosen option (resolve). */
    option_id?: string | null;
    /** Free value (resolve). */
    value?: string | null;
    /** Delegate (delegate). */
    delegate_to?: Principal | null;
    /** Comment. */
    note?: string | null;
};

/** Decision identifier (prefix dec_). */
export type DecisionId = string;

/** Kinds of things waiting for a person. */
export type DecisionKind = "change_approval" | "disputed_reading" | "finding_ruling" | "model_confirmation" | "model_drift" | "filing_ambiguity" | "question" | "shadow_disagreement";

/** A choice offered to the person. */
export type DecisionOption = {
    /** Option id. */
    id: string;
    /** Label. */
    label: MessageTemplate;
    /** Value the option stands for (e.g. a reader's reading). */
    value?: string | null;
};

/** What a decision is about; which fields are set depends on the kind. */
export type DecisionRefs = {
    /** change_approval. */
    change_set_id?: ChangeSetId | null;
    /** disputed_reading. */
    extraction_id?: ExtractionId | null;
    /** disputed_reading: field, or section.index.field for rows. */
    field_name?: string | null;
    /** finding_ruling. */
    finding_id?: FindingId | null;
    /** model_confirmation, model_drift, filing_ambiguity. */
    file_id?: FileId | null;
    /** model_confirmation, model_drift (new version). */
    model_version_id?: ModelVersionId | null;
    /** model_drift: version in force. */
    from_model_version_id?: ModelVersionId | null;
    /** shadow_disagreement. */
    shadow_comparison_id?: ShadowComparisonId | null;
    /** question: the item the bot was working on. */
    work_item_id?: WorkItemId | null;
    /** question: the asking employee. */
    employee_id?: EmployeeId | null;
};

/** Answer to a non-approval decision. */
export type DecisionResolution = {
    /** Chosen option. */
    option_id?: string | null;
    /** Free value (e.g. the correct reading). */
    value?: string | null;
    /** Note. */
    note?: string | null;
    /** Who. */
    by: Actor;
    /** When. */
    at: string;
};

/** A defined name of the workbook. */
export type DefinedName = {
    /** Name as defined. */
    name: string;
    /** Formula or reference it stands for, as stored. */
    refers_to: string;
    /** Sheet scope; None for workbook scope. */
    scope_sheet?: SheetName | null;
    /** Hidden name. */
    hidden?: boolean;
};

/** Summary of the formula dependency graph (W3 to_summary). */
export type DependencySummary = {
    /** Formula cells in the workbook. */
    formula_cells: number;
    /** Formula regions. */
    region_count: number;
    /** Input ranges (graph leaves). */
    input_ranges: number;
    /** Edges between nodes. */
    edges: number;
    /** Edges between sheets. */
    cross_sheet_edges: number;
    /** Edges to other workbooks. */
    cross_workbook_edges: number;
    /** Formula regions. */
    regions?: FormulaRegion[];
    /** External links. */
    external_workbooks?: ExternalWorkbook[];
    /** Engine verifications. */
    verification?: GraphVerification[];
    /** Circular reference groups found. */
    cycles?: number;
};

/** A formula cell that depends on a changed cell. */
export type DependentCell = {
    /** Cell. */
    cell: CellRef;
    /** Formula as stored (A1). */
    formula: string;
    /** Table. */
    table_id?: Slug | null;
    /** Column. */
    column_id?: Slug | null;
    /** Row key. */
    row_key?: RowKey | null;
    /** Values per source. */
    values: EngineValue[];
    /** Value changed. */
    moved: boolean;
    /** Both engines computed the same after value. */
    engines_agree: boolean;
};

/** Dependent formulas of one sheet of one workbook. */
export type DependentGroup = {
    /** Workbook. */
    file_id: FileId;
    /** File name for display. */
    workbook_name: FileName;
    /** Sheet. */
    sheet: SheetName;
    /** Dependent cells in this group, including those not listed. */
    count: number;
    /** Listed cells (moved cells first). */
    cells?: DependentCell[];
    /** True when not every cell is listed. */
    truncated?: boolean;
};

/** A team's unit of work: folders, people, workbooks, AI team and settings. */
export type Desk = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Desk id. */
    id: DeskId;
    /** Name, any script. */
    name: string;
    /** Description. */
    description?: string | null;
    /** Lifecycle state. */
    state: "provisioning" | "active" | "suspended" | "archived";
    /** Created. */
    created_at: string;
    /** Creator. */
    created_by: Principal;
    /** Roles; at least one owner. */
    roles: RoleAssignment[];
    /** Fewer than two distinct people can approve; recorded on every approval. */
    single_approver: boolean;
    /** Attached folders. */
    folders?: DeskFolder[];
    /** Thresholds, most specific scope wins. */
    thresholds?: Threshold[];
    /** Autonomy per workbook and task type. */
    autonomy?: AutonomyEntry[];
    /** Quotas. */
    quotas?: DeskQuotas;
    /** AI team; None while provisioning or without Forge. */
    ai_team?: AiTeam | null;
    /** Library account names. */
    library_accounts?: LibraryAccounts | null;
    /** Settings. */
    settings?: DeskSettings;
};

/** Create a desk. */
export type DeskCreate = {
    /** Name. */
    name: string;
    /** Description. */
    description?: string | null;
    /** Owners; defaults to the creator. */
    owners?: Principal[];
    /** Approvers. */
    approvers?: Principal[];
    /** Second approvers. */
    second_approvers?: Principal[];
    /** Create a team folder or attach one. */
    folder: "new_team_folder" | "attach_existing";
    /** Folder to attach for attach_existing, relative to the creating user's Nextcloud root. The server checks the creating user can read it, as that user, before attaching. */
    attach_path?: LibraryPath | null;
};

/** A folder attached to a desk; the desk works only inside its folders. */
export type DeskFolder = {
    /** Folder id. */
    id: FolderId;
    /** Nextcloud path relative to the attaching user's root (no leading '/'). Display only: the folder is addressed by nc_file_id. */
    path: LibraryPath;
    /** The library's node id that pins the folder checked at attach time, for any backend: the Nextcloud file id, or the built-in library's node id (library_nodes). The name is kept for compatibility. */
    nc_file_id: number;
    /** Most the desk may do here: write only if the attaching user could write. Read-only folders are never changed by the desk. */
    access: "read" | "write";
    /** team_folder: created for the desk; attached: an existing folder; shared_in: shared with the desk. */
    kind: "team_folder" | "attached" | "shared_in";
    /** Standard layout (Inbox, Documents, Books, Reports, Archive) created. */
    layout_created?: boolean;
    /** When attached. */
    attached_at: string;
    /** Who attached it. */
    attached_by: Actor;
};

/** Desk identifier (prefix dsk_). */
export type DeskId = string;

/** A desk the user belongs to. */
export type DeskMembership = {
    /** Desk. */
    desk_id: DeskId;
    /** Desk name. */
    desk_name: string;
    /** User's roles. */
    roles: DeskRole[];
};

/** Programme metrics of a desk for a period (Q1). */
export type DeskMetrics = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Desk. */
    desk_id: DeskId;
    /** Data kind of every figure in this document. */
    data_kind: DataKind;
    /** Period start. */
    period_start: string;
    /** Period end. */
    period_end: string;
    /** When computed. */
    generated_at: string;
    /** Figures. */
    metrics: MetricValue[];
};

/** Quotas set by IT. */
export type DeskQuotas = {
    /** Onboarded workbooks. */
    max_workbooks?: number | null;
    /** Proposals per day. */
    max_change_sets_per_day?: number | null;
    /** Forge runs per day. */
    max_ai_runs_per_day?: number | null;
    /** Team folder size. */
    storage_gb?: number | null;
};

/** 'Ask the desk' (POST /desks/{desk_id}/requests): a person's request becomes a work item of kind */
export type DeskRequest = {
    /** The request, in any language. */
    text: string;
    /** Objects it is about. */
    refs?: WorkRefs;
    /** 0 (highest) to 9. */
    priority?: number;
    /** Role that should handle it; None lets the desk manager decide. */
    role?: AiRole | null;
};

/** Role of a person or group on a desk. */
export type DeskRole = "owner" | "approver" | "second_approver" | "member" | "ai_supervisor";

/** Desk settings. */
export type DeskSettings = {
    /** Default language for messages. */
    language?: Lang;
    /** Share of an approver's queue planted as canaries (0.01-0.02). */
    canary_rate?: Ratio;
    /** Share of auto-applied work sampled for re-performance. */
    auto_sample_rate?: Ratio;
    /** Open decisions per approver before routing elsewhere. */
    approver_queue_cap?: number;
    /** Resubmissions before a decision is raised. */
    max_resubmissions?: number;
    /** Closed periods. */
    closed_periods?: ClosedPeriod[];
};

/** Digits used in stored text: ASCII, Persian (U+06F0-06F9), Arabic-Indic (U+0660-0669), mixed or none. */
export type DigitSet = "ascii" | "persian" | "arabic_indic" | "mixed" | "none";

/** A cell written by the change set. */
export type DirectChange = {
    /** Cell (file_id set). */
    address: CellAddress;
    /** Value before. */
    before: CellValue;
    /** Value after. */
    after: CellValue;
    /** Operation that wrote it. */
    op_index: number;
    /** Table. */
    table_id?: Slug | null;
    /** Column. */
    column_id?: Slug | null;
    /** Row key. */
    row_key?: RowKey | null;
    /** Set when before and after look identical. */
    lookalike?: LookalikeNote | null;
};

/** How a model version was discovered. */
export type DiscoveryInfo = {
    /** Discovery start. */
    started_at: string;
    /** Discovery end. */
    finished_at: string;
    /** Versions of discovery components and engines. */
    component_versions?: { [key: string]: string };
    /** Past file versions mined for rules. */
    history_versions_used?: number;
    /** Linked workbooks read during discovery. */
    linked_file_ids?: FileId[];
};

/** Space on one of the package's volumes. */
export type DiskUsage = {
    /** Volume. */
    volume: "library" | "evidence" | "backups" | "logs" | "database";
    /** Size. */
    total_bytes: number;
    /** Free. */
    free_bytes: number;
};

/** A self-consistency gate on the document: arithmetic, checksums, bilingual agreement. */
export type DocumentCheck = {
    /** Which gate. */
    check: "line_sum" | "vat" | "total" | "running_balance" | "bilingual_match" | "checksum" | "page_count";
    /** Whether it passed. */
    ok: boolean;
    /** Explanation, e.g. the expected and found totals. */
    detail?: MessageTemplate | null;
};

/** A source document (PDF or image) identified by content. */
export type DocumentRef = {
    /** Hash of the document bytes; the primary identity of a document. */
    sha256: Sha256;
    /** Library file it came from, if any. */
    file_id?: FileId | null;
    /** Library version it came from, if any. */
    version_id?: FileVersionId | null;
    /** File name for display. */
    name?: FileName | null;
    /** Number of pages. */
    pages?: number | null;
};

/** E-mail address (shape checked only). */
export type Email = string;

/** AI employee identifier (prefix emp_). */
export type EmployeeId = string;

/** An empty cell. */
export type EmptyValue = {
    /** Value type. */
    type: "empty";
};

/** Calculation engine: LibreOffice headless (UNO) or Aspose.Cells. */
export type Engine = "libreoffice" | "aspose";

/** Whether an engine could open and recalculate the workbook. */
export type EngineCheck = {
    /** Engine. */
    engine: Engine;
    /** Engine version. */
    version: string;
    /** Opened the copy. */
    opened: boolean;
    /** Recalculated it. */
    recalculated: boolean;
    /** Formula cells it could not compute. */
    uncomputed_cells?: number;
    /** Cells where it disagreed with the cached values. */
    disagreements?: number;
    /** Error, if it failed. */
    error?: string | null;
};

/** A cell where the engines disagree after the change; it goes to a person. */
export type EngineDisagreement = {
    /** Cell. */
    address: CellAddress;
    /** Each engine's values. */
    values: EngineValue[];
};

/** Engine self-test at onboarding (X5 self_test plus both engines). */
export type EngineSelfTest = {
    /** All steps passed; otherwise the workbook is read-only for AI. */
    ok: boolean;
    /** When it ran. */
    ran_at: string;
    /** No-op patch passes the proof. */
    noop_patch: SelfTestStep;
    /** A patch and its reverse both pass the proof and restore the original content (X1 content fingerprint, the cell's value and style). */
    reversible_patch: SelfTestStep;
    /** Per-engine results. */
    engines?: EngineCheck[];
};

/** A cell's value before and after the change from one source. */
export type EngineValue = {
    /** cached value, or an engine's recalculation. */
    source: ValueSource;
    /** Before; None if not computed. */
    before?: CellValue | null;
    /** After; None if not computed. */
    after?: CellValue | null;
};

/** An Excel error value. */
export type ErrorValue = {
    /** Value type. */
    type: "error";
    /** The error code. */
    value: ExcelError;
};

/** Escalation state; decisions never expire silently. */
export type Escalation = {
    /** 0 until escalated, then 1, 2 ... */
    level?: number;
    /** Next escalation time. */
    escalate_at?: string | null;
    /** Who it was escalated to. */
    escalated_to?: Principal[];
};

/** A labelled example captured from normal use (V1). Production data only. */
export type EvalExample = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Id. */
    id: EvalExampleId;
    /** Desk. */
    desk_id: DeskId;
    /** Always production: synthetic data is never stored as examples. */
    data_kind: "production";
    /** Event that yielded it. */
    source: "approval_uncorrected" | "rejection" | "cell_correction" | "dispute_resolution" | "ai_cell_overwrite" | "second_approval" | "reperformance" | "finding_not_a_problem";
    /** weak only for an uncorrected approval. */
    strength: "weak" | "strong";
    /** What it evaluates. */
    task: "extraction_field" | "book_value" | "reader_choice" | "rule_relaxation";
    /** Inputs. */
    inputs: EvalInputs;
    /** What the AI produced. */
    produced?: ProducedValue | null;
    /** Label. */
    label: EvalLabel;
    /** Whether produced equals the label after normalisation. */
    ai_was_correct?: boolean | null;
    /** Component versions. */
    versions?: ComponentVersions;
    /** Captured. */
    created_at: string;
};

/** Evaluation example identifier (prefix evx_). */
export type EvalExampleId = string;

/** Inputs of an evaluation example, by reference (resolved from the evidence store only). */
export type EvalInputs = {
    /** Document. */
    document_sha256?: Sha256 | null;
    /** Page. */
    page?: number | null;
    /** Region. */
    box?: Box | null;
    /** Extraction. */
    extraction_id?: ExtractionId | null;
    /** Field. */
    field_name?: string | null;
    /** Workbook version. */
    file?: FileVersionRef | null;
    /** Workbook model version. */
    model_version_id?: ModelVersionId | null;
    /** Change set. */
    change_set_id?: ChangeSetId | null;
    /** Part of the change set. */
    selection?: CellSelection | null;
    /** Rule, for rule-relaxation examples. */
    rule_id?: RuleId | null;
    /** Finding. */
    finding_id?: FindingId | null;
    /** Decision that produced the label. */
    decision_id?: DecisionId | null;
};

/** The label: the right value or choice. */
export type EvalLabel = {
    /** Right value. */
    value?: string | null;
    /** Right choice, e.g. a reader engine or a verdict. */
    choice?: string | null;
    /** Who provided it. */
    by: Actor;
    /** When. */
    at: string;
};

/** An event: appended to the audit chain and pushed on the desk's live stream. */
export type Event = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Event id. */
    id: EventId;
    /** Per-desk stream sequence; clients replay from a cursor (Last-Event-ID). */
    seq: number;
    /** Type. */
    type: EventType;
    /** When. */
    at: string;
    /** Desk; None for service-wide events. */
    desk_id?: DeskId | null;
    /** Who or what caused it. */
    actor: Actor;
    /** Object it is about. */
    subject: SubjectRef;
    /** Payload: small scalar fields, e.g. from_state, to_state, tier, progress. */
    data?: { [key: string]: JsonScalar | JsonScalar[] };
};

/** Event identifier (prefix evt_). */
export type EventId = string;

/** Event types on the audit chain and the live stream. Data keys of the 1.1.0 types: */
export type EventType = "change_set.created" | "change_set.state_changed" | "decision.created" | "decision.updated" | "finding.opened" | "finding.updated" | "file.version_added" | "human_change.recorded" | "onboarding.progress" | "model.version_saved" | "model.item_reviewed" | "autonomy.changed" | "employee.activity" | "extraction.completed" | "work_item.changed" | "desk.changed" | "audit.checkpoint" | "feedback.created" | "system.updated" | "system.migrated";

/** File content already in the evidence store (e.g. a document being filed). */
export type EvidenceContent = {
    /** Content kind. */
    kind: "evidence";
    /** Evidence-store hash. */
    sha256: Sha256;
    /** Media type. */
    media_type: MediaType;
};

/** Where a proposed value comes from: a citation, a person's instruction or a workbook cell. */
export type EvidenceRef = CitationEvidence | InstructionEvidence | WorkbookEvidence;

/** Excel error values. */
export type ExcelError = "#NULL!" | "#DIV/0!" | "#VALUE!" | "#REF!" | "#NAME?" | "#NUM!" | "#N/A" | "#GETTING_DATA" | "#SPILL!" | "#CALC!" | "#FIELD!" | "#BLOCKED!" | "#CONNECT!" | "#BUSY!" | "#UNKNOWN!";

/** Row expression in the rule grammar documented on Rule, over column ids of the rule's table. */
export type Expression = string;

/** An external identity linked to an internal subject id (identity_links). Linking never changes the */
export type ExternalIdentity = {
    /** Identity provider, e.g. keycloak or active_directory. */
    provider: string;
    /** The provider's subject id or account name. */
    subject: PrincipalRef;
    /** When linked. */
    linked_at: string;
};

/** An external link of the workbook. */
export type ExternalWorkbook = {
    /** Number of the externalLink part. */
    index: number;
    /** Target as stored in the link, verbatim and untrusted (may be absolute, a URL or contain '..'). Display only: never used as a library path; links resolve only through file_id. */
    target: string;
    /** Library file the target resolved to. */
    file_id?: FileId | null;
    /** Whether the target was found in the library. */
    resolved: boolean;
    /** Sheet names of the linked workbook as cached in the link. */
    sheet_names?: SheetName[];
};

/** One field of a document as extracted, with its provenance. */
export type ExtractedField = {
    /** Field name from the document type's schema, e.g. invoice_number, total, vat, issue_date. */
    name: string;
    /** accepted: two independent readers agree and gates pass; disputed: unresolved, a decision is open; missing: not found. */
    status: "accepted" | "disputed" | "missing";
    /** Accepted value; None when disputed or missing. */
    value?: FieldValue | null;
    /** Citation of the accepted value. */
    citation_id?: CitationId | null;
    /** Every reader's reading of this field. */
    reads?: ReaderRead[];
    /** Flags raised for the field. */
    flags?: Flag[];
    /** Decision opened for a disputed field. */
    decision_id?: DecisionId | null;
};

/** One row of a repeated section (invoice lines, statement transactions). */
export type ExtractedRow = {
    /** Section name, e.g. lines or transactions. */
    section: string;
    /** 0-based row index in the section, in document order. */
    index: number;
    /** Fields of the row. */
    fields: ExtractedField[];
};

/** Everything read from one document, with a citation per accepted value. */
export type Extraction = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Extraction id. */
    id: ExtractionId;
    /** Desk that owns it. */
    desk_id: DeskId;
    /** The document. */
    document: DocumentRef;
    /** Classified document type. */
    doc_type: "invoice" | "bank_statement" | "letter" | "unknown";
    /** Languages detected on the document. */
    languages?: Lang[];
    /** complete: all required fields accepted; partial: some missing; disputed: at least one decision open; failed: could not be read. */
    status: "complete" | "partial" | "disputed" | "failed";
    /** Header-level fields. */
    fields?: ExtractedField[];
    /** Repeated sections. */
    rows?: ExtractedRow[];
    /** Self-consistency gates. */
    checks?: DocumentCheck[];
    /** Citations referenced by citation_id in fields and rows. */
    citations?: Citation[];
    /** Version of the extraction pipeline; part of the cache key with the hash. */
    pipeline_version: string;
    /** When the extraction finished. */
    created_at: string;
};

/** Extraction identifier (prefix ext_). */
export type ExtractionId = string;

/** A feedback item in the owner's list (FB1). */
export type Feedback = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Feedback id. */
    id: FeedbackId;
    /** Bug, idea or question. */
    kind: FeedbackKind;
    /** The user's text, as written. */
    text: string;
    /** Owner's status. */
    status: FeedbackStatus;
    /** Version that fixed it (status fixed only). */
    fixed_in_version?: AppVersion | null;
    /** Owner's note. */
    owner_note?: string | null;
    /** Screenshot in the evidence store. */
    screenshot_sha256?: Sha256 | null;
    /** Screen and objects in view when sent. */
    context: FeedbackContext;
    /** Who sent it, filled by the server from the session. */
    by: Actor;
    /** Sent. */
    created_at: string;
    /** Last status change. */
    updated_at: string;
};

/** What the user was looking at, filled automatically by the app. The server keeps only ids the user may */
export type FeedbackContext = {
    /** Screen in view. */
    screen: ScreenId;
    /** Desk in view. */
    desk_id?: DeskId | null;
    /** Change set in view. */
    change_set_id?: ChangeSetId | null;
    /** Decision in view. */
    decision_id?: DecisionId | null;
    /** File in view. */
    file_id?: FileId | null;
    /** Finding in view. */
    finding_id?: FindingId | null;
    /** Work item in view. */
    work_item_id?: WorkItemId | null;
    /** App version. */
    app_version: AppVersion;
    /** Interface language. */
    language: Lang;
    /** Browser and system label. */
    browser?: string | null;
};

/** Send feedback (POST /feedback): any signed-in user, from any Office screen. */
export type FeedbackCreate = {
    /** Bug, idea or question. */
    kind: FeedbackKind;
    /** What happened or what is wanted, in any language. */
    text: string;
    /** Optional screenshot. */
    screenshot?: ScreenshotUpload | null;
    /** Screen and objects in view. */
    context: FeedbackContext;
};

/** The owner's export (GET /admin/feedback/export): feedback and client errors, to carry off an air-gapped */
export type FeedbackExport = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** When exported. */
    generated_at: string;
    /** Installed version of the package. */
    version: AppVersion;
    /** Contract version. */
    contract_version: string;
    /** Feedback items. */
    feedback?: Feedback[];
    /** Distinct client errors. */
    client_errors?: ClientErrorRecord[];
};

/** Feedback item identifier (prefix fbk_). */
export type FeedbackId = string;

/** Kind of feedback: a bug, an idea or a question. */
export type FeedbackKind = "bug" | "idea" | "question";

/** Owner's status of a feedback item: new, planned, fixed (in a named version) or declined. */
export type FeedbackStatus = "new" | "planned" | "fixed" | "declined";

/** Set a feedback item's status (PATCH /admin/feedback/{feedback_id}, instance admin). */
export type FeedbackUpdate = {
    /** New status. */
    status: FeedbackStatus;
    /** Version that fixed it (status fixed only). */
    fixed_in_version?: AppVersion | null;
    /** Owner's note. */
    owner_note?: string | null;
};

/** A typed extracted value: text, amount, date, number or identifier. */
export type FieldValue = TextFieldValue | AmountFieldValue | DateFieldValue | NumberFieldValue | IdentifierFieldValue;

/** Content of a new file: inline base64 or an evidence-store hash. */
export type FileContent = InlineContent | EvidenceContent;

/** Library file identifier (prefix fil_); stable across moves, renames and versions. */
export type FileId = string;

/** Everything about one library file. */
export type FileInfo = {
    /** Entry. */
    entry: LibraryEntry;
    /** Recent versions, newest first. */
    versions?: FileVersion[];
    /** Lock state. */
    lock?: LockState | null;
    /** Workbook state, for workbooks. */
    workbook?: WorkbookStatus | null;
    /** Extractions, for documents. */
    extraction_ids?: ExtractionId[];
};

/** One file or folder name: a single LibraryPath segment of 1-255 characters, not '.' or '..', no '/', backslash, control or bidi-control character, Unicode NFC (non-NFC is rejected). */
export type FileName = string;

/** One stored version of a file. */
export type FileVersion = {
    /** Version id. */
    id: FileVersionId;
    /** File. */
    file_id: FileId;
    /** Hash. */
    sha256: Sha256;
    /** Bytes. */
    size: number;
    /** Library ETag. */
    etag?: string | null;
    /** When stored. */
    created_at: string;
    /** Who wrote it, if known. */
    author?: Actor | null;
    /** Version label (e.g. change set id and employee). */
    label?: string | null;
    /** Change set that wrote it, for AI applies. */
    change_set_id?: ChangeSetId | null;
};

/** Identifier of one stored version of a library file (prefix fv_). */
export type FileVersionId = string;

/** One exact version of a library file. */
export type FileVersionRef = {
    /** Library file. */
    file_id: FileId;
    /** Version of that file. */
    version_id: FileVersionId;
    /** Hash of the version's bytes. */
    sha256: Sha256;
    /** File name at that version, for display (server-filled). */
    name?: FileName | null;
    /** Path relative to its attached folder at that version, for display (server-filled). */
    path?: LibraryPath | null;
};

/** A discrepancy found by a rule, a declared check, a human edit or an AI employee. */
export type Finding = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Finding id. */
    id: FindingId;
    /** Desk. */
    desk_id: DeskId;
    /** Stable key: reruns update the same finding. */
    key: string;
    /** Origin. */
    source: "rule_exception" | "reconciliation" | "human_change" | "onboarding" | "ai_employee";
    /** Rule, for rule exceptions. */
    rule_id?: RuleId | null;
    /** Model version, for rule exceptions. */
    model_version_id?: ModelVersionId | null;
    /** Declared reconciliation check. */
    check_id?: string | null;
    /** Reconciliation match rule. */
    match_rule_id?: string | null;
    /** Severity. */
    severity: "info" | "low" | "medium" | "high";
    /** Status. */
    status: "open" | "resolved" | "not_a_problem" | "closed_not_reproduced" | "waived";
    /** Title. */
    title: MessageTemplate;
    /** Subject. */
    subject: FindingSubject;
    /** Supporting citations. */
    citations?: CitationId[];
    /** Amount at stake. */
    amount?: Money | null;
    /** Who opened it. */
    opened_by: Actor;
    /** First seen. */
    opened_at: string;
    /** Last reproduced. */
    last_seen_at: string;
    /** Runs that reproduced it. */
    run_count?: number;
    /** Closed. */
    closed_at?: string | null;
    /** Ruling. */
    ruling?: FindingRuling | null;
    /** Ruling decision. */
    decision_id?: DecisionId | null;
};

/** Finding identifier (prefix fnd_). */
export type FindingId = string;

/** A person's ruling on a finding. */
export type FindingRuling = {
    /** Ruling. */
    verdict: "fix_needed" | "not_a_problem" | "waive_rule";
    /** Who. */
    by: Actor;
    /** When. */
    at: string;
    /** Note. */
    note?: string | null;
};

/** What a finding is about. */
export type FindingSubject = {
    /** Workbook or document file. */
    file_id?: FileId | null;
    /** Version where found. */
    version_id?: FileVersionId | null;
    /** Table. */
    table_id?: Slug | null;
    /** Row. */
    row_key?: RowKey | null;
    /** Cells. */
    cells?: CellAddress[];
    /** Document, for document-to-book findings. */
    document_sha256?: Sha256 | null;
};

/** Fingerprint of a workbook package (X1). */
export type Fingerprint = {
    /** Hash of the whole file. */
    sha256: Sha256;
    /** Hash of every package part, by part name (e.g. xl/worksheets/sheet1.xml). */
    parts: { [key: string]: Sha256 };
    /** Counts per sheet. */
    sheets: SheetCounts[];
    /** Number of defined names. */
    defined_names: number;
    /** Number of external links. */
    external_links: number;
    /** Has a VBA project part. */
    has_macros: boolean;
    /** Workbook structure protection on. */
    workbook_protected?: boolean;
    /** Hash of cell content (type, exact value, formula with shared formulas expanded), merges, validations, conditional formats, tables, hyperlink and comment positions; unchanged by zip order, timestamps, document properties, styles-only edits or string re-serialisation. */
    content_sha256?: Sha256 | null;
};

/** Normalisation flag slug. Known values: ambiguous_slash, mixed_digit_sets, persian_digits, arabic_digits, bidi_stripped, toman_converted, multiplier_applied, negative_parentheses, trailing_minus, unparseable, ambiguous_calendar, future_date, checksum_failed, lookalike_characters, half_space_removed. */
export type Flag = string;

/** Create a folder in an attached folder (POST /desks/{desk_id}/library/folders). */
export type FolderCreateRequest = {
    /** Attached folder. */
    folder_id: FolderId;
    /** Path of the new folder inside the attached folder, ending in its name. */
    path: LibraryPath;
};

/** Attached-folder identifier (prefix fld_). */
export type FolderId = string;

/** A folder inside one of the desk's attached folders. */
export type FolderPath = {
    /** Attached folder. */
    folder_id: FolderId;
    /** Path inside it; None for its root. */
    path?: LibraryPath | null;
};

/** Registered Forge instance identifier (prefix fgi_). */
export type ForgeInstanceId = string;

/** Body of the batched event posted to a desk's Forge trigger (B1). At most 256 KB, 120 per hour. */
export type ForgeTriggerPayload = {
    /** Desk. */
    desk_id: DeskId;
    /** Key; duplicates are ignored. */
    idempotency_key: string;
    /** Queued items. */
    items_waiting: number;
    /** Queued items per work-item kind. */
    by_kind?: { [key: string]: number };
    /** Oldest queued item. */
    oldest_at?: string | null;
    /** One line for the bot, e.g. '12 items need attention; call next_items'. */
    message: string;
};

/** A run of cells carrying one relative formula (a node of the dependency graph). */
export type FormulaRegion = {
    /** Region id. */
    id: Slug;
    /** Sheet. */
    sheet: SheetName;
    /** Cells of the region. */
    range: RangeRef;
    /** The shared relative formula. */
    formula_r1c1: string;
    /** Number of formula cells. */
    cell_count: number;
    /** Table the region lies in. */
    table_id?: Slug | null;
    /** Column the region fills. */
    column_id?: Slug | null;
    /** Ranges it reads (file_id set for other workbooks). */
    reads?: RangeAddress[];
    /** Functions used, upper case without _xlfn. */
    functions?: string[];
    /** Uses volatile functions (NOW, RAND, OFFSET ...). */
    volatile?: boolean;
    /** Uses INDIRECT, OFFSET or unknown functions; references not resolvable. */
    dynamic?: boolean;
};

/** Every row of a calculated column carries the same relative (R1C1) formula. */
export type FormulaUniformityRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "formula_uniformity";
    /** Table. */
    table_id: Slug;
    /** Calculated column. */
    column_id: Slug;
    /** The column's formula in R1C1 form. */
    formula_r1c1: string;
};

/** Check of the dependency graph against an engine's own precedent tracing. */
export type GraphVerification = {
    /** Engine used. */
    engine: Engine;
    /** Cells compared. */
    sampled_cells: number;
    /** Cells whose precedents differed. */
    mismatches: number;
    /** When it ran. */
    verified_at: string;
};

/** A local group of people (the one-package edition's stand-in for a directory group). Desk roles may be */
export type Group = {
    /** Group id; never changes. */
    id: GroupId;
    /** Name; unique. */
    name: GroupName;
    /** Description. */
    description?: string | null;
    /** Members. */
    members?: UserId[];
    /** Directory group this group maps to after the enterprise migration. */
    external_group?: PrincipalRef | null;
    /** Created. */
    created_at: string;
};

/** Create a group (POST /admin/groups, instance admin). */
export type GroupCreate = {
    /** Name; unique (name_conflict otherwise). */
    name: GroupName;
    /** Description. */
    description?: string | null;
    /** First members. */
    members?: UserId[];
};

/** Group identifier (prefix grp_): a local group in the one-package edition; later mapped to a directory group. */
export type GroupId = string;

/** Replace a group's members (PUT /admin/groups/{group_id}/members, instance admin). */
export type GroupMembersUpdate = {
    /** All members. */
    members: UserId[];
};

/** Group name, any script, 1-128 characters, no control or bidi-control character, Unicode NFC. */
export type GroupName = string;

/** A person's write to an onboarded workbook (H1). */
export type HumanChange = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Id. */
    id: HumanChangeId;
    /** Desk. */
    desk_id: DeskId;
    /** Workbook. */
    file_id: FileId;
    /** Previous version. */
    from_version: FileVersionRef;
    /** New version. */
    to_version: FileVersionRef;
    /** The person. */
    by: Actor;
    /** When written. */
    at: string;
    /** Differing cells. */
    cells?: CellDiff[];
    /** Rows appended. */
    rows_added?: number;
    /** Structure changed (raises model drift). */
    structural?: boolean;
    /** Findings opened for new rule violations. */
    finding_ids?: FindingId[];
    /** Waiting change sets marked for re-basing. */
    rebased_change_set_ids?: ChangeSetId[];
};

/** Human change identifier (prefix hch_). */
export type HumanChangeId = string;

/** One hygiene rule (X6 check_hygiene). */
export type HygieneResult = {
    /** Rule. */
    rule: "protection_unchanged" | "no_new_external_links" | "no_new_macros" | "no_new_volatile_functions" | "no_data_leaking_functions" | "defined_names_intact" | "no_new_hidden_sheets" | "only_cell_write_parts_changed";
    /** Passed. */
    ok: boolean;
    /** Offending cells. */
    addresses?: CellAddress[];
    /** Explanation. */
    detail?: string | null;
};

/** An identifier field value with its checksum result. */
export type IdentifierFieldValue = {
    /** Field value kind. */
    kind: "identifier";
    /** Identifier scheme. */
    scheme: "iban" | "card" | "ir_national_id" | "uae_trn" | "invoice_number" | "other";
    /** Text as written. */
    raw: string;
    /** Normalised form (ASCII digits, no spaces) used for matching. */
    normalized: string;
    /** Checksum or format result; None when the scheme has no check. */
    valid?: boolean | null;
};

/** Everything a change set affects, everywhere: direct cells, dependents in every sheet and linked */
export type ImpactReport = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Report id. */
    id: ImpactReportId;
    /** Desk. */
    desk_id: DeskId;
    /** Change set; None for a preview. */
    change_set_id?: ChangeSetId | null;
    /** When computed. */
    created_at: string;
    /** Workbooks changed, at their base versions. */
    base_files: FileVersionRef[];
    /** Linked workbooks recalculated with them. */
    linked_files?: FileVersionRef[];
    /** Model versions used. */
    model_versions?: ModelVersionId[];
    /** Engine name to version. */
    engines?: { [key: string]: string };
    /** Cells written. */
    direct?: DirectChange[];
    /** Dependent formulas by workbook and sheet. */
    dependents?: DependentGroup[];
    /** Rule results. */
    rules?: RuleResults;
    /** Formula-integrity checks. */
    formula_integrity?: IntegrityResult[];
    /** Unresolved items reached. */
    unresolved?: UnresolvedReach[];
    /** Engine disagreements. */
    engine_disagreements?: EngineDisagreement[];
    /** Cells no engine could compute (cached value removed). */
    uncomputed?: CellAddress[];
    /** Counts. */
    summary: ImpactSummary;
    /** True when the change cannot proceed (confirmed rule broken, new error value ...). */
    blocking: boolean;
    /** Blocking reasons and warnings. */
    reasons?: Reason[];
};

/** Impact report identifier (prefix imp_). */
export type ImpactReportId = string;

/** Counts for the top of the impact tab. */
export type ImpactSummary = {
    /** Cells written. */
    direct_cells: number;
    /** Dependent formula cells. */
    dependent_cells: number;
    /** Dependent cells whose value changed. */
    moved_cells: number;
    /** Workbooks with a written cell or a dependent formula. */
    files_affected: number;
    /** Rules checked. */
    rules_checked: number;
    /** Rules newly violated. */
    newly_violated: number;
    /** Unresolved items reached. */
    unresolved: number;
    /** Cells where engines disagree. */
    engine_disagreements: number;
};

/** File content sent inline (small generated reports). */
export type InlineContent = {
    /** Content kind. */
    kind: "inline_base64";
    /** Media type, e.g. text/csv. */
    media_type: MediaType;
    /** Base64 bytes, at most 10 MiB decoded. */
    data: string;
};

/** One cell as seen by xlsx_inspect. */
export type InspectCell = {
    /** Cell. */
    cell: CellRef;
    /** Value. */
    value: CellValue;
    /** Formula (A1), if any. */
    formula?: string | null;
    /** Number format. */
    number_format?: string | null;
    /** Merged range it belongs to. */
    merged_in?: RangeRef | null;
    /** Model table. */
    table_id?: Slug | null;
    /** Model column. */
    column_id?: Slug | null;
    /** Has a comment. */
    has_comment?: boolean;
};

/** xlsx_inspect output. */
export type InspectResult = {
    /** Version inspected. */
    file: FileVersionRef;
    /** Sheet. */
    sheet: SheetName;
    /** Range inspected. */
    range: RangeRef;
    /** Sheet is right-to-left. */
    rtl: boolean;
    /** Non-empty cells, row by row. */
    cells: InspectCell[];
    /** More cells exist than returned. */
    truncated?: boolean;
};

/** The value was given by a person. A bot only points at the stored record that holds the instruction; */
export type InstructionEvidence = {
    /** Evidence kind. */
    kind: "instruction";
    /** Answered decision (ask_human answer) that gave it. */
    decision_id?: DecisionId | null;
    /** Work item whose person-written instructions gave it (decision_id preferred). */
    work_item_id?: WorkItemId | null;
} & ({
    /** Given. */
    decision_id: string;
} | {
    /** Given. */
    work_item_id: string;
});

/** A formula-integrity problem at a cell. */
export type IntegrityIssue = {
    /** Cell. */
    address: CellAddress;
    /** Explanation. */
    detail: MessageTemplate;
};

/** One formula-integrity check. */
export type IntegrityResult = {
    /** Check. */
    check: "no_formula_replaced" | "uniformity_kept" | "aggregation_covers_rows" | "no_reference_to_empty" | "no_new_error_value";
    /** Passed. */
    ok: boolean;
    /** Problems found. */
    issues?: IntegrityIssue[];
    /** Issues found (issues may list fewer). */
    count?: number;
};

/** Review state of a workbook-model item or rule. inferred: discovered, not yet reviewed; */
export type ItemStatus = "inferred" | "confirmed" | "rejected" | "waived";

/** Queue job kind, dotted slug, e.g. workbook.onboard or change_set.apply. */
export type JobKind = string;

/** A JSON string, integer, boolean or null (exact decimals travel as strings). */
export type JsonScalar = string | number | boolean | null;

/** The figure a T3 approver must type; the expected value is never sent to the client. */
export type KeyFigure = {
    /** What to type, e.g. the invoice total. */
    label: MessageTemplate;
    /** Where the figure is in the change set. */
    selection: CellSelection;
};

/** A column combination that identifies a row. */
export type KeyModel = {
    /** Key id. */
    id: Slug;
    /** Key columns. */
    columns: Slug[];
    /** primary: used to address rows; candidate: alternative. */
    kind: "primary" | "candidate";
    /** Share of rows whose key is unique in the base version. */
    unique_ratio: Ratio;
    /** Whether keys kept their rows across past versions. */
    stable_across_versions?: boolean | null;
    /** Discovery confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
};

/** User interface and text language: English, Persian (Farsi) or Arabic. */
export type Lang = "en" | "fa" | "ar";

/** The desk's two library accounts (names only; credentials never leave the Desk service). */
export type LibraryAccounts = {
    /** Account used for all AI reading. */
    read_account: string;
    /** Account that writes approved change sets. */
    applier_account: string;
};

/** A file or folder in the desk's library. */
export type LibraryEntry = {
    /** File id (also for folders). */
    file_id: FileId;
    /** Kind. */
    kind: "file" | "folder";
    /** Name. */
    name: FileName;
    /** Attached folder it lies in. */
    folder_id: FolderId;
    /** Path relative to the attached folder, ending in name. */
    path: LibraryPath;
    /** Media type, for files. */
    media_type?: MediaType | null;
    /** Bytes, for files. */
    size?: number | null;
    /** Last modification. */
    modified_at: string;
    /** Current version. */
    version_id?: FileVersionId | null;
    /** Library ETag. */
    etag?: string | null;
    /** Collaborative tags. */
    tags?: Tag[];
    /** A workbook with a model. */
    onboarded?: boolean;
};

/** library_list tool input. */
export type LibraryListRequest = {
    /** Attached folder; None lists the attached folders. */
    folder_id?: FolderId | null;
    /** Path inside it; None for its root (needs folder_id). */
    path?: LibraryPath | null;
    /** Include subfolders. */
    recursive?: boolean;
    /** Cursor from a previous page. */
    cursor?: Cursor | null;
    /** Entries. */
    limit?: number;
};

/** A page of library entries. */
export type LibraryPage = {
    /** Entries. */
    items: LibraryEntry[];
    /** Cursor for the next page. */
    next_cursor?: Cursor | null;
};

/** Relative library path: '/'-separated segments (each a FileName), no leading or trailing '/', no empty, '.' or '..' segment, no backslash, no control character (U+0000-U+001F, U+007F-U+009F), no bidi embedding/override/isolate (U+202A-U+202E, U+2066-U+2069), Unicode NFC (non-NFC is rejected, never normalised), at most 1024 characters. Not a security boundary on its own: the server canonicalises it again and checks containment under the desk's folder root before any library access. */
export type LibraryPath = string;

/** library_search tool input. */
export type LibrarySearchRequest = {
    /** Words to find in names and paths (any script). */
    query: string;
    /** Limit to one attached folder. */
    folder_id?: FolderId | null;
    /** Limit to media types. */
    media_types?: MediaType[];
    /** Only files modified after. */
    modified_after?: string | null;
    /** Results. */
    limit?: number;
};

/** Result of a person's upload (POST /desks/{desk_id}/library/upload): a new file or a new version. */
export type LibraryUploadResult = {
    /** The file after the upload. */
    entry: LibraryEntry;
    /** The version the upload created. */
    version: FileVersion;
    /** True for a new file; false for a new version of an existing file. */
    created: boolean;
};

/** A relation between tables, within or across workbooks. */
export type Link = {
    /** Link id. */
    id: Slug;
    /** formula_lookup: from lookup formulas; validation_list: from a data-validation list; value_inclusion: values of one column contained in another table's key. */
    kind: "formula_lookup" | "validation_list" | "value_inclusion";
    /** Referencing side (e.g. PO_Lines supplier code). */
    source: LinkEnd;
    /** Referenced side (e.g. Suppliers code). */
    target: LinkEnd;
    /** True when source and target are in different workbooks. */
    cross_workbook: boolean;
    /** Lookup function for formula links, e.g. XLOOKUP. */
    function?: string | null;
    /** Share of source values found in the target. */
    coverage?: Ratio | null;
    /** Source values not found (at most 200 listed). */
    exceptions?: LinkException[];
    /** Sample formulas or ranges supporting the link. */
    evidence?: string[];
    /** Discovery confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
};

/** One end of a link: a table's columns, or a raw range when not in a table. */
export type LinkEnd = {
    /** Workbook. */
    file_id: FileId;
    /** Table, if the end lies in one. */
    table_id?: Slug | null;
    /** Columns of the table. */
    column_ids?: Slug[];
    /** Range, when the end is not a table (e.g. a validation list). */
    range?: RangeAddress | null;
};

/** A value of the source side not found in the target side. */
export type LinkException = {
    /** Key of the source row. */
    row_key?: RowKey | null;
    /** Source cell. */
    cell?: CellAddress | null;
    /** The value as written. */
    value: string;
    /** orphan: no match; lookalike_mismatch: matches only after folding letters or digits (e.g. ي vs ی). */
    kind: "orphan" | "lookalike_mismatch";
};

/** Text in one or more of the three interface languages. At least one language is present. */
export type LocalizedText = {
    /** English text. */
    en?: string | null;
    /** Persian text. */
    fa?: string | null;
    /** Arabic text. */
    ar?: string | null;
};

/** Library lock and editor state of a file. */
export type LockState = {
    /** Locked. */
    locked: boolean;
    /** Lock owner. */
    locked_by?: string | null;
    /** Open editor sessions. */
    editing_sessions?: number;
};

/** Sign in (POST /auth/login). On success the server sets the session cookie __Host-office_session */
export type LoginRequest = {
    /** Sign-in name. */
    username: Username;
    /** Password as typed. */
    password: Password;
};

/** Answer to a successful sign-in (the cookie is in the Set-Cookie header, not here). */
export type LoginResult = {
    /** The signed-in user, their desks and groups. */
    me: Me;
    /** The new session. */
    session: AuthSession;
};

/** A change that looks identical but uses different characters. */
export type LookalikeNote = {
    /** Kind. homoglyph: Latin text with a Cyrillic or Greek letter that renders alike. */
    kind: "arabic_persian_letters" | "digits_as_text" | "mixed_digit_sets" | "invisible_characters" | "homoglyph";
    /** Which characters. */
    detail?: string | null;
};

/** Set or clear the maintenance flag (POST /admin/maintenance). While set, no job is claimed and writes */
export type MaintenanceRequest = {
    /** Set (true) or clear (false). */
    enabled: boolean;
    /** Why (shown to users). */
    reason?: string | null;
};

/** The signed-in user. */
export type Me = {
    /** User. */
    user: Principal;
    /** Preferred language (from the identity backend). */
    language: Lang;
    /** Desks. */
    desks: DeskMembership[];
    /** May create desks. */
    can_create_desk?: boolean;
    /** Sees all desks and quotas. */
    is_it_admin?: boolean;
    /** Sign-in name, when the backend has one. */
    username?: Username | null;
    /** Groups the user belongs to. */
    groups?: Principal[];
    /** Instance admin: manages accounts and groups and sees feedback, errors, usage and health. Sees a desk's content only as a member of that desk. */
    is_admin?: boolean;
    /** The user must choose a new password (POST /auth/password) before anything else. */
    password_change_required?: boolean;
};

/** Media type type/subtype in lower case without parameters, e.g. text/csv. Informational: the server sniffs content itself and never trusts this for handling. */
export type MediaType = string;

/** A translatable message: a template key from the Desk app's catalogue plus parameters. */
export type MessageTemplate = {
    /** Dotted template key, e.g. rule.row_arithmetic or finding.orphan_code. */
    key: string;
    /** Template parameters. Header names and values are given as written in the source. */
    params?: { [key: string]: JsonScalar };
};

/** One measured figure, always labelled with its data kind. */
export type MetricValue = {
    /** Metric. */
    name: "shadow_agreement" | "straight_through_rate" | "override_rate" | "mutation_catch_rate" | "canary_catch_rate" | "checker_disagreement_rate" | "reader_agreement" | "approval_time_median_s" | "fast_approval_share" | "after_the_fact_errors" | "unreconciled_items" | "proposals" | "applied" | "rejected_by_checks" | "tokens_per_task" | "gpu_seconds_per_task";
    /** Value; None when the denominator is zero. */
    value?: number | null;
    /** Numerator of a rate. */
    numerator?: number | null;
    /** Denominator of a rate. */
    denominator?: number | null;
    /** Data kind; only production may be called accuracy. */
    data_kind: DataKind;
    /** Workbook scope. */
    file_id?: FileId | null;
    /** Task-type scope. */
    task_type?: TaskType | null;
    /** Employee scope. */
    employee_id?: EmployeeId | null;
};

/** Model gateway alias (LiteLLM), by function. */
export type ModelAlias = "fast" | "build" | "deep" | "check" | "vlm" | "embed" | "rerank";

/** One added, removed or changed item between two model versions. */
export type ModelChange = {
    /** Kind of item. */
    entity: "sheet" | "table" | "column" | "key" | "link" | "region" | "rule" | "unresolved" | "defined_name";
    /** What happened. */
    change: "added" | "removed" | "changed";
    /** Item id (slug, rule id or sheet name). */
    id: string;
    /** Table the item belongs to. */
    table_id?: Slug | null;
    /** Changed fields for 'changed'. */
    fields_changed?: string[];
    /** Item before (its JSON), None when added. */
    before?: { [key: string]: unknown } | null;
    /** Item after (its JSON), None when removed. */
    after?: { [key: string]: unknown } | null;
    /** Plain-language summary. */
    summary?: MessageTemplate | null;
};

/** Difference between two model versions of one workbook (W7). */
export type ModelDiff = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Workbook. */
    file_id: FileId;
    /** Older model version. */
    from_model: ModelVersionId;
    /** Newer model version; None for a candidate not yet saved. */
    to_model?: ModelVersionId | null;
    /** File version of the older model. */
    from_file_version: FileVersionId;
    /** File version compared. */
    to_file_version: FileVersionId;
    /** rows_only: only rows added or changed (no new model version); additive: new columns, sheets, rules or links; structural: anything moved, removed or changed. additive and structural raise a drift decision. */
    classification: "rows_only" | "additive" | "structural";
    /** Item changes. */
    changes?: ModelChange[];
    /** Rule support changes. */
    support_changes?: SupportChange[];
    /** Tables whose AI writes are held until the diff is accepted. */
    affected_tables?: Slug[];
};

/** Which model produced something. Pinned so replay can compare like with like. */
export type ModelInfo = {
    /** Gateway alias the call went through. */
    alias: ModelAlias;
    /** Served model name, e.g. GLM-5.3-Flash. */
    model: string;
    /** Model family used for the checker-family rule, e.g. glm, qwen, deepseek, kimi, gemma. */
    family: string;
    /** Hash of the served weights, when known. */
    weights_sha256?: Sha256 | null;
    /** Version tag of the prompt or step definition used. */
    prompt_version?: string | null;
};

/** Identifier of one workbook model version (prefix mv_). */
export type ModelVersionId = string;

/** An exact amount of money in a currency. */
export type Money = {
    /** Amount in the currency's base unit. */
    value: DecimalStr;
    /** ISO 4217 currency. */
    currency: Currency;
};

/** Move a file to another folder of the desk. */
export type MoveOp = {
    /** Operation kind. */
    op: "move";
    /** File. */
    file_id: FileId;
    /** Destination folder. */
    to: FolderPath;
    /** Why, in a sentence. */
    note?: string | null;
};

/** A new password of at least 12 characters. Request bodies only: never in any response, log, event or export. */
export type NewPassword = string;

/** next_items tool input: claim up to limit items for the calling employee. */
export type NextItemsRequest = {
    /** Items to claim. */
    limit?: number;
    /** Only these kinds; empty for any. */
    kinds?: WorkItemKind[];
};

/** A plain number (quantity, rate) field value. */
export type NumberFieldValue = {
    /** Field value kind. */
    kind: "number";
    /** Text as written. */
    raw: string;
    /** Parsed number, or None when unparseable. */
    value?: DecimalStr | null;
    /** Normalisation flags. */
    flags?: Flag[];
};

/** A numeric cell value. */
export type NumberValue = {
    /** Value type. */
    type: "number";
    /** The number, exact, as a decimal string. */
    value: DecimalStr;
};

/** An operation a bot may propose. Not available: inserting or deleting rows mid-sheet, formulas, restructuring, deleting anything. */
export type Op = UpdateRowOp | SetCellOp | AppendRowsOp | AddFileOp | MoveOp | RenameOp | TagOp;

/** Result of resolving operations (X6 resolve): either resolved ops or issues, never both. */
export type OpResolution = {
    /** Resolved operations, when there are no issues. */
    resolved?: ResolvedOp[];
    /** Issues (OpIssue); non-empty means nothing was resolved. */
    issues?: Reason[];
};

/** open_finding tool input. */
export type OpenFindingRequest = {
    /** Title. */
    title: string;
    /** What is wrong and why. */
    detail: string;
    /** Severity. */
    severity: "info" | "low" | "medium" | "high";
    /** Subject. */
    subject: FindingSubject;
    /** Supporting citations. */
    citations?: CitationId[];
    /** Amount at stake. */
    amount?: Money | null;
};

/** A password as typed. Request bodies only: never in any response, log, event or export. */
export type Password = string;

/** Change one's own password (POST /auth/password). Every other session of the user ends. */
export type PasswordChange = {
    /** The current password. */
    current_password: Password;
    /** The new password, at least 12 characters. */
    new_password: NewPassword;
};

/** What the surgical patcher did (X2). */
export type PatchReport = {
    /** Workbook. */
    file_id: FileId;
    /** Hash of the patched copy. */
    output_sha256: Sha256;
    /** Package parts rewritten. */
    parts_changed: string[];
    /** Cells written. */
    cells_written: number;
    /** Rows appended. */
    rows_appended: number;
    /** Table objects whose reference was extended. */
    tables_extended?: string[];
    /** Empty cells styled from the style row of an appended row (not written). */
    cells_styled?: CellRef[];
};

/** Result of preview_change_set: nothing is stored. */
export type PreviewResult = {
    /** Op issues; when non-empty there is no impact report. */
    issues?: Reason[];
    /** Impact report when the ops resolve. */
    impact_report?: ImpactReport | null;
    /** Tier it would get, before the checker. */
    tier_estimate?: Tier | null;
    /** Why. */
    tier_reasons?: Reason[];
};

/** A person or a group, as known to the Desk identity backend. */
export type Principal = {
    /** User or group. */
    kind: PrincipalKind;
    /** Internal subject id (usr_...) for a user; group id (grp_...) for a group. Ids never change; external identities are linked to them. */
    id: PrincipalRef;
    /** Name to show, in any script. */
    display_name?: string | null;
};

/** A single user (internal subject id usr_...) or a group: a local group (grp_...) in the one-package */
export type PrincipalKind = "user" | "group";

/** Internal subject id (usr_...) of a person, or group id (grp_...), as stored by the server; no control characters. External identities (a Keycloak subject, a directory group path) are linked to these ids and never replace them. */
export type PrincipalRef = string;

/** What the AI produced. */
export type ProducedValue = {
    /** Value (text form). */
    value?: string | null;
    /** Model. */
    model?: ModelInfo | null;
    /** Reader. */
    reader?: ReaderInfo | null;
};

/** Post-apply proof (X5 prove): only the planned cells differ. */
export type Proof = {
    /** No violation. */
    ok: boolean;
    /** Violations. */
    violations?: ProofViolation[];
};

/** One proof failure. */
export type ProofViolation = {
    /** Kind. */
    kind: "extra_cell" | "missing_cell" | "formula_changed" | "style_changed" | "part_changed" | "count_changed" | "value_mismatch";
    /** Workbook. */
    file_id: FileId;
    /** Package part, if part-level. */
    part?: string | null;
    /** Cell, if cell-level. */
    address?: CellAddress | null;
    /** Expected (text form). */
    expected?: string | null;
    /** Found (text form). */
    actual?: string | null;
};

/** Result of propose_change_set. */
export type ProposeResult = {
    /** Created change set; validation continues asynchronously. */
    change_set_id: ChangeSetId;
    /** State at return (usually validating). */
    state: ChangeSetState;
    /** Issues found synchronously, if any. */
    issues?: Reason[];
};

/** A value a bot proposes for one column or cell, with its evidence. The resolver parses it per the */
export type ProposedValue = {
    /** The value. Numbers as decimal strings ("1250.75") or integers, dates as ISO (2026-03-01) or as written with the column's calendar, text as it should be stored. null clears an input cell. */
    value: string | number | boolean | null;
    /** The value as it appears in the source, if different. */
    as_written?: string | null;
    /** Evidence; the evidence check rejects a new value without any. */
    evidence?: EvidenceRef[];
};

/** One side of a cross_equality rule: a cell, an aggregate, or keyed column values. */
export type Quantity = CellQuantity | AggregateQuantity | ColumnQuantity;

/** A cell range, whole column or whole row. file_id is absent when clear from context. */
export type RangeAddress = {
    /** Workbook, when not clear from context. */
    file_id?: FileId | null;
    /** Worksheet name as in the workbook. */
    sheet: SheetName;
    /** A1 range, e.g. B2:B1201, C:C or 5:5. */
    range: RangeRef;
};

/** A1 cell or range reference, whole column (A:C) or whole row (3:5). */
export type RangeRef = string;

/** Fraction in [0, 1]. */
export type Ratio = number;

/** Document reader: the PDF text layer, reader A (PaddleOCR-VL), reader B (Qwen-VL), reader C (ABBYY */
export type ReaderEngine = "text_layer" | "paddleocr_vl" | "qwen_vl" | "abbyy" | "tesseract" | "person";

/** Which document reader produced a reading. */
export type ReaderInfo = {
    /** Reader engine. */
    engine: ReaderEngine;
    /** Engine or model version string. */
    version: string;
    /** Independence family; two readers of one family do not count as independent. */
    family: string;
};

/** One reader's reading of one field. */
export type ReaderRead = {
    /** The reader. */
    reader: ReaderInfo;
    /** What the reader read, as written; None if it read nothing. */
    raw?: string | null;
    /** The reading after normalisation. */
    normalized?: string | null;
    /** Whether it agrees with the accepted value; None if no value accepted. */
    agrees?: boolean | null;
};

/** A machine-readable reason with optional location. Also used as the op issue shape (OpIssue). */
export type Reason = {
    /** Reason code. */
    code: ReasonCode;
    /** Short English explanation for logs and bots; the app translates by code. */
    message: string;
    /** Values the message refers to, e.g. threshold and actual. */
    params?: { [key: string]: JsonScalar };
    /** Index of the operation in the change set this concerns, if any. */
    op_index?: number | null;
    /** Index of the row within an append_rows operation, if any. */
    row_offset?: number | null;
    /** Column of the workbook model this concerns, if any. */
    column_id?: Slug | null;
    /** Cell this concerns, if any. */
    address?: CellAddress | null;
    /** Table of the workbook model this concerns, if any. */
    table_id?: Slug | null;
    /** Row (by key) this concerns, if any. */
    row_key?: RowKey | null;
};

/** Machine-readable reason. Used for op issues, check failures, tier reasons, rejections and holds. */
export type ReasonCode = "unknown_file" | "file_not_in_desk" | "base_version_mismatch" | "workbook_not_onboarded" | "workbook_read_only_for_ai" | "model_not_confirmed" | "table_held_for_drift" | "unknown_table" | "unknown_column" | "unknown_key" | "duplicate_key" | "key_columns_missing" | "calculated_column" | "not_input_cell" | "formula_cell" | "merged_non_anchor" | "missing_sheet" | "type_mismatch" | "unparseable_value" | "calendar_mismatch" | "ambiguous_calendar" | "unit_mismatch" | "currency_mismatch" | "digit_set_mismatch" | "required_missing" | "op_not_allowed" | "folder_outside_desk" | "name_conflict" | "file_too_large" | "unsupported_media_type" | "patch_failed" | "proof_extra_cell" | "proof_missing_cell" | "proof_formula_changed" | "proof_style_changed" | "proof_part_changed" | "proof_count_changed" | "proof_value_mismatch" | "confirmed_rule_violated" | "unconfirmed_rule_warning" | "new_error_value" | "formula_replaced" | "uniformity_broken" | "aggregation_not_covering" | "reference_to_empty" | "unresolved_reached" | "engine_disagreement" | "uncomputed_cell" | "recalc_failed" | "linked_file_missing" | "protection_changed" | "new_external_link" | "new_macro" | "new_volatile_function" | "data_leaking_function" | "defined_names_changed" | "missing_evidence" | "citation_not_found" | "citation_value_mismatch" | "evidence_outside_desk" | "checker_disagrees" | "checker_cannot_tell" | "checker_failed" | "above_m1" | "above_m2" | "closed_period" | "bulk_above_n" | "shadow_workbook" | "autonomy_level" | "file_operation" | "file_changed_since_base" | "file_locked" | "file_open_in_editor" | "rebased" | "apply_failed" | "proof_failed_after_apply" | "employee_stopped" | "rate_limited" | "invalid_library_path" | "path_outside_folder" | "folder_access_denied" | "instruction_not_found" | "max_resubmissions" | "superseded" | "cancelled_by_person" | "lookalike_characters" | "digits_as_text" | "model_drift" | "after_the_fact_error" | "unreplayed_change" | "insufficient_evidence" | "not_in_this_edition" | "authentication_failed" | "password_policy" | "range_too_large" | "maintenance_mode" | "impact_limit_exceeded" | "diff_limit_exceeded" | "graph_limit_exceeded" | "recalc_timeout" | "engine_unavailable" | "new_hidden_sheet" | "invalid_rule" | "audit_chain_broken" | "evidence_integrity_failed" | "unsafe_file" | "locked_cell" | "array_formula_range" | "table_structure_cell" | "pivot_table_cell" | "ambiguous_op" | "unsafe_package" | "url_not_allowed" | "model_output_invalid" | "model_unavailable" | "model_context_exceeded" | "model_auth_failed" | "model_error" | "ladder_exhausted" | "checker_same_family" | "pdf_malformed" | "pdf_encrypted" | "pdf_limit_exceeded" | "pdf_timeout";

/** Every value of the columns exists in the target table's key. */
export type ReferentialRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "referential";
    /** Referencing table. */
    table_id: Slug;
    /** Referencing columns. */
    columns: Slug[];
    /** Referenced table and key columns (file_id set when cross-workbook). */
    target: LinkEnd;
    /** Link of the model this rule was derived from. */
    link_id?: Slug | null;
    /** Compare exactly or by folded match key. */
    match?: "exact" | "match_key";
    /** Only rows meeting this condition are tested. */
    where?: Condition | null;
};

/** Rename a file in place. */
export type RenameOp = {
    /** Operation kind. */
    op: "rename";
    /** File. */
    file_id: FileId;
    /** New file name. */
    new_name: FileName;
    /** Why, in a sentence. */
    note?: string | null;
};

/** Columns must be filled, optionally only when a condition holds. */
export type RequiredRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "required";
    /** Table. */
    table_id: Slug;
    /** Required columns. */
    columns: Slug[];
    /** Condition under which they are required, e.g. present(amount). */
    when?: Condition | null;
};

/** One cell of an appended row. */
export type ResolvedCell = {
    /** Cell in the appended row. */
    cell: CellRef;
    /** Model column. */
    column_id: Slug;
    /** Value to write. */
    value: CellValue;
};

/** Server-filled record of a person's instruction cited by a change set. Never accepted from a bot. */
export type ResolvedInstruction = {
    /** Decision it came from. */
    decision_id?: DecisionId | null;
    /** Work item it came from. */
    work_item_id?: WorkItemId | null;
    /** The person, from the stored record. */
    by: Actor;
    /** The instruction as stored, verbatim. */
    quote: string;
    /** When it was given. */
    at: string;
};

/** Cell-level operation consumed by the surgical patcher (X2), produced by the resolver (X6). */
export type ResolvedOp = WriteCellOp | AppendRowOp;

/** Service-only: restore a file to a pre-image (revert). Never accepted from a bot. */
export type RestoreFileOp = {
    /** Operation kind. */
    op: "restore_file";
    /** File. */
    file_id: FileId;
    /** Evidence-store hash of the bytes to restore. */
    pre_image_sha256: Sha256;
    /** Change set being reverted. */
    reverts: ChangeSetId;
};

/** A person's review of a model item. */
export type Review = {
    /** Review state after this review. */
    status: ItemStatus;
    /** Who reviewed; absent while inferred. */
    by?: Actor | null;
    /** When it was reviewed. */
    at?: string | null;
    /** True if the person edited the item before confirming it. */
    edited?: boolean;
    /** Free-text note by the reviewer. */
    note?: string | null;
};

/** A role given to a person or group. */
export type RoleAssignment = {
    /** Role. */
    role: DeskRole;
    /** Person or group. */
    principal: Principal;
};

/** API route template without ids, e.g. /api/v1/desks/{desk_id}/files/{file_id}. */
export type RouteTemplate = string;

/** target column = expression over other columns of the same row, within tolerance. */
export type RowArithmeticRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "row_arithmetic";
    /** Table. */
    table_id: Slug;
    /** Column whose value the expression must equal. */
    target_column: Slug;
    /** Expression over column ids, e.g. qty * unit_price. */
    expression: Expression;
    /** Numeric tolerance. */
    tolerance?: Tolerance;
};

/** Identifies one row of a table: key column id to the key value as written. Values are matched with N3 match keys (Persian/Arabic letters and digit sets folded), stored values are never changed. */
export type RowKey = { [key: string]: string | number };

/** A machine-checkable invariant of a workbook, discriminated by kind. Expressions and conditions use this grammar (no other syntax is accepted; W2 rejects malformed expressions at load): */
export type Rule = RowArithmeticRule | TotalCoverageRule | RunningBalanceRule | CrossEqualityRule | CheckCellRule | FormulaUniformityRule | UniqueRule | SequenceRule | ReferentialRule | DateOrderRule | StatusDomainRule | StatusTransitionRule | UnitConsistencyRule | RequiredRule;

/** Rule identifier (prefix rul_), derived from the rule's content so it survives re-discovery. */
export type RuleId = string;

/** One rule's result in an impact report. */
export type RuleOutcome = {
    /** Rule. */
    rule_id: RuleId;
    /** Rule kind. */
    kind: string;
    /** Rule review state at the time. */
    status: ItemStatus;
    /** Workbooks the rule spans. */
    file_ids: FileId[];
    /** Rule sentence. */
    template: MessageTemplate;
    /** Support before the change. */
    support_before?: Support | null;
    /** Support after the change. */
    support_after: Support;
    /** New violations (newly_violated) or existing ones (pre_existing); empty otherwise. */
    violations?: RuleViolation[];
    /** blocks: confirmed rule newly violated; warns: unconfirmed rule (>= 99% support) newly violated. */
    effect: "blocks" | "warns" | "none";
};

/** Every rule of every affected and linked workbook, split by outcome. */
export type RuleResults = {
    /** Rules that hold before and after. */
    held?: RuleOutcome[];
    /** Rules the change breaks. */
    newly_violated?: RuleOutcome[];
    /** Rules the change repairs. */
    newly_satisfied?: RuleOutcome[];
    /** Violations that existed before and still exist. */
    pre_existing?: RuleOutcome[];
};

/** Where a rule was mined from. */
export type RuleSource = {
    /** Source kind. */
    kind: "formula" | "data_fit" | "version_history" | "link" | "validation_list" | "label" | "person";
    /** Evidence, e.g. the formula or the label text. */
    detail?: string | null;
    /** Formula regions it was derived from. */
    region_ids?: Slug[];
};

/** One place where a rule does not hold. */
export type RuleViolation = {
    /** Table of the row, if row-based. */
    table_id?: Slug | null;
    /** Key of the row, if the table has one. */
    row_key?: RowKey | null;
    /** Sheet row number (1-based), for display and when there is no key. */
    row?: number | null;
    /** Cells involved. */
    cells?: CellAddress[];
    /** Value the rule expects, if it computes one. */
    expected?: CellValue | null;
    /** Value found. */
    actual?: CellValue | null;
    /** Explanation, e.g. the transition that is not allowed. */
    detail?: MessageTemplate | null;
};

/** balance = expression of the previous balance and this row's movements, per partition and order. */
export type RunningBalanceRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "running_balance";
    /** Table. */
    table_id: Slug;
    /** Balance column. */
    balance_column: Slug;
    /** Expression using prev(column), e.g. prev(balance) + debit - credit. */
    expression: Expression;
    /** Columns that separate independent balances, e.g. supplier code. */
    partition_by?: Slug[];
    /** Columns giving row order; empty means sheet order. */
    order_by?: Slug[];
    /** Balance before the first row, if not zero. */
    opening_balance?: DecimalStr | null;
    /** Numeric tolerance. */
    tolerance?: Tolerance;
};

/** Office screen identifier, dotted slug, e.g. decisions.review or library. */
export type ScreenId = string;

/** A pasted or attached screenshot, base64 in the request (at most about 5 MB of image). The server stores */
export type ScreenshotUpload = {
    /** Image type (the server sniffs it again). */
    media_type: "image/png" | "image/jpeg" | "image/webp";
    /** Image bytes, standard base64. */
    data_base64: string;
};

/** One step of the engine self-test. */
export type SelfTestStep = {
    /** Whether it passed. */
    ok: boolean;
    /** What failed. */
    detail?: string | null;
};

/** Values of a column increase in row order, optionally without gaps, optionally with a pattern. */
export type SequenceRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "sequence";
    /** Table. */
    table_id: Slug;
    /** Sequenced column. */
    column_id: Slug;
    /** Required order. */
    order: "increasing" | "strictly_increasing";
    /** Whether numeric gaps are allowed. */
    gaps_allowed?: boolean;
    /** A template with one {n} for the number (PO-{n}), or else a restricted regular expression (literals, '.', \d \w \s, escaped punctuation, simple classes, ? * + {m} {m,n} up to 64, ^ $; no groups, alternation, backreferences or lookaround), matched in linear time; the sequence number is the last run of digits. */
    pattern?: string | null;
    /** Columns separating independent sequences. */
    partition_by?: Slug[];
};

/** Public handle of a sign-in session (prefix ses_), used to list and revoke sessions. Never the session secret: that travels only in the __Host-office_session cookie. */
export type SessionId = string;

/** Set one input cell outside any table (e.g. a parameter cell). */
export type SetCellOp = {
    /** Operation kind. */
    op: "set_cell";
    /** Workbook. */
    file_id: FileId;
    /** Sheet. */
    sheet: SheetName;
    /** Cell; must be an input cell. */
    cell: CellRef;
    /** New value. */
    value: ProposedValue;
    /** Why, in a sentence. */
    note?: string | null;
};

/** Lower-case hex SHA-256 of exact bytes. */
export type Sha256 = string;

/** One compared cell. */
export type ShadowCell = {
    /** Column. */
    column_id: Slug;
    /** Cell the person wrote. */
    address?: CellAddress | null;
    /** AI's proposed value. */
    ai_value?: CellValue | null;
    /** Person's value. */
    human_value?: CellValue | null;
    /** Equal after normalisation. */
    equal: boolean;
};

/** A shadow proposal compared with what a person actually entered (V2). */
export type ShadowComparison = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Id. */
    id: ShadowComparisonId;
    /** Desk. */
    desk_id: DeskId;
    /** Workbook. */
    file_id: FileId;
    /** Task type. */
    task_type: TaskType;
    /** Whether both sides exist for this document and row. */
    match: "matched" | "ai_only" | "human_only";
    /** Shadow change set. */
    change_set_id?: ChangeSetId | null;
    /** Human change. */
    human_change_id?: HumanChangeId | null;
    /** Source document. */
    document_sha256?: Sha256 | null;
    /** Table. */
    table_id?: Slug | null;
    /** Row. */
    row_key?: RowKey | null;
    /** Compared cells. */
    cells?: ShadowCell[];
    /** Cells compared. */
    compared: number;
    /** Cells equal. */
    agreed: number;
    /** From a candidate model running beside the incumbent. */
    candidate?: boolean;
    /** Model of the proposal. */
    model?: ModelInfo | null;
    /** Optional disagreement question. */
    question_decision_id?: DecisionId | null;
    /** Created. */
    created_at: string;
};

/** Shadow comparison identifier (prefix shc_). */
export type ShadowComparisonId = string;

/** Per-sheet counts of the fingerprint. */
export type SheetCounts = {
    /** Sheet. */
    sheet: SheetName;
    /** Non-empty cells. */
    cells: number;
    /** Formula cells. */
    formulas: number;
    /** Cells holding an error value. */
    errors: number;
    /** Merged ranges. */
    merges: number;
    /** Data-validation ranges. */
    validations: number;
    /** Conditional-format ranges. */
    conditional_formats: number;
    /** Table objects. */
    tables: number;
    /** Charts. */
    charts: number;
    /** Pivot tables. */
    pivots: number;
    /** Images. */
    images: number;
    /** Comments and notes. */
    comments: number;
    /** Hyperlinks. */
    hyperlinks: number;
    /** Content hash of this sheet (as Fingerprint.content_sha256). */
    content_sha256?: Sha256 | null;
};

/** Sheets of a workbook version (GET /desks/{desk_id}/files/{file_id}/sheets). */
export type SheetList = {
    /** Version listed (the base version when change_set_id is given). */
    file: FileVersionRef;
    /** Change set whose proposed file is listed, if asked for. */
    change_set_id?: ChangeSetId | null;
    /** Sheets in workbook order. */
    sheets: ViewerSheet[];
};

/** One worksheet. */
export type SheetModel = {
    /** Sheet name as in the workbook. */
    name: SheetName;
    /** 0-based position. */
    index: number;
    /** Visibility. */
    state: "visible" | "hidden" | "very_hidden";
    /** Right-to-left sheet view; the patcher never changes it. */
    rtl: boolean;
    /** Used range, None for an empty sheet. */
    used_range?: RangeRef | null;
    /** Sheet protection on. */
    protected?: boolean;
    /** Tables on this sheet. */
    table_ids?: Slug[];
};

/** Worksheet name exactly as in the workbook (any script, at most 31 characters). */
export type SheetName = string;

/** Model-local identifier: ASCII lower-case slug, stable across model versions while the item is unchanged. */
export type Slug = string;

/** One state change of a change set. */
export type StateTransition = {
    /** State before; None at creation. */
    from_state?: ChangeSetState | null;
    /** State after. */
    to_state: ChangeSetState;
    /** When. */
    at: string;
    /** Who or what. */
    by: Actor;
    /** Why. */
    reasons?: Reason[];
};

/** A status column takes one of a fixed set of values. */
export type StatusDomainRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "status_domain";
    /** Table. */
    table_id: Slug;
    /** Status column. */
    column_id: Slug;
    /** Allowed values as written. */
    values: string[];
    /** Compare exactly or by folded match key. */
    match?: "exact" | "match_key";
};

/** One allowed status change between consecutive versions. */
export type StatusTransition = {
    /** Status before, as written. */
    from_state: string;
    /** Status after, as written. */
    to_state: string;
};

/** A row's status changes only along allowed transitions between workbook versions. */
export type StatusTransitionRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "status_transition";
    /** Table. */
    table_id: Slug;
    /** Status column. */
    column_id: Slug;
    /** Columns identifying the row across versions. */
    key_columns: Slug[];
    /** States in their natural order. */
    states: string[];
    /** Allowed transitions. */
    allowed: StatusTransition[];
    /** Whether staying in the same state is allowed. */
    allow_unchanged?: boolean;
};

/** The object an event is about. */
export type SubjectRef = {
    /** Kind. */
    kind: "change_set" | "decision" | "finding" | "file" | "workbook_model" | "desk" | "employee" | "extraction" | "work_item" | "human_change" | "audit" | "feedback" | "system";
    /** Its id. */
    id: string;
};

/** How often a rule or link holds: rows (or cells) where it held out of those tested. */
export type Support = {
    /** Number of tested rows where it held. */
    held: number;
    /** Number of rows tested. */
    tested: number;
};

/** Change of a rule's support between versions. */
export type SupportChange = {
    /** Rule. */
    rule_id: RuleId;
    /** Support before. */
    before: Support;
    /** Support after. */
    after: Support;
};

/** AI writes to a table are held (model drift not yet accepted). */
export type TableHold = {
    /** Table. */
    table_id: Slug;
    /** Why. */
    reason: Reason;
    /** Drift decision. */
    decision_id?: DecisionId | null;
};

/** One table region on a sheet. */
export type TableModel = {
    /** Table id, stable across versions; what bots use to address the table. */
    id: Slug;
    /** Table name: the Excel table object name, or the sheet name plus position. */
    name: string;
    /** Sheet holding the table. */
    sheet: SheetName;
    /** Whole table range including headers and totals, in the base version. */
    range: RangeRef;
    /** Sheet row numbers of header rows. */
    header_rows: number[];
    /** First data row (sheet row number). */
    first_data_row: number;
    /** Last data row (sheet row number); first_data_row - 1 when empty. */
    last_data_row: number;
    /** Sheet row numbers of totals rows. */
    totals_rows?: number[];
    /** Excel table object (ListObject) name, if the region is one. */
    table_object?: string | null;
    /** Found from a table part or inferred from cells. */
    source: "table_object" | "inferred";
    /** Columns left to right. */
    columns: ColumnModel[];
    /** Keys; at most one primary. */
    keys?: KeyModel[];
    /** Number of data rows. */
    row_count: number;
    /** Model-written name in the users' languages. */
    display_name?: LocalizedText | null;
    /** Discovery confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
};

/** Collaborative tag: 1-64 characters, no control or bidi-control character, Unicode NFC. */
export type Tag = string;

/** Add or remove collaborative tags on a file. */
export type TagOp = {
    /** Operation kind. */
    op: "tag";
    /** File. */
    file_id: FileId;
    /** Tags to add. */
    add?: Tag[];
    /** Tags to remove. */
    remove?: Tag[];
    /** Why, in a sentence. */
    note?: string | null;
};

/** Kind of work, used for autonomy per workbook and task type, e.g. invoice_entry, filing. */
export type TaskType = string;

/** Add the desk's AI team (POST /desks/{desk_id}/team, owner). Idempotent: a rerun changes nothing. */
export type TeamProvisionRequest = {
    /** Roles to create, at most one employee each. */
    roles?: AiRole[];
};

/** Provisioning state of the desk's AI team. */
export type TeamStatus = {
    /** Desk. */
    desk_id: DeskId;
    /** State. */
    state: "queued" | "provisioning" | "ready" | "failed";
    /** The team, once ready. */
    team?: AiTeam | null;
    /** Why it failed. */
    reason?: Reason | null;
    /** Last change. */
    updated_at: string;
};

/** A text field value. */
export type TextFieldValue = {
    /** Field value kind. */
    kind: "text";
    /** The text as written. */
    value: string;
};

/** A text cell value, exactly as stored (digits and letters untouched). */
export type TextValue = {
    /** Value type. */
    type: "text";
    /** The text as stored. */
    value: string;
};

/** Materiality thresholds: M1 (T1 ceiling), M2 (T3 floor), N (bulk cells for T3). */
export type Threshold = {
    /** Scope. */
    scope: ThresholdScope;
    /** Values below M1 may be T1. */
    m1?: DecimalStr | null;
    /** Values at or above M2 are T3. */
    m2?: DecimalStr | null;
    /** Change sets touching more than N cells are T3. */
    bulk_n?: number | null;
    /** Currency of m1 and m2. */
    currency?: Currency | null;
    /** Set by the owner, or derived (M2 = 95th percentile, N = 50). */
    source: "owner" | "derived";
    /** Last change. */
    updated_at: string;
};

/** What a threshold applies to; absent fields widen the scope. */
export type ThresholdScope = {
    /** Workbook. */
    file_id?: FileId | null;
    /** Table. */
    table_id?: Slug | null;
    /** Column. */
    column_id?: Slug | null;
};

/** Risk tier of a change set. T0: applied then sampled; T1: batch review; T2: one approver; */
export type Tier = "T0" | "T1" | "T2" | "T3";

/** Numeric tolerance: a comparison holds when |a - b| <= max(absolute, relative * |b|). */
export type Tolerance = {
    /** Absolute tolerance. */
    absolute?: DecimalStr;
    /** Relative tolerance as a fraction, e.g. 0.0001. */
    relative?: DecimalStr;
};

/** A total cell aggregates a column and its range covers every data row, including appended rows. */
export type TotalCoverageRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "total_coverage";
    /** The total cell. */
    total: CellAddress;
    /** Aggregated table. */
    table_id: Slug;
    /** Aggregated column. */
    column_id: Slug;
    /** Aggregation function. */
    function: "sum" | "sumifs" | "count" | "countifs" | "subtotal" | "average" | "aggregate";
    /** Criteria columns for the IFS forms. */
    criteria_columns?: Slug[];
    /** Numeric tolerance. */
    tolerance?: Tolerance;
};

/** The column combination is unique across rows. */
export type UniqueRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "unique";
    /** Table. */
    table_id: Slug;
    /** Columns that together must be unique. */
    columns: Slug[];
    /** Compare exactly or by folded match key. */
    match?: "exact" | "match_key";
};

/** Columns use one currency or unit, or a selector column says which. */
export type UnitConsistencyRule = {
    /** Rule id, stable while the rule's content is unchanged. */
    id: RuleId;
    /** Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
    file_ids: FileId[];
    /** Review state; only confirmed rules block changes. */
    status: ItemStatus;
    /** Rows where it held out of rows tested, in the model's base version. */
    support: Support;
    /** Places where it does not hold in the base version (at most 200 listed). */
    exceptions?: RuleViolation[];
    /** Total number of exceptions, including those not listed. */
    exception_count?: number;
    /** Where it was mined from. */
    source: RuleSource;
    /** Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
    template: MessageTemplate;
    /** Model-written sentence in the users' languages, display only. */
    text?: LocalizedText | null;
    /** Miner's confidence. */
    confidence?: Ratio;
    /** Latest review. */
    review?: Review | null;
    /** Rule kind. */
    kind: "unit_consistency";
    /** Table. */
    table_id: Slug;
    /** Amount columns. */
    column_ids: Slug[];
    /** Expected currency, if fixed. */
    currency?: Currency | null;
    /** Expected display unit, e.g. rial or toman, if fixed. */
    unit?: string | null;
    /** Column that selects the currency per row, if any. */
    selector_column?: Slug | null;
};

/** Something the model could not resolve. Any change that could reach it goes to T3. */
export type UnresolvedItem = {
    /** Item id. */
    id: Slug;
    /** What could not be resolved. */
    kind: "indirect" | "offset" | "macro" | "addin_function" | "unknown_function" | "missing_linked_file" | "external_data_connection" | "pivot_source" | "circular_reference" | "other";
    /** Where it is. */
    location: RangeAddress;
    /** The formula, if any. */
    formula?: string | null;
    /** Conservative set of ranges it might read. */
    reach?: RangeAddress[];
    /** True when its reach cannot be bounded at all. */
    reaches_everything?: boolean;
    /** Explanation. */
    detail?: string | null;
};

/** An unresolved item the change could reach. */
export type UnresolvedReach = {
    /** The unresolved item. */
    item: UnresolvedItem;
    /** Changed cells that may reach it. */
    reached_from?: CellAddress[];
};

/** Change input columns of one row, addressed by table and key. */
export type UpdateRowOp = {
    /** Operation kind. */
    op: "update_row";
    /** Workbook. */
    file_id: FileId;
    /** Table id from the workbook model. */
    table: Slug;
    /** Key of the row (primary key columns). */
    key: RowKey;
    /** New values by input column id. */
    values: { [key: string]: ProposedValue };
    /** Why, in a sentence. */
    note?: string | null;
};

/** One API request in the usage table: route, person, desk, duration, status. Never a payload. */
export type UsageRecord = {
    /** When. */
    at: string;
    /** HTTP method. */
    method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
    /** Route template (no ids, no query). */
    route: RouteTemplate;
    /** API operation. */
    operation_id?: string | null;
    /** HTTP status. */
    status: number;
    /** Duration in milliseconds. */
    duration_ms: number;
    /** Signed-in person, if any. */
    user_id?: UserId | null;
    /** Desk of the route, if any. */
    desk_id?: DeskId | null;
};

/** A person's account as an instance admin sees it. Never carries a password or a password hash. */
export type User = {
    /** Internal subject id; never changes. */
    id: UserId;
    /** Sign-in name. */
    username: Username;
    /** Name to show, any script. */
    display_name: string;
    /** E-mail address. */
    email?: Email | null;
    /** Preferred language. */
    locale?: Lang;
    /** Instance admin. */
    is_admin?: boolean;
    /** Disabled: cannot sign in, and every session ended when it was disabled. */
    disabled?: boolean;
    /** Must choose a new password at the next sign-in. */
    password_change_required?: boolean;
    /** Groups the user belongs to. */
    groups?: GroupId[];
    /** Linked external identities. */
    external_identities?: ExternalIdentity[];
    /** Created. */
    created_at: string;
    /** Last successful sign-in. */
    last_sign_in_at?: string | null;
};

/** Create an account (POST /admin/users, instance admin). The internal subject id is assigned by the server. */
export type UserCreate = {
    /** Sign-in name; unique (name_conflict otherwise). */
    username: Username;
    /** Name to show, any script. */
    display_name: string;
    /** E-mail address. */
    email?: Email | null;
    /** Preferred language. */
    locale?: Lang;
    /** Instance admin. */
    is_admin?: boolean;
    /** First password, at least 12 characters. */
    initial_password: NewPassword;
    /** Must choose a new password at the first sign-in. */
    password_change_required?: boolean;
    /** Groups to add the user to. */
    groups?: GroupId[];
};

/** A person's internal subject id (prefix usr_). Given at account creation and never changed; external identities (Keycloak, Active Directory) are linked to it later, so approvals and the audit chain never need rewriting. */
export type UserId = string;

/** Change an account (PATCH /admin/users/{sub}, instance admin). Absent fields are unchanged. Disabling ends */
export type UserUpdate = {
    /** Name to show. */
    display_name?: string | null;
    /** E-mail address. */
    email?: Email | null;
    /** Preferred language. */
    locale?: Lang | null;
    /** Instance admin. */
    is_admin?: boolean | null;
    /** Disable or enable the account. */
    disabled?: boolean | null;
    /** Reset the password. */
    new_password?: NewPassword | null;
    /** Require a new password at the next sign-in. */
    password_change_required?: boolean | null;
};

/** Sign-in name: lower-case ASCII letters, digits and . _ @ -, at most 128 characters. */
export type Username = string;

/** Where a cell value came from: cached in the file, or recalculated by an engine. */
export type ValueSource = "cached" | "libreoffice" | "aspose";

/** The checker's verdict on one proposed value. */
export type ValueVerdict = {
    /** Operation. */
    op_index: number;
    /** Row within append_rows. */
    row_offset?: number | null;
    /** Column (None for set_cell). */
    column_id?: Slug | null;
    /** Proposed value (text form). */
    proposed?: string | null;
    /** Verdict. */
    verdict: "agree" | "disagree" | "cannot_tell";
    /** Value the checker derived from the source. */
    checker_value?: string | null;
    /** Short reason. */
    note?: string | null;
};

/** One cell of a viewer window. */
export type ViewerCell = {
    /** Cell. */
    cell: CellRef;
    /** Value (the proposed value when a change set is shown). */
    value: CellValue;
    /** The value formatted with its number format, as the server renders it. */
    text?: string | null;
    /** Formula (A1, leading '='), if any. */
    formula?: string | null;
    /** Number format code. */
    number_format?: string | null;
    /** Style, when not default. */
    style?: CellStyle | null;
    /** Merged range anchored at this cell (on the anchor only). */
    merge?: RangeRef | null;
    /** With a change set: written by it, in an appended row, or a formula whose value moved. */
    change?: "direct" | "added" | "dependent" | null;
    /** With a change set: the value in the base version. */
    before?: CellValue | null;
};

/** One sheet of a workbook as the viewer lists it. */
export type ViewerSheet = {
    /** 0-based position in the workbook; the viewer addresses sheets by index. */
    index: number;
    /** Sheet name as in the workbook. */
    name: SheetName;
    /** Sheet kind. */
    kind?: "worksheet" | "chartsheet" | "dialogsheet" | "macrosheet";
    /** Visibility. */
    visibility?: "visible" | "hidden" | "very_hidden";
    /** Right-to-left sheet. */
    rtl?: boolean;
    /** Range holding content; None for an empty sheet. */
    used_range?: RangeRef | null;
    /** Last used row (0 when empty). */
    max_row: number;
    /** Last used column number (0 when empty). */
    max_column: number;
    /** Frozen rows. */
    frozen_rows?: number;
    /** Frozen columns. */
    frozen_columns?: number;
    /** Content on this sheet the viewer does not draw; the app says so and offers Download. */
    not_shown?: ("chart" | "pivot_table" | "image" | "shape" | "comment" | "sparkline" | "form_control" | "conditional_format")[];
};

/** A unit of work for an AI employee, pulled with next_items. */
export type WorkItem = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Item id. */
    id: WorkItemId;
    /** Desk. */
    desk_id: DeskId;
    /** Kind. */
    kind: WorkItemKind;
    /** Status. */
    status: "queued" | "claimed" | "done" | "skipped" | "needs_person";
    /** 0 (highest) to 9. */
    priority: number;
    /** Role expected to handle it. */
    role?: AiRole | null;
    /** Title. */
    title: MessageTemplate;
    /** Instructions for the bot (English). */
    instructions?: string | null;
    /** Referenced objects. */
    refs?: WorkRefs;
    /** Claiming employee. */
    claimed_by?: EmployeeId | null;
    /** Claim expiry; then the item returns to the queue. */
    claim_expires_at?: string | null;
    /** Created. */
    created_at: string;
    /** The person's request as written (any language), for person_request items. */
    request?: string | null;
    /** The person who asked, filled by the server from the session (person_request items). Barred from approving change sets that cite this item (separation of duties). */
    requested_by?: Actor | null;
};

/** Work item identifier (prefix itm_). */
export type WorkItemId = string;

/** Kind of work item. person_request: a person asked the desk (POST requests). */
export type WorkItemKind = "document_received" | "extraction_ready" | "entry_needed" | "change_set_rejected" | "decision_returned" | "finding_to_investigate" | "reconciliation_leftover" | "question_answered" | "report_due" | "other" | "person_request";

/** Claimed items. */
export type WorkItemList = {
    /** Items, highest priority first. */
    items: WorkItem[];
};

/** Objects a work item or question refers to. */
export type WorkRefs = {
    /** File. */
    file_id?: FileId | null;
    /** Document. */
    document_sha256?: Sha256 | null;
    /** Extraction. */
    extraction_id?: ExtractionId | null;
    /** Change set. */
    change_set_id?: ChangeSetId | null;
    /** Finding. */
    finding_id?: FindingId | null;
    /** Decision. */
    decision_id?: DecisionId | null;
};

/** The value is copied from another workbook cell. The server resolves the version's hash, name and path. */
export type WorkbookEvidence = {
    /** Evidence kind. */
    kind: "workbook";
    /** Source workbook. */
    file_id: FileId;
    /** Source workbook version (from checkout or file_info). */
    version_id: FileVersionId;
    /** Source sheet. */
    sheet: SheetName;
    /** Source cell. */
    cell: CellRef;
};

/** The discovered and confirmed definition of one workbook version: tables, columns, keys, links, */
export type WorkbookModel = {
    /** Contract schema version of this document. */
    schema_version?: 1;
    /** Model version id. */
    id: ModelVersionId;
    /** 1 for the first model of the file, then increasing. */
    version_number: number;
    /** Model version this one replaces. */
    previous_id?: ModelVersionId | null;
    /** Desk. */
    desk_id: DeskId;
    /** Workbook version the model describes. */
    file: FileVersionRef;
    /** draft: awaiting the owner's confirmation; confirmed: in force; superseded: replaced by a newer version. */
    status: "draft" | "confirmed" | "superseded";
    /** When it was saved. */
    created_at: string;
    /** Discovery run. */
    discovery: DiscoveryInfo;
    /** Worksheets. */
    sheets: SheetModel[];
    /** Tables. */
    tables?: TableModel[];
    /** Links between tables and workbooks. */
    links?: Link[];
    /** Defined names. */
    defined_names?: DefinedName[];
    /** Formula dependency graph summary. */
    dependency_summary: DependencySummary;
    /** Rules. */
    rules?: Rule[];
    /** Unresolved items. */
    unresolved?: UnresolvedItem[];
    /** Engine self-test; None before it ran. */
    self_test?: EngineSelfTest | null;
    /** Whether AI may propose writes. */
    ai_access: AiAccess;
    /** Browser-editor compatibility note. */
    compatibility?: CompatibilityNote | null;
    /** Fingerprint of the described version. */
    fingerprint: Fingerprint;
};

/** Onboarding and model state of a workbook. */
export type WorkbookStatus = {
    /** Workbook. */
    file_id: FileId;
    /** File name. */
    name: FileName;
    /** Onboarding state. */
    onboarding: "not_onboarded" | "queued" | "discovering" | "awaiting_confirmation" | "active" | "read_only_for_ai" | "failed";
    /** Discovery progress. */
    progress?: Ratio | null;
    /** Model in force. */
    model_version_id?: ModelVersionId | null;
    /** Model awaiting confirmation. */
    draft_model_version_id?: ModelVersionId | null;
    /** AI access. */
    ai_access?: AiAccess | null;
    /** Held tables. */
    holds?: TableHold[];
    /** Autonomy per task type. */
    autonomy?: AutonomyEntry[];
    /** Linked workbooks. */
    linked_file_ids?: FileId[];
    /** Onboarding error. */
    error?: string | null;
};

/** Patcher input: write one input cell. */
export type WriteCellOp = {
    /** Resolved op kind. */
    kind: "write_cell";
    /** Workbook. */
    file_id: FileId;
    /** Sheet. */
    sheet: SheetName;
    /** Cell. */
    cell: CellRef;
    /** Value to write. */
    value: CellValue;
    /** Source operation index in the change set. */
    op_index: number;
    /** Table, if any. */
    table_id?: Slug | null;
    /** Column, if any. */
    column_id?: Slug | null;
    /** Row key, if any. */
    row_key?: RowKey | null;
};

/** Every Desk API operation: method and path as the Desk API serves them (the browser prefixes /office). */
export const operations = {
  actOnDecision: { method: "POST", path: "/api/v1/desks/{desk_id}/decisions/{decision_id}/actions" },
  attachFolder: { method: "POST", path: "/api/v1/desks/{desk_id}/folders" },
  changePassword: { method: "POST", path: "/api/v1/auth/password" },
  createDesk: { method: "POST", path: "/api/v1/desks" },
  createFeedback: { method: "POST", path: "/api/v1/feedback" },
  createFolder: { method: "POST", path: "/api/v1/desks/{desk_id}/library/folders" },
  createGroup: { method: "POST", path: "/api/v1/admin/groups" },
  createRequest: { method: "POST", path: "/api/v1/desks/{desk_id}/requests" },
  createUser: { method: "POST", path: "/api/v1/admin/users" },
  detachFolder: { method: "DELETE", path: "/api/v1/desks/{desk_id}/folders/{folder_id}" },
  exportFeedback: { method: "GET", path: "/api/v1/admin/feedback/export" },
  getAdminHealth: { method: "GET", path: "/api/v1/admin/health" },
  getBusy: { method: "GET", path: "/api/v1/admin/busy" },
  getCells: { method: "GET", path: "/api/v1/desks/{desk_id}/files/{file_id}/sheets/{index}/cells" },
  getChangeSet: { method: "GET", path: "/api/v1/desks/{desk_id}/change-sets/{change_set_id}" },
  getCitation: { method: "GET", path: "/api/v1/desks/{desk_id}/citations/{citation_id}" },
  getCitationCrop: { method: "GET", path: "/api/v1/desks/{desk_id}/citations/{citation_id}/crop" },
  getDecision: { method: "GET", path: "/api/v1/desks/{desk_id}/decisions/{decision_id}" },
  getDependents: { method: "GET", path: "/api/v1/desks/{desk_id}/workbooks/{file_id}/dependents" },
  getDesk: { method: "GET", path: "/api/v1/desks/{desk_id}" },
  getDeskMetrics: { method: "GET", path: "/api/v1/desks/{desk_id}/metrics" },
  getExtraction: { method: "GET", path: "/api/v1/desks/{desk_id}/extractions/{extraction_id}" },
  getFile: { method: "GET", path: "/api/v1/desks/{desk_id}/files/{file_id}" },
  getFileContent: { method: "GET", path: "/api/v1/desks/{desk_id}/files/{file_id}/content" },
  getFileTimeline: { method: "GET", path: "/api/v1/desks/{desk_id}/files/{file_id}/timeline" },
  getFinding: { method: "GET", path: "/api/v1/desks/{desk_id}/findings/{finding_id}" },
  getHealth: { method: "GET", path: "/api/v1/health" },
  getHumanChange: { method: "GET", path: "/api/v1/desks/{desk_id}/human-changes/{human_change_id}" },
  getImpactReport: { method: "GET", path: "/api/v1/desks/{desk_id}/change-sets/{change_set_id}/impact" },
  getMe: { method: "GET", path: "/api/v1/me" },
  getModelDiff: { method: "GET", path: "/api/v1/desks/{desk_id}/workbooks/{file_id}/model-diff" },
  getPageImage: { method: "GET", path: "/api/v1/desks/{desk_id}/documents/{sha256}/pages/{page}" },
  getWorkbookModel: { method: "GET", path: "/api/v1/desks/{desk_id}/workbooks/{file_id}/model" },
  listChangeSets: { method: "GET", path: "/api/v1/desks/{desk_id}/change-sets" },
  listCheckResults: { method: "GET", path: "/api/v1/desks/{desk_id}/change-sets/{change_set_id}/checks" },
  listClientErrors: { method: "GET", path: "/api/v1/admin/errors" },
  listDecisions: { method: "GET", path: "/api/v1/desks/{desk_id}/decisions" },
  listDesks: { method: "GET", path: "/api/v1/desks" },
  listEvents: { method: "GET", path: "/api/v1/desks/{desk_id}/events" },
  listFeedback: { method: "GET", path: "/api/v1/admin/feedback" },
  listFileVersions: { method: "GET", path: "/api/v1/desks/{desk_id}/files/{file_id}/versions" },
  listFindings: { method: "GET", path: "/api/v1/desks/{desk_id}/findings" },
  listGroups: { method: "GET", path: "/api/v1/admin/groups" },
  listLibrary: { method: "GET", path: "/api/v1/desks/{desk_id}/library" },
  listSessions: { method: "GET", path: "/api/v1/auth/sessions" },
  listShadowComparisons: { method: "GET", path: "/api/v1/desks/{desk_id}/shadow-comparisons" },
  listSheets: { method: "GET", path: "/api/v1/desks/{desk_id}/files/{file_id}/sheets" },
  listStaff: { method: "GET", path: "/api/v1/desks/{desk_id}/staff" },
  listUsage: { method: "GET", path: "/api/v1/admin/usage" },
  listUsers: { method: "GET", path: "/api/v1/admin/users" },
  listWorkItems: { method: "GET", path: "/api/v1/desks/{desk_id}/work-items" },
  listWorkbooks: { method: "GET", path: "/api/v1/desks/{desk_id}/workbooks" },
  login: { method: "POST", path: "/api/v1/auth/login" },
  logout: { method: "POST", path: "/api/v1/auth/logout" },
  onboardWorkbook: { method: "POST", path: "/api/v1/desks/{desk_id}/workbooks/{file_id}/onboard" },
  provisionTeam: { method: "POST", path: "/api/v1/desks/{desk_id}/team" },
  reportClientError: { method: "POST", path: "/api/v1/client-errors" },
  resumeEmployee: { method: "POST", path: "/api/v1/desks/{desk_id}/staff/{employee_id}/resume" },
  revertChangeSet: { method: "POST", path: "/api/v1/desks/{desk_id}/change-sets/{change_set_id}/revert" },
  reviewModel: { method: "POST", path: "/api/v1/desks/{desk_id}/workbooks/{file_id}/model/{model_version_id}/review" },
  revokeSession: { method: "DELETE", path: "/api/v1/auth/sessions/{session_id}" },
  ruleOnFinding: { method: "POST", path: "/api/v1/desks/{desk_id}/findings/{finding_id}/ruling" },
  searchDirectory: { method: "GET", path: "/api/v1/directory" },
  setAutonomy: { method: "PUT", path: "/api/v1/desks/{desk_id}/workbooks/{file_id}/autonomy" },
  setDeskRoles: { method: "PUT", path: "/api/v1/desks/{desk_id}/roles" },
  setGroupMembers: { method: "PUT", path: "/api/v1/admin/groups/{group_id}/members" },
  setMaintenance: { method: "POST", path: "/api/v1/admin/maintenance" },
  setThresholds: { method: "PUT", path: "/api/v1/desks/{desk_id}/thresholds" },
  stopEmployee: { method: "POST", path: "/api/v1/desks/{desk_id}/staff/{employee_id}/stop" },
  streamEvents: { method: "GET", path: "/api/v1/desks/{desk_id}/events/stream" },
  updateDesk: { method: "PATCH", path: "/api/v1/desks/{desk_id}" },
  updateFeedback: { method: "PATCH", path: "/api/v1/admin/feedback/{feedback_id}" },
  updateUser: { method: "PATCH", path: "/api/v1/admin/users/{sub}" },
  uploadFile: { method: "POST", path: "/api/v1/desks/{desk_id}/library/upload" },
  verifyAudit: { method: "GET", path: "/api/v1/desks/{desk_id}/audit/verify" },
} as const;

export type OperationId = keyof typeof operations;

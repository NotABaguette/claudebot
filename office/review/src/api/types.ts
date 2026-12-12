/* eslint-disable */
// GENERATED from office/contracts/openapi.yaml by scripts/gen-types.mjs. Do not edit.
// Change the contract in office/desk/desk/types.py (see office/contracts/CHANGES.md), then
// run `uv run python -m desk.contractgen` in office/desk and `npm run gen:types` here.

export interface paths {
    "/api/v1/health": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Service health */
        get: operations["getHealth"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/me": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** The signed-in user and their desks */
        get: operations["getMe"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Desks the user belongs to (all desks for IT) */
        get: operations["listDesks"];
        put?: never;
        /**
         * Create a desk (self-service)
         * @description Folder attach authorisation: the path is a LibraryPath relative to the calling user's Nextcloud root. Before attaching, the server canonicalises it and verifies, AS THE CALLING USER (with the user's own delegated token, never a service or read account), that the user has at least read access to that folder in Nextcloud. Otherwise it answers 422 with reason folder_access_denied (the same answer for a folder that does not exist, so existence is not disclosed). Only then are the desk's service accounts granted access.
         */
        post: operations["createDesk"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** A desk */
        get: operations["getDesk"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        /** Change name, settings or quotas */
        patch: operations["updateDesk"];
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/roles": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /** Replace roles (owners only) */
        put: operations["setDeskRoles"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/folders": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Attach a folder
         * @description Folder attach authorisation: the path is a LibraryPath relative to the calling user's Nextcloud root. Before attaching, the server canonicalises it and verifies, AS THE CALLING USER (with the user's own delegated token, never a service or read account), that the user has at least read access to that folder in Nextcloud. Otherwise it answers 422 with reason folder_access_denied (the same answer for a folder that does not exist, so existence is not disclosed). Only then are the desk's service accounts granted access.
         */
        post: operations["attachFolder"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/folders/{folder_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        post?: never;
        /** Detach a folder (files are untouched) */
        delete: operations["detachFolder"];
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/thresholds": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /** Replace owner-set thresholds */
        put: operations["setThresholds"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/staff": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** AI employees and their state */
        get: operations["listStaff"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/staff/{employee_id}/stop": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Stop an AI employee (blocks its proposals) */
        post: operations["stopEmployee"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/staff/{employee_id}/resume": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Resume an AI employee */
        post: operations["resumeEmployee"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/library": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** List attached folders or a folder */
        get: operations["listLibrary"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/files/{file_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** File details */
        get: operations["getFile"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/files/{file_id}/timeline": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Versions, human changes, applied change sets and reverts of a file */
        get: operations["getFileTimeline"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/human-changes/{human_change_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** A person's write to a workbook */
        get: operations["getHumanChange"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/workbooks": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Workbooks and their onboarding state */
        get: operations["listWorkbooks"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/workbooks/{file_id}/onboard": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Start onboarding (progress arrives on the event stream) */
        post: operations["onboardWorkbook"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/workbooks/{file_id}/model": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** The model in force, or a given model version */
        get: operations["getWorkbookModel"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/workbooks/{file_id}/model/{model_version_id}/review": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Confirm, reject, waive or edit model items; accept a model version */
        post: operations["reviewModel"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/workbooks/{file_id}/model-diff": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Difference between two model versions */
        get: operations["getModelDiff"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/workbooks/{file_id}/dependents": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Precedents and transitive dependents of a cell, across sheets and workbooks */
        get: operations["getDependents"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/workbooks/{file_id}/autonomy": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        /** Set the autonomy level for a task type (owner; promotion needs evidence) */
        put: operations["setAutonomy"];
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/shadow-comparisons": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Shadow comparisons */
        get: operations["listShadowComparisons"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/change-sets": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Change sets */
        get: operations["listChangeSets"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/change-sets/{change_set_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** A change set */
        get: operations["getChangeSet"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/change-sets/{change_set_id}/impact": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Latest impact report of a change set */
        get: operations["getImpactReport"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/change-sets/{change_set_id}/checks": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Validation step results */
        get: operations["listCheckResults"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/change-sets/{change_set_id}/revert": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Create a revert change set (it is approved like any other) */
        post: operations["revertChangeSet"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/decisions": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Decisions; 'waiting for you' with mine=true */
        get: operations["listDecisions"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/decisions/{decision_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** A decision */
        get: operations["getDecision"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/decisions/{decision_id}/actions": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /**
         * Approve, reject, partially approve, resolve, delegate or cancel
         * @description The server enforces: the approver is neither the maker nor the on-behalf-of person; T3 needs two approvers and the typed key figure; a partial approval narrows the change set and re-validates it.
         */
        post: operations["actOnDecision"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/findings": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Findings */
        get: operations["listFindings"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/findings/{finding_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** A finding */
        get: operations["getFinding"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/findings/{finding_id}/ruling": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        get?: never;
        put?: never;
        /** Rule on a finding */
        post: operations["ruleOnFinding"];
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/extractions/{extraction_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** An extraction */
        get: operations["getExtraction"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/citations/{citation_id}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** A citation */
        get: operations["getCitation"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/citations/{citation_id}/crop": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Cropped page region of a citation */
        get: operations["getCitationCrop"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/documents/{sha256}/pages/{page}": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** A rendered page image */
        get: operations["getPageImage"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/events": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Events after a sequence number */
        get: operations["listEvents"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/events/stream": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Live server-sent events; each SSE 'id' is the event seq and 'data' one Event as JSON */
        get: operations["streamEvents"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
    "/api/v1/desks/{desk_id}/metrics": {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        /** Programme metrics */
        get: operations["getDeskMetrics"];
        put?: never;
        post?: never;
        delete?: never;
        options?: never;
        head?: never;
        patch?: never;
        trace?: never;
    };
}
export type webhooks = Record<string, never>;
export interface components {
    schemas: {
        /**
         * Actor
         * @description Who performed an action.
         */
        Actor: {
            /** @description Person, AI employee or the service. */
            kind: components["schemas"]["ActorKind"];
            /** @description Keycloak subject id (person), employee id emp_... (AI employee) or component name (service). Always filled by the server from the authenticated caller or the stored record, never from bot input. */
            id: components["schemas"]["PrincipalRef"];
            /**
             * @description Name to show, in any script.
             * @default null
             */
            display_name?: string | null;
        };
        /**
         * ActorKind
         * @description Who did something: a person, an AI employee, or the Desk service itself.
         * @enum {string}
         */
        ActorKind: "person" | "ai_employee" | "service";
        /**
         * AddFileOp
         * @description Add a new file (reports are new files; existing files are never overwritten by this op).
         */
        AddFileOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "add_file";
            /** @description Destination folder. */
            folder: components["schemas"]["FolderPath"];
            /** @description File name. */
            name: components["schemas"]["FileName"];
            /** @description Content. */
            content: components["schemas"]["FileContent"];
            /**
             * @description Why, in a sentence.
             * @default null
             */
            note?: string | null;
        };
        /**
         * AggregateQuantity
         * @description An aggregate of a column, optionally grouped by a column.
         */
        AggregateQuantity: {
            /**
             * @description Quantity kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "aggregate";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Aggregated column. */
            column_id: components["schemas"]["Slug"];
            /**
             * @description Aggregation.
             * @enum {string}
             */
            function: "sum" | "count" | "min" | "max";
            /**
             * @description Grouping column; groups are matched to the other side's key.
             * @default null
             */
            group_by?: components["schemas"]["Slug"] | null;
            /**
             * @description Row filter.
             * @default null
             */
            where?: components["schemas"]["Condition"] | null;
        };
        /**
         * AiAccess
         * @description Whether AI employees may propose writes to this workbook.
         */
        AiAccess: {
            /**
             * @description read_only blocks every change set on the workbook.
             * @enum {string}
             */
            level: "read_write" | "read_only";
            /** @description Why read-only. */
            reasons?: components["schemas"]["Reason"][];
        };
        /**
         * AiEmployee
         * @description An AI employee of a desk (a Forge bot).
         */
        AiEmployee: {
            /** @description Employee id. */
            id: components["schemas"]["EmployeeId"];
            /** @description Role. */
            role: components["schemas"]["AiRole"];
            /** @description Name shown to people. */
            display_name: string;
            /**
             * @description Bot id in Forge.
             * @default null
             */
            forge_bot_id?: string | null;
            /** @description Default model tier. */
            model_alias: components["schemas"]["ModelAlias"];
            /**
             * @description Per-employee stop flag; blocks proposals.
             * @default false
             */
            stopped?: boolean;
            /**
             * @description Why stopped.
             * @default null
             */
            stopped_reason?: string | null;
        };
        /**
         * AiEmployeePage
         * @description AI employees of a desk.
         */
        AiEmployeePage: {
            /** @description Items. */
            items: components["schemas"]["AiEmployee"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * AiRole
         * @description Role of an AI employee in a desk team.
         * @enum {string}
         */
        AiRole: "desk_manager" | "intake_clerk" | "bookkeeper" | "reconciler" | "archivist";
        /**
         * AiTeam
         * @description The desk's AI team in Forge.
         */
        AiTeam: {
            /** @description Forge instance hosting it. */
            forge_instance_id: components["schemas"]["ForgeInstanceId"];
            /** @description Team id in Forge. */
            forge_team_id: string;
            /**
             * @description Forge trigger receiving batched events.
             * @default null
             */
            trigger_id?: string | null;
            /** @description Employees (at most five). */
            employees: components["schemas"]["AiEmployee"][];
        };
        /**
         * Amount
         * @description A parsed amount (N1 parse_amount). raw is always kept; value is None when parsing failed.
         */
        Amount: {
            /** @description The text exactly as written, any script. */
            raw: string;
            /**
             * @description Parsed value in the currency's base unit after unit and multiplier were applied (Toman amounts become Rial x10). None when it could not be parsed; flags say why.
             * @default null
             */
            value?: components["schemas"]["DecimalStr"] | null;
            /**
             * @description Currency, if known.
             * @default null
             */
            currency?: components["schemas"]["Currency"] | null;
            /**
             * @description Unit as written or detected, e.g. toman, rial, ریال, درهم.
             * @default null
             */
            unit?: string | null;
            /**
             * @description Header multiplier applied (e.g. 1000 for 'in thousands').
             * @default 1
             */
            multiplier?: components["schemas"]["DecimalStr"];
            /** @description Normalisation flags raised while parsing. */
            flags?: components["schemas"]["Flag"][];
        };
        /**
         * AmountFieldValue
         * @description An amount field value.
         */
        AmountFieldValue: {
            /**
             * @description Field value kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "amount";
            /** @description Parsed amount. */
            amount: components["schemas"]["Amount"];
        };
        /**
         * ApiError
         * @description Error body of every non-2xx API response.
         */
        ApiError: {
            /** @description Error code, e.g. not_found, invalid_request, conflict, forbidden. */
            code: string;
            /** @description English message. */
            message: string;
            /** @description Machine-readable details. */
            reasons?: components["schemas"]["Reason"][];
            /**
             * @description Request id for support.
             * @default null
             */
            request_id?: string | null;
        };
        /**
         * AppendRowOp
         * @description Patcher input: append one row at a sheet row index, copying styles and filling formulas down.
         */
        AppendRowOp: {
            /**
             * @description Resolved op kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "append_row";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /**
             * @description Excel table object to extend, if any.
             * @default null
             */
            table_object?: string | null;
            /** @description Sheet row number of the new row. */
            row: number;
            /** @description Row whose styles the new row copies. */
            style_from_row: number;
            /** @description Input cells of the row. */
            cells: components["schemas"]["ResolvedCell"][];
            /** @description Cells of calculated columns to fill down in relative form. */
            formula_cells?: components["schemas"]["CellRef"][];
            /** @description Source operation index. */
            op_index: number;
            /** @description Index of the row within the append_rows operation. */
            row_offset: number;
        };
        /**
         * AppendRowsOp
         * @description Append rows to a table; the engine extends it and fills calculated columns down.
         */
        AppendRowsOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "append_rows";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Table id from the workbook model. */
            table: components["schemas"]["Slug"];
            /** @description Rows, each by input column id. */
            rows: {
                [key: string]: components["schemas"]["ProposedValue"];
            }[];
            /**
             * @description Why, in a sentence.
             * @default null
             */
            note?: string | null;
        };
        /**
         * AppliedFile
         * @description Result of applying to one file.
         */
        AppliedFile: {
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /** @description Version written. */
            new_version: components["schemas"]["FileVersionRef"];
            /** @description Evidence-store hash of the bytes before. */
            pre_image_sha256: components["schemas"]["Sha256"];
            /** @description Post-apply proof passed. */
            proof_ok: boolean;
        };
        /**
         * Approval
         * @description One person's action on an approval decision.
         */
        Approval: {
            /** @description Approver (a user). */
            by: components["schemas"]["Principal"];
            /**
             * Format: date-time
             * @description When.
             */
            at: string;
            /**
             * @description partial: some cells rejected; the set narrows and re-validates.
             * @enum {string}
             */
            verdict: "approve" | "reject" | "partial";
            /**
             * @description Typed figure matched (T3).
             * @default null
             */
            typed_figure_ok?: boolean | null;
            /** @description Per-cell verdicts. */
            cell_verdicts?: components["schemas"]["CellVerdict"][];
            /**
             * @description Comment.
             * @default null
             */
            comment?: string | null;
            /**
             * @description Approver who delegated to this one.
             * @default null
             */
            delegated_from?: components["schemas"]["Principal"] | null;
            /**
             * @description Recorded under single-approver mode.
             * @default false
             */
            single_approver_mode?: boolean;
        };
        /**
         * ApprovalPolicy
         * @description Who must approve (DK1 approval_policy).
         */
        ApprovalPolicy: {
            /** @description Distinct approvals needed (2 for T3, 1 in single-approver mode). */
            approvals_required: number;
            /**
             * @description One approval must come from a second approver.
             * @default false
             */
            second_approver_required?: boolean;
            /**
             * @description Approver must type the key figure.
             * @default false
             */
            requires_typed_figure?: boolean;
            /**
             * @description Key figure spec.
             * @default null
             */
            key_figure?: components["schemas"]["KeyFigure"] | null;
            /** @description Who may approve. */
            eligible?: components["schemas"]["Principal"][];
            /** @description Never eligible: maker's principal and on-behalf-of user. */
            excluded_user_ids?: string[];
            /**
             * @description Desk runs in single-approver mode.
             * @default false
             */
            single_approver_mode?: boolean;
        };
        /**
         * AskHumanRequest
         * @description ask_human tool input: raises a question decision.
         */
        AskHumanRequest: {
            /** @description The question, in the desk's language if known. */
            question: string;
            /** @description Up to six suggested answers. */
            options?: string[];
            /** @description Context. */
            refs?: components["schemas"]["WorkRefs"];
            /**
             * @description Item being worked on.
             * @default null
             */
            work_item_id?: components["schemas"]["WorkItemId"] | null;
            /**
             * @description Urgency.
             * @default normal
             * @enum {string}
             */
            urgency?: "normal" | "high";
        };
        /**
         * AskHumanResult
         * @description ask_human tool output.
         */
        AskHumanResult: {
            /** @description The question decision; the answer comes back as a work item. */
            decision_id: components["schemas"]["DecisionId"];
        };
        /**
         * AttachFolderRequest
         * @description Attach a folder to the desk.
         */
        AttachFolderRequest: {
            /** @description Folder to attach, relative to the calling user's Nextcloud root. The server checks the caller can read it, as that user (never as a service account), before attaching; otherwise folder_access_denied. */
            path: components["schemas"]["LibraryPath"];
            /**
             * @description Create the standard layout in it.
             * @default false
             */
            create_layout?: boolean;
        };
        /**
         * AuditEntry
         * @description One row of the hash-linked audit chain (S3).
         */
        AuditEntry: {
            /** @description Chain sequence, from 1. */
            seq: number;
            /** @description Hash of the previous entry (64 zeros for the first). */
            prev_hash: components["schemas"]["Sha256"];
            /** @description sha256(prev_hash || canonical JSON of event). */
            hash: components["schemas"]["Sha256"];
            /** @description The event. */
            event: components["schemas"]["Event"];
        };
        /**
         * AutonomyChange
         * @description Owner sets an autonomy level (promotion needs the evidence).
         */
        AutonomyChange: {
            /** @description Task type. */
            task_type: components["schemas"]["TaskType"];
            /** @description Level. */
            level: components["schemas"]["AutonomyLevel"];
        };
        /**
         * AutonomyEntry
         * @description Autonomy level of one workbook and task type.
         */
        AutonomyEntry: {
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Task type. */
            task_type: components["schemas"]["TaskType"];
            /** @description Level. */
            level: components["schemas"]["AutonomyLevel"];
            /**
             * Format: date-time
             * @description Since when.
             */
            since: string;
            /** @description Owner (promotion) or service (default, demotion). */
            set_by: components["schemas"]["Actor"];
            /**
             * @description Evidence at the last change.
             * @default null
             */
            evidence?: components["schemas"]["AutonomyEvidence"] | null;
            /**
             * @description Reason for a demotion.
             * @default null
             */
            reason?: components["schemas"]["Reason"] | null;
        };
        /**
         * AutonomyEvidence
         * @description Measured evidence for an autonomy level (production data only).
         */
        AutonomyEvidence: {
            /** @description Shadow items compared. */
            shadow_items: number;
            /**
             * @description Share of values equal to what people entered.
             * @default null
             */
            shadow_agreement?: components["schemas"]["Ratio"] | null;
            /** @description Approved values observed. */
            approved_values: number;
            /**
             * @description Share of approved values never corrected.
             * @default null
             */
            unchanged_ratio?: components["schemas"]["Ratio"] | null;
            /** @description Weeks without an after-the-fact error above materiality. */
            weeks_without_error: number;
            /**
             * @description Desk canary catch rate.
             * @default null
             */
            canary_catch?: components["schemas"]["Ratio"] | null;
            /**
             * @description Workbook mutation catch rate.
             * @default null
             */
            mutation_catch?: components["schemas"]["Ratio"] | null;
            /**
             * Format: date-time
             * @description When measured.
             */
            measured_at: string;
        };
        /**
         * AutonomyLevel
         * @description Autonomy ladder per workbook and task type (DESIGN section 5).
         * @enum {string}
         */
        AutonomyLevel: "shadow" | "assisted" | "batch" | "auto";
        /**
         * BaseFile
         * @description A file and the version a draft is based on.
         */
        BaseFile: {
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /** @description Version the bot read (from checkout or file_info). */
            base_version_id: components["schemas"]["FileVersionId"];
        };
        /**
         * BoolValue
         * @description A boolean cell value.
         */
        BoolValue: {
            /**
             * @description Value type. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            type: "bool";
            /** @description The boolean. */
            value: boolean;
        };
        /**
         * Box
         * @description A rectangle on a page in normalised coordinates: fractions of page width and height, origin at the
         *     top-left of the page as displayed (after the page's rotation).
         */
        Box: {
            /** @description Left edge, 0..1. */
            x0: number;
            /** @description Top edge, 0..1. */
            y0: number;
            /** @description Right edge, 0..1, greater than x0. */
            x1: number;
            /** @description Bottom edge, 0..1, greater than y0. */
            y1: number;
        };
        /**
         * Calendar
         * @description Calendar of a date as written. hijri means Umm al-Qura. unknown: could not be decided (never guessed).
         * @enum {string}
         */
        Calendar: "gregorian" | "jalali" | "hijri" | "unknown";
        /**
         * CellAddress
         * @description One cell. file_id is absent when the workbook is clear from context.
         */
        CellAddress: {
            /**
             * @description Workbook, when not clear from context.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /** @description Worksheet name as in the workbook. */
            sheet: components["schemas"]["SheetName"];
            /** @description A1 reference of the cell. */
            cell: components["schemas"]["CellRef"];
        };
        /**
         * CellDiff
         * @description One differing cell between two versions (X4).
         */
        CellDiff: {
            /** @description Cell. */
            address: components["schemas"]["CellAddress"];
            /**
             * @description Kind of difference.
             * @enum {string}
             */
            kind: "direct" | "ripple" | "format_only" | "added" | "removed";
            /**
             * @description Before.
             * @default null
             */
            before?: components["schemas"]["CellValue"] | null;
            /**
             * @description After.
             * @default null
             */
            after?: components["schemas"]["CellValue"] | null;
            /**
             * @description Table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Column.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Row.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
            /**
             * @description Looks identical, different characters.
             * @default null
             */
            lookalike?: components["schemas"]["LookalikeNote"] | null;
            /**
             * @description AI change set whose value a person overwrote.
             * @default null
             */
            overwrote_change_set_id?: components["schemas"]["ChangeSetId"] | null;
        };
        /**
         * CellQuantity
         * @description A single cell as one side of an equality.
         */
        CellQuantity: {
            /**
             * @description Quantity kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "cell";
            /** @description The cell (file_id set when cross-workbook). */
            address: components["schemas"]["CellAddress"];
        };
        /**
         * CellRef
         * @description A1 cell reference, optionally absolute, e.g. B7 or $B$7.
         */
        CellRef: string;
        /**
         * CellSelection
         * @description Part of a change set: an operation, a row of it, or one column of it.
         */
        CellSelection: {
            /** @description Operation. */
            op_index: number;
            /**
             * @description Row within append_rows; None for all rows.
             * @default null
             */
            row_offset?: number | null;
            /**
             * @description Column; None for all columns.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
        };
        /**
         * CellValue
         * @description A typed cell value: empty, number, text, bool, date or error.
         */
        CellValue: components["schemas"]["EmptyValue"] | components["schemas"]["NumberValue"] | components["schemas"]["TextValue"] | components["schemas"]["BoolValue"] | components["schemas"]["DateCellValue"] | components["schemas"]["ErrorValue"];
        /**
         * CellVerdict
         * @description Per-cell accept or reject, optionally with a correction.
         */
        CellVerdict: {
            /** @description Part of the change set. */
            selection: components["schemas"]["CellSelection"];
            /**
             * @description Verdict.
             * @enum {string}
             */
            verdict: "accept" | "reject";
            /**
             * @description Correct value, when the person supplies it (a strong label).
             * @default null
             */
            corrected_value?: string | null;
        };
        /**
         * ChangeOp
         * @description Any operation stored in a change set: a bot Op or a service-only restore_file.
         */
        ChangeOp: components["schemas"]["UpdateRowOp"] | components["schemas"]["SetCellOp"] | components["schemas"]["AppendRowsOp"] | components["schemas"]["AddFileOp"] | components["schemas"]["MoveOp"] | components["schemas"]["RenameOp"] | components["schemas"]["TagOp"] | components["schemas"]["RestoreFileOp"];
        /**
         * ChangeSet
         * @description A proposed bundle of operations with evidence, against specific file versions. Applied only after
         *     its checks and approvals, by the Desk service, never by a bot.
         */
        ChangeSet: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Change set id. */
            id: components["schemas"]["ChangeSetId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Current state. */
            state: components["schemas"]["ChangeSetState"];
            /**
             * @description normal; revert (restores pre-images); mutation (V3 test mutant, never queued, shown or applied).
             * @enum {string}
             */
            purpose: "normal" | "revert" | "mutation";
            /** @description Short title by the maker. */
            title: string;
            /**
             * @description What and why, by the maker.
             * @default null
             */
            summary?: string | null;
            /** @description Task type for autonomy accounting. */
            task_type: components["schemas"]["TaskType"];
            /** @description AI employee (or service for reverts) that proposed it. */
            maker: components["schemas"]["Actor"];
            /**
             * @description Model that produced the values.
             * @default null
             */
            maker_model?: components["schemas"]["ModelInfo"] | null;
            /**
             * @description Person the bot acted for; can never approve it (nor can anyone in instructions[].by). Derived by the server from the work item or decision the change set answers, never taken from bot input.
             * @default null
             */
            on_behalf_of?: components["schemas"]["Principal"] | null;
            /** @description Server-resolved person instructions cited as evidence by the ops. */
            instructions?: components["schemas"]["ResolvedInstruction"][];
            /**
             * @description Work item it answers.
             * @default null
             */
            work_item_id?: components["schemas"]["WorkItemId"] | null;
            /** @description Files touched (all locked together at apply). */
            files: components["schemas"]["ChangeSetFile"][];
            /** @description Operations in order. */
            ops: components["schemas"]["ChangeOp"][];
            /** @description Parts rejected per cell by an approver (narrowing). */
            excluded?: components["schemas"]["CellSelection"][];
            /** @description Cell-level operations after resolution. */
            resolved_ops?: components["schemas"]["ResolvedOp"][];
            /**
             * @description Workbook is in shadow: the set stops at state shadow.
             * @default false
             */
            shadow?: boolean;
            /**
             * @description Risk tier once validated.
             * @default null
             */
            tier?: components["schemas"]["Tier"] | null;
            /** @description Why this tier. */
            tier_reasons?: components["schemas"]["Reason"][];
            /** @description Why rejected_by_checks, stale or failed. */
            rejection_reasons?: components["schemas"]["Reason"][];
            /**
             * @description 1 for a first proposal; resubmissions count up to the desk's limit.
             * @default 1
             */
            attempt?: number;
            /**
             * @description Previous attempt this resubmits.
             * @default null
             */
            previous_attempt_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description Change set this was re-based from.
             * @default null
             */
            rebased_from_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description Change set this reverts.
             * @default null
             */
            reverts_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description Latest impact report.
             * @default null
             */
            impact_report_id?: components["schemas"]["ImpactReportId"] | null;
            /** @description Validation step results. */
            check_result_ids?: components["schemas"]["CheckResultId"][];
            /** @description Decisions raised for it. */
            decision_ids?: components["schemas"]["DecisionId"][];
            /** @description Apply results per file. */
            applied?: components["schemas"]["AppliedFile"][];
            /** @description State history, oldest first. */
            history?: components["schemas"]["StateTransition"][];
            /**
             * Format: date-time
             * @description Created.
             */
            created_at: string;
            /**
             * Format: date-time
             * @description Last state change.
             */
            updated_at: string;
        };
        /**
         * ChangeSetDraft
         * @description What a bot sends to preview_change_set and propose_change_set. It carries no identity: the maker is
         *     the authenticated employee and the on-behalf-of person is derived from work_item_id or cited decisions.
         */
        ChangeSetDraft: {
            /** @description Every file the ops touch, with base versions. */
            files: components["schemas"]["BaseFile"][];
            /** @description Operations. */
            ops: components["schemas"]["Op"][];
            /** @description Short title. */
            title: string;
            /**
             * @description What and why.
             * @default null
             */
            summary?: string | null;
            /** @description Task type. */
            task_type: components["schemas"]["TaskType"];
            /**
             * @description Work item it answers.
             * @default null
             */
            work_item_id?: components["schemas"]["WorkItemId"] | null;
            /**
             * @description Rejected change set this resubmits.
             * @default null
             */
            previous_attempt_id?: components["schemas"]["ChangeSetId"] | null;
        };
        /**
         * ChangeSetFile
         * @description A file a change set touches, at its base version.
         */
        ChangeSetFile: {
            /** @description Base version the operations apply to. */
            base: components["schemas"]["FileVersionRef"];
            /**
             * @description Library ETag recorded at checkout.
             * @default null
             */
            etag?: string | null;
            /**
             * @description Model of the base version, for workbooks.
             * @default null
             */
            model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description Checkout the bot read.
             * @default null
             */
            checkout_id?: components["schemas"]["CheckoutId"] | null;
        };
        /**
         * ChangeSetId
         * @description Change set identifier (prefix cs_).
         */
        ChangeSetId: string;
        /**
         * ChangeSetPage
         * @description A page of change sets.
         */
        ChangeSetPage: {
            /** @description Items. */
            items: components["schemas"]["ChangeSet"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * ChangeSetRef
         * @description Input naming a change set (change_set_status).
         */
        ChangeSetRef: {
            /** @description Change set. */
            change_set_id: components["schemas"]["ChangeSetId"];
        };
        /**
         * ChangeSetState
         * @description Change set lifecycle. draft -> validating -> (rejected_by_checks | waiting_approval | shadow) ->
         *     approved -> applying -> (applied | stale | failed); applied -> reverted.
         * @enum {string}
         */
        ChangeSetState: "draft" | "validating" | "rejected_by_checks" | "waiting_approval" | "approved" | "applying" | "applied" | "stale" | "reverted" | "failed" | "shadow";
        /**
         * ChangeSetStatus
         * @description Short status of a change set for bots.
         */
        ChangeSetStatus: {
            /** @description Change set. */
            id: components["schemas"]["ChangeSetId"];
            /** @description State. */
            state: components["schemas"]["ChangeSetState"];
            /**
             * @description Tier.
             * @default null
             */
            tier?: components["schemas"]["Tier"] | null;
            /** @description Rejection or tier reasons. */
            reasons?: components["schemas"]["Reason"][];
            /** @description Open or closed decisions. */
            decision_ids?: components["schemas"]["DecisionId"][];
            /**
             * @description Impact counts.
             * @default null
             */
            impact_summary?: components["schemas"]["ImpactSummary"] | null;
            /**
             * Format: date-time
             * @description Last change.
             */
            updated_at: string;
        };
        /**
         * CheckCellRule
         * @description A check cell must hold its expected value (usually 0 or TRUE).
         */
        CheckCellRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "check_cell";
            /** @description The check cell. */
            cell: components["schemas"]["CellAddress"];
            /** @description Expected value. */
            expected: components["schemas"]["CellValue"];
            /** @description Numeric tolerance. */
            tolerance?: components["schemas"]["Tolerance"];
        };
        /**
         * CheckResult
         * @description Result of one validation step of a change set.
         */
        CheckResult: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Result id. */
            id: components["schemas"]["CheckResultId"];
            /** @description Change set. */
            change_set_id: components["schemas"]["ChangeSetId"];
            /**
             * @description Step.
             * @enum {string}
             */
            check: "resolve" | "patch" | "proof" | "impact" | "hygiene" | "evidence" | "checker" | "rebase";
            /**
             * @description failed: blocks; warning: raises the tier; error: the step itself broke (retry or incident).
             * @enum {string}
             */
            status: "passed" | "failed" | "warning" | "skipped" | "error";
            /**
             * Format: date-time
             * @description Start.
             */
            started_at: string;
            /**
             * Format: date-time
             * @description End.
             */
            finished_at: string;
            /** @description Reasons for failure or warning. */
            reasons?: components["schemas"]["Reason"][];
            /** @description Patch reports (patch step). */
            patch?: components["schemas"]["PatchReport"][];
            /**
             * @description Proof (proof step).
             * @default null
             */
            proof?: components["schemas"]["Proof"] | null;
            /** @description Hygiene results (hygiene step). */
            hygiene?: components["schemas"]["HygieneResult"][];
            /**
             * @description Checker verdict (checker step).
             * @default null
             */
            checker?: components["schemas"]["CheckerVerdict"] | null;
            /**
             * @description Impact report (impact step).
             * @default null
             */
            impact_report_id?: components["schemas"]["ImpactReportId"] | null;
            /** @description Evidence-store objects written (pre-images, proposed files). */
            evidence_sha256?: components["schemas"]["Sha256"][];
        };
        /**
         * CheckResultId
         * @description Check result identifier (prefix chk_).
         */
        CheckResultId: string;
        /**
         * CheckResultPage
         * @description Check results of a change set.
         */
        CheckResultPage: {
            /** @description Items. */
            items: components["schemas"]["CheckResult"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * CheckerVerdict
         * @description Checker step result (C2): a model of another family, given only the source evidence.
         */
        CheckerVerdict: {
            /** @description Checker model. */
            model: components["schemas"]["ModelInfo"];
            /** @description Maker's model family (must differ). */
            maker_family: string;
            /** @description Per-value verdicts. */
            verdicts: components["schemas"]["ValueVerdict"][];
        };
        /**
         * Checkout
         * @description A read-only copy prepared for a bot; the download id works once.
         */
        Checkout: {
            /** @description One-time download id. */
            id: components["schemas"]["CheckoutId"];
            /** @description Version checked out. */
            file: components["schemas"]["FileVersionRef"];
            /**
             * @description Library ETag at checkout.
             * @default null
             */
            etag?: string | null;
            /** @description Media type. */
            media_type: components["schemas"]["MediaType"];
            /** @description Bytes. */
            size: number;
            /** @description Server-generated URL path to fetch the bytes once, relative to the Desk service. */
            download_path: string;
            /**
             * Format: date-time
             * @description Expiry.
             */
            expires_at: string;
        };
        /**
         * CheckoutId
         * @description One-time checkout (download) identifier (prefix cko_).
         */
        CheckoutId: string;
        /**
         * CheckoutRequest
         * @description checkout tool input.
         */
        CheckoutRequest: {
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /**
             * @description Version; None for the current one.
             * @default null
             */
            version_id?: components["schemas"]["FileVersionId"] | null;
        };
        /**
         * Checkpoint
         * @description A signed audit checkpoint, written to the evidence store.
         */
        Checkpoint: {
            /** @description Last sequence covered. */
            seq: number;
            /** @description Hash of the entry at seq. */
            root_hash: components["schemas"]["Sha256"];
            /**
             * Format: date-time
             * @description When signed.
             */
            at: string;
            /** @description Signing key id. */
            key_id: string;
            /** @description Base64 Ed25519 signature over 'seq:root_hash:at'. */
            signature: string;
            /**
             * @description Evidence-store object holding the checkpoint.
             * @default null
             */
            evidence_sha256?: components["schemas"]["Sha256"] | null;
        };
        /**
         * Citation
         * @description Where a value came from: document, page, box and the text as written.
         */
        Citation: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Citation id. */
            id: components["schemas"]["CitationId"];
            /** @description The source document. */
            document: components["schemas"]["DocumentRef"];
            /** @description 1-based page number. */
            page: number;
            /** @description Region of the value on the page. */
            box: components["schemas"]["Box"];
            /** @description The value's text exactly as it appears, any script. */
            text_as_written: string;
            /**
             * @description Normalised text (ASCII digits, folded separators), if different.
             * @default null
             */
            normalized?: string | null;
            /**
             * @description How the value was established: trusted text layer, two readers agreeing, a classic reader re-reading the crop, or a person resolving a dispute.
             * @enum {string}
             */
            method: "text_layer" | "reader_consensus" | "classic_reread" | "person";
            /** @description Readers whose reading supports this value. */
            readers?: components["schemas"]["ReaderInfo"][];
            /**
             * @description Evidence-store hash of the cropped region image, if stored.
             * @default null
             */
            crop_sha256?: components["schemas"]["Sha256"] | null;
            /**
             * Format: date-time
             * @description When the citation was recorded.
             */
            created_at: string;
        };
        /**
         * CitationEvidence
         * @description The value comes from a document region.
         */
        CitationEvidence: {
            /**
             * @description Evidence kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "citation";
            /** @description Citation from get_extraction. */
            citation_id: components["schemas"]["CitationId"];
        };
        /**
         * CitationId
         * @description Citation identifier (prefix cit_).
         */
        CitationId: string;
        /**
         * ClosedPeriod
         * @description A closed accounting period: changes dated within it are T3.
         */
        ClosedPeriod: {
            /**
             * @description Workbook; None for all.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /**
             * @description Table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Date column deciding the period.
             * @default null
             */
            date_column_id?: components["schemas"]["Slug"] | null;
            /**
             * Format: date
             * @description Closed through this date, inclusive.
             */
            through: string;
        };
        /**
         * ColumnLocale
         * @description How values of a column are written.
         */
        ColumnLocale: {
            /**
             * @description Digits used where numbers or dates are stored as text.
             * @default ascii
             */
            digit_set?: components["schemas"]["DigitSet"];
            /**
             * @description Calendar of date values; None for non-date columns.
             * @default null
             */
            calendar?: components["schemas"]["Calendar"] | null;
            /**
             * @description Dates stored as Excel serials or as text; None for non-date columns.
             * @default null
             */
            date_storage?: ("serial" | "text") | null;
            /**
             * @description Field order of text dates.
             * @default null
             */
            date_order?: ("dmy" | "mdy" | "ymd") | null;
            /**
             * @description Fixed currency of an amount column.
             * @default null
             */
            currency?: components["schemas"]["Currency"] | null;
            /**
             * @description Column that gives the currency per row.
             * @default null
             */
            currency_column?: components["schemas"]["Slug"] | null;
            /**
             * @description Display unit of amounts, e.g. rial or toman.
             * @default null
             */
            unit?: string | null;
            /**
             * @description Header multiplier, e.g. 1000 for 'in thousands'.
             * @default 1
             */
            multiplier?: components["schemas"]["DecimalStr"];
            /**
             * @description Dominant number format code.
             * @default null
             */
            number_format?: string | null;
        };
        /**
         * ColumnModel
         * @description One column of a table.
         */
        ColumnModel: {
            /** @description Column id, stable across versions. */
            id: components["schemas"]["Slug"];
            /** @description Header text as written; multi-row headers joined with ' / '. */
            header: string;
            /** @description Header text of each header row, top to bottom. */
            header_cells?: string[];
            /** @description Column letter in the sheet. */
            letter: string;
            /** @description Value type. */
            type: components["schemas"]["ColumnType"];
            /**
             * @description input: typed values; calculated: one relative formula; mixed: formulas with typed-over cells (an exception of formula_uniformity).
             * @enum {string}
             */
            role: "input" | "calculated" | "mixed";
            /**
             * @description The column's relative formula (R1C1), for calculated columns.
             * @default null
             */
            formula_r1c1?: string | null;
            /**
             * @description Whether rows normally have a value.
             * @default false
             */
            required?: boolean;
            /**
             * @description Identifier scheme of an identifier column.
             * @default null
             */
            identifier_scheme?: ("iban" | "card" | "ir_national_id" | "uae_trn" | "other") | null;
            /** @description How values are written. */
            locale?: components["schemas"]["ColumnLocale"];
            /**
             * @description Number of non-empty data cells.
             * @default 0
             */
            non_empty?: number;
            /**
             * @description Number of distinct values.
             * @default 0
             */
            distinct?: number;
            /**
             * @description Model-written name in the users' languages.
             * @default null
             */
            display_name?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Discovery confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
        };
        /**
         * ColumnQuantity
         * @description Per-row values of a column, keyed by a key column (the other side must be grouped).
         */
        ColumnQuantity: {
            /**
             * @description Quantity kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "column";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Value column. */
            column_id: components["schemas"]["Slug"];
            /** @description Column matched against the other side's groups. */
            key_column: components["schemas"]["Slug"];
        };
        /**
         * ColumnType
         * @description Value type of a column.
         * @enum {string}
         */
        ColumnType: "text" | "integer" | "decimal" | "amount" | "percent" | "date" | "datetime" | "identifier" | "status" | "boolean" | "mixed" | "empty";
        /**
         * CompatibilityFeature
         * @description A workbook feature and how well the browser editor supports it.
         */
        CompatibilityFeature: {
            /** @description Feature slug, e.g. pivot, slicer, macro, jalali_format, rtl_sheet, external_link, dynamic_array. */
            feature: string;
            /** @description How many times it occurs. */
            count: number;
            /**
             * @description Editor support.
             * @enum {string}
             */
            support: "supported" | "partial" | "unsupported" | "unknown";
            /**
             * @description What the user should know.
             * @default null
             */
            note?: components["schemas"]["MessageTemplate"] | null;
        };
        /**
         * CompatibilityNote
         * @description Editor compatibility note: when to use desktop Excel instead of the browser editor.
         */
        CompatibilityNote: {
            /** @description Browser editor, e.g. onlyoffice. */
            editor: string;
            /**
             * @description Editor version the note was built for.
             * @default null
             */
            editor_version?: string | null;
            /**
             * @description Overall advice.
             * @enum {string}
             */
            verdict: "browser_ok" | "browser_with_care" | "desktop_excel_recommended";
            /** @description Features found. */
            features?: components["schemas"]["CompatibilityFeature"][];
        };
        /**
         * CompleteItemRequest
         * @description complete_item tool input.
         */
        CompleteItemRequest: {
            /** @description Item. */
            item_id: components["schemas"]["WorkItemId"];
            /**
             * @description Outcome.
             * @enum {string}
             */
            outcome: "done" | "skipped" | "needs_person";
            /**
             * @description What was done.
             * @default null
             */
            note?: string | null;
            /** @description Change sets proposed for it. */
            change_set_ids?: components["schemas"]["ChangeSetId"][];
            /** @description Findings opened for it. */
            finding_ids?: components["schemas"]["FindingId"][];
            /** @description Questions asked for it. */
            decision_ids?: components["schemas"]["DecisionId"][];
        };
        /**
         * ComponentVersions
         * @description Versions in force when the example was captured.
         */
        ComponentVersions: {
            /** @description Models. */
            models?: components["schemas"]["ModelInfo"][];
            /** @description Readers. */
            readers?: components["schemas"]["ReaderInfo"][];
            /**
             * @description Prompt version.
             * @default null
             */
            prompt_version?: string | null;
            /**
             * @description Skill version.
             * @default null
             */
            skill_version?: string | null;
            /**
             * @description Pipeline version.
             * @default null
             */
            pipeline_version?: string | null;
        };
        /**
         * Condition
         * @description Row condition in the rule grammar documented on Rule.
         */
        Condition: string;
        /**
         * CrossEqualityRule
         * @description Two quantities in different sheets or workbooks are equal (per group when grouped).
         */
        CrossEqualityRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "cross_equality";
            /** @description Left side. */
            left: components["schemas"]["Quantity"];
            /** @description Right side. */
            right: components["schemas"]["Quantity"];
            /** @description Numeric tolerance. */
            tolerance?: components["schemas"]["Tolerance"];
        };
        /**
         * Currency
         * @description ISO 4217 currency code, e.g. AED, IRR, USD. Toman is a display unit of IRR (x10), not a currency.
         */
        Currency: string;
        /**
         * Cursor
         * @description Opaque page cursor issued by the server (base64url, at most 512 characters).
         */
        Cursor: string;
        /**
         * DataKind
         * @description Kind of data a figure was computed on. Only production figures may be called accuracy.
         * @enum {string}
         */
        DataKind: "production" | "synthetic" | "public";
        /**
         * DateCellValue
         * @description A date or date-time cell (a serial number with a date format in the file).
         */
        DateCellValue: {
            /**
             * @description Value type. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            type: "date";
            /** @description ISO Gregorian date (YYYY-MM-DD) or local date-time (YYYY-MM-DDTHH:MM:SS). */
            value: string;
            /**
             * @description Excel serial number as stored (1900 date system), if known.
             * @default null
             */
            serial?: components["schemas"]["DecimalStr"] | null;
        };
        /**
         * DateFieldValue
         * @description A date field value.
         */
        DateFieldValue: {
            /**
             * @description Field value kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "date";
            /** @description Parsed date. */
            date: components["schemas"]["DateValue"];
        };
        /**
         * DateOrderRule
         * @description Dates in the listed columns are in order within each row (e.g. order <= ship <= delivery).
         */
        DateOrderRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "date_order";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Date columns in their required order. */
            columns: components["schemas"]["Slug"][];
            /**
             * @description Whether equal dates are allowed.
             * @default true
             */
            allow_equal?: boolean;
            /**
             * @description Whether empty dates are skipped instead of failing.
             * @default true
             */
            skip_empty?: boolean;
        };
        /**
         * DateValue
         * @description A parsed date (N2 parse_date). raw is always kept; iso is None when it could not be decided.
         */
        DateValue: {
            /** @description The text exactly as written, any script and calendar. */
            raw: string;
            /**
             * @description ISO Gregorian date, or None when unknown or ambiguous.
             * @default null
             */
            iso?: string | null;
            /** @description Calendar the raw text was written in; unknown when ambiguous. */
            calendar: components["schemas"]["Calendar"];
            /** @description Normalisation flags raised while parsing. */
            flags?: components["schemas"]["Flag"][];
        };
        /**
         * DecimalStr
         * @description Exact decimal number as a string with ASCII digits, e.g. "-1250.75". Never a JSON float.
         */
        DecimalStr: string;
        /**
         * Decision
         * @description Something waiting for a person. Canary status is never part of this shape.
         */
        Decision: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Decision id. */
            id: components["schemas"]["DecisionId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Kind. */
            kind: components["schemas"]["DecisionKind"];
            /**
             * @description Status.
             * @enum {string}
             */
            status: "open" | "decided" | "cancelled";
            /**
             * @description May be ignored without consequence (shadow disagreements).
             * @default false
             */
            optional?: boolean;
            /** @description Title. */
            title: components["schemas"]["MessageTemplate"];
            /**
             * @description Tier, for change approvals.
             * @default null
             */
            tier?: components["schemas"]["Tier"] | null;
            /**
             * @description Largest amount involved, for ranking.
             * @default null
             */
            amount?: components["schemas"]["Money"] | null;
            /** @description What it is about. */
            refs: components["schemas"]["DecisionRefs"];
            /**
             * @description Question text, for kind question.
             * @default null
             */
            question?: string | null;
            /** @description Choices offered. */
            options?: components["schemas"]["DecisionOption"][];
            /**
             * @description Approval policy, for change approvals.
             * @default null
             */
            policy?: components["schemas"]["ApprovalPolicy"] | null;
            /** @description Approvals so far. */
            approvals?: components["schemas"]["Approval"][];
            /**
             * @description Answer, for non-approval kinds.
             * @default null
             */
            resolution?: components["schemas"]["DecisionResolution"] | null;
            /** @description Who it is routed to. */
            assigned_to?: components["schemas"]["Principal"][];
            /**
             * @description Delegate.
             * @default null
             */
            delegated_to?: components["schemas"]["Principal"] | null;
            /** @description Escalation. */
            escalation?: components["schemas"]["Escalation"];
            /**
             * Format: date-time
             * @description Created.
             */
            created_at: string;
            /**
             * @description Decided or cancelled.
             * @default null
             */
            decided_at?: string | null;
        };
        /**
         * DecisionAction
         * @description An action a person takes on a decision (API).
         */
        DecisionAction: {
            /**
             * @description Action.
             * @enum {string}
             */
            action: "approve" | "reject" | "partial" | "resolve" | "delegate" | "cancel";
            /**
             * @description Typed key figure (T3).
             * @default null
             */
            typed_figure?: string | null;
            /** @description Per-cell verdicts (partial). */
            cell_verdicts?: components["schemas"]["CellVerdict"][];
            /**
             * @description Chosen option (resolve).
             * @default null
             */
            option_id?: string | null;
            /**
             * @description Free value (resolve).
             * @default null
             */
            value?: string | null;
            /**
             * @description Delegate (delegate).
             * @default null
             */
            delegate_to?: components["schemas"]["Principal"] | null;
            /**
             * @description Comment.
             * @default null
             */
            note?: string | null;
        };
        /**
         * DecisionId
         * @description Decision identifier (prefix dec_).
         */
        DecisionId: string;
        /**
         * DecisionKind
         * @description Kinds of things waiting for a person.
         * @enum {string}
         */
        DecisionKind: "change_approval" | "disputed_reading" | "finding_ruling" | "model_confirmation" | "model_drift" | "filing_ambiguity" | "question" | "shadow_disagreement";
        /**
         * DecisionOption
         * @description A choice offered to the person.
         */
        DecisionOption: {
            /** @description Option id. */
            id: string;
            /** @description Label. */
            label: components["schemas"]["MessageTemplate"];
            /**
             * @description Value the option stands for (e.g. a reader's reading).
             * @default null
             */
            value?: string | null;
        };
        /**
         * DecisionPage
         * @description A page of decisions.
         */
        DecisionPage: {
            /** @description Items. */
            items: components["schemas"]["Decision"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * DecisionRefs
         * @description What a decision is about; which fields are set depends on the kind.
         */
        DecisionRefs: {
            /**
             * @description change_approval.
             * @default null
             */
            change_set_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description disputed_reading.
             * @default null
             */
            extraction_id?: components["schemas"]["ExtractionId"] | null;
            /**
             * @description disputed_reading: field, or section.index.field for rows.
             * @default null
             */
            field_name?: string | null;
            /**
             * @description finding_ruling.
             * @default null
             */
            finding_id?: components["schemas"]["FindingId"] | null;
            /**
             * @description model_confirmation, model_drift, filing_ambiguity.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /**
             * @description model_confirmation, model_drift (new version).
             * @default null
             */
            model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description model_drift: version in force.
             * @default null
             */
            from_model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description shadow_disagreement.
             * @default null
             */
            shadow_comparison_id?: components["schemas"]["ShadowComparisonId"] | null;
            /**
             * @description question: the item the bot was working on.
             * @default null
             */
            work_item_id?: components["schemas"]["WorkItemId"] | null;
            /**
             * @description question: the asking employee.
             * @default null
             */
            employee_id?: components["schemas"]["EmployeeId"] | null;
        };
        /**
         * DecisionResolution
         * @description Answer to a non-approval decision.
         */
        DecisionResolution: {
            /**
             * @description Chosen option.
             * @default null
             */
            option_id?: string | null;
            /**
             * @description Free value (e.g. the correct reading).
             * @default null
             */
            value?: string | null;
            /**
             * @description Note.
             * @default null
             */
            note?: string | null;
            /** @description Who. */
            by: components["schemas"]["Actor"];
            /**
             * Format: date-time
             * @description When.
             */
            at: string;
        };
        /**
         * DefinedName
         * @description A defined name of the workbook.
         */
        DefinedName: {
            /** @description Name as defined. */
            name: string;
            /** @description Formula or reference it stands for, as stored. */
            refers_to: string;
            /**
             * @description Sheet scope; None for workbook scope.
             * @default null
             */
            scope_sheet?: components["schemas"]["SheetName"] | null;
            /**
             * @description Hidden name.
             * @default false
             */
            hidden?: boolean;
        };
        /**
         * DependencySummary
         * @description Summary of the formula dependency graph (W3 to_summary).
         */
        DependencySummary: {
            /** @description Formula cells in the workbook. */
            formula_cells: number;
            /** @description Formula regions. */
            region_count: number;
            /** @description Input ranges (graph leaves). */
            input_ranges: number;
            /** @description Edges between nodes. */
            edges: number;
            /** @description Edges between sheets. */
            cross_sheet_edges: number;
            /** @description Edges to other workbooks. */
            cross_workbook_edges: number;
            /** @description Formula regions. */
            regions?: components["schemas"]["FormulaRegion"][];
            /** @description External links. */
            external_workbooks?: components["schemas"]["ExternalWorkbook"][];
            /** @description Engine verifications. */
            verification?: components["schemas"]["GraphVerification"][];
        };
        /**
         * DependentCell
         * @description A formula cell that depends on a changed cell.
         */
        DependentCell: {
            /** @description Cell. */
            cell: components["schemas"]["CellRef"];
            /** @description Formula as stored (A1). */
            formula: string;
            /**
             * @description Table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Column.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Row key.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
            /** @description Values per source. */
            values: components["schemas"]["EngineValue"][];
            /** @description Value changed. */
            moved: boolean;
            /** @description Both engines computed the same after value. */
            engines_agree: boolean;
        };
        /**
         * DependentGroup
         * @description Dependent formulas of one sheet of one workbook.
         */
        DependentGroup: {
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description File name for display. */
            workbook_name: components["schemas"]["FileName"];
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Dependent cells in this group, including those not listed. */
            count: number;
            /** @description Listed cells (moved cells first). */
            cells?: components["schemas"]["DependentCell"][];
            /**
             * @description True when not every cell is listed.
             * @default false
             */
            truncated?: boolean;
        };
        /**
         * DependentRegion
         * @description A region that depends on (or is read by) a cell.
         */
        DependentRegion: {
            /** @description Range (file_id set). */
            address: components["schemas"]["RangeAddress"];
            /**
             * @description Region formula.
             * @default null
             */
            formula_r1c1?: string | null;
            /** @description Distance in the graph from the cell. */
            depth: number;
        };
        /**
         * DependentsResult
         * @description Dependents explorer result.
         */
        DependentsResult: {
            /** @description Cell asked about. */
            address: components["schemas"]["CellAddress"];
            /** @description What it reads. */
            precedents?: components["schemas"]["DependentRegion"][];
            /** @description What depends on it, transitively. */
            dependents?: components["schemas"]["DependentRegion"][];
            /** @description Unresolved items that may depend on it. */
            unresolved?: components["schemas"]["UnresolvedItem"][];
        };
        /**
         * Desk
         * @description A team's unit of work: folders, people, workbooks, AI team and settings.
         */
        Desk: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Desk id. */
            id: components["schemas"]["DeskId"];
            /** @description Name, any script. */
            name: string;
            /**
             * @description Description.
             * @default null
             */
            description?: string | null;
            /**
             * @description Lifecycle state.
             * @enum {string}
             */
            state: "provisioning" | "active" | "suspended" | "archived";
            /**
             * Format: date-time
             * @description Created.
             */
            created_at: string;
            /** @description Creator. */
            created_by: components["schemas"]["Principal"];
            /** @description Roles; at least one owner. */
            roles: components["schemas"]["RoleAssignment"][];
            /** @description Fewer than two distinct people can approve; recorded on every approval. */
            single_approver: boolean;
            /** @description Attached folders. */
            folders?: components["schemas"]["DeskFolder"][];
            /** @description Thresholds, most specific scope wins. */
            thresholds?: components["schemas"]["Threshold"][];
            /** @description Autonomy per workbook and task type. */
            autonomy?: components["schemas"]["AutonomyEntry"][];
            /** @description Quotas. */
            quotas?: components["schemas"]["DeskQuotas"];
            /**
             * @description AI team; None while provisioning or without Forge.
             * @default null
             */
            ai_team?: components["schemas"]["AiTeam"] | null;
            /**
             * @description Library account names.
             * @default null
             */
            library_accounts?: components["schemas"]["LibraryAccounts"] | null;
            /** @description Settings. */
            settings?: components["schemas"]["DeskSettings"];
        };
        /**
         * DeskCreate
         * @description Create a desk.
         */
        DeskCreate: {
            /** @description Name. */
            name: string;
            /**
             * @description Description.
             * @default null
             */
            description?: string | null;
            /** @description Owners; defaults to the creator. */
            owners?: components["schemas"]["Principal"][];
            /** @description Approvers. */
            approvers?: components["schemas"]["Principal"][];
            /** @description Second approvers. */
            second_approvers?: components["schemas"]["Principal"][];
            /**
             * @description Create a team folder or attach one.
             * @enum {string}
             */
            folder: "new_team_folder" | "attach_existing";
            /**
             * @description Folder to attach for attach_existing, relative to the creating user's Nextcloud root. The server checks the creating user can read it, as that user, before attaching.
             * @default null
             */
            attach_path?: components["schemas"]["LibraryPath"] | null;
        };
        /**
         * DeskFolder
         * @description A folder attached to a desk; the desk works only inside its folders.
         */
        DeskFolder: {
            /** @description Folder id. */
            id: components["schemas"]["FolderId"];
            /** @description Nextcloud path relative to the attaching user's root (no leading '/'). Display only: the folder is addressed by nc_file_id. */
            path: components["schemas"]["LibraryPath"];
            /** @description Nextcloud file id that pins the folder checked at attach time. */
            nc_file_id: number;
            /**
             * @description Most the desk may do here: write only if the attaching user could write. Read-only folders are never changed by the desk.
             * @enum {string}
             */
            access: "read" | "write";
            /**
             * @description team_folder: created for the desk; attached: an existing folder; shared_in: shared with the desk.
             * @enum {string}
             */
            kind: "team_folder" | "attached" | "shared_in";
            /**
             * @description Standard layout (Inbox, Documents, Books, Reports, Archive) created.
             * @default false
             */
            layout_created?: boolean;
            /**
             * Format: date-time
             * @description When attached.
             */
            attached_at: string;
            /** @description Who attached it. */
            attached_by: components["schemas"]["Actor"];
        };
        /**
         * DeskId
         * @description Desk identifier (prefix dsk_).
         */
        DeskId: string;
        /**
         * DeskMembership
         * @description A desk the user belongs to.
         */
        DeskMembership: {
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Desk name. */
            desk_name: string;
            /** @description User's roles. */
            roles: components["schemas"]["DeskRole"][];
        };
        /**
         * DeskMetrics
         * @description Programme metrics of a desk for a period (Q1).
         */
        DeskMetrics: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Data kind of every figure in this document. */
            data_kind: components["schemas"]["DataKind"];
            /**
             * Format: date-time
             * @description Period start.
             */
            period_start: string;
            /**
             * Format: date-time
             * @description Period end.
             */
            period_end: string;
            /**
             * Format: date-time
             * @description When computed.
             */
            generated_at: string;
            /** @description Figures. */
            metrics: components["schemas"]["MetricValue"][];
        };
        /**
         * DeskMetricsRequest
         * @description desk_metrics tool input.
         */
        DeskMetricsRequest: {
            /**
             * @description Days back from now.
             * @default 30
             */
            period_days?: number;
            /**
             * @description Limit to a workbook.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
        };
        /**
         * DeskPage
         * @description A page of desks.
         */
        DeskPage: {
            /** @description Items. */
            items: components["schemas"]["Desk"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * DeskQuotas
         * @description Quotas set by IT.
         */
        DeskQuotas: {
            /**
             * @description Onboarded workbooks.
             * @default null
             */
            max_workbooks?: number | null;
            /**
             * @description Proposals per day.
             * @default null
             */
            max_change_sets_per_day?: number | null;
            /**
             * @description Forge runs per day.
             * @default null
             */
            max_ai_runs_per_day?: number | null;
            /**
             * @description Team folder size.
             * @default null
             */
            storage_gb?: number | null;
        };
        /**
         * DeskRole
         * @description Role of a person or group on a desk.
         * @enum {string}
         */
        DeskRole: "owner" | "approver" | "second_approver" | "member" | "ai_supervisor";
        /**
         * DeskSettings
         * @description Desk settings.
         */
        DeskSettings: {
            /**
             * @description Default language for messages.
             * @default en
             */
            language?: components["schemas"]["Lang"];
            /**
             * @description Share of an approver's queue planted as canaries (0.01-0.02).
             * @default 0.01
             */
            canary_rate?: components["schemas"]["Ratio"];
            /**
             * @description Share of auto-applied work sampled for re-performance.
             * @default 0.03
             */
            auto_sample_rate?: components["schemas"]["Ratio"];
            /**
             * @description Open decisions per approver before routing elsewhere.
             * @default 200
             */
            approver_queue_cap?: number;
            /**
             * @description Resubmissions before a decision is raised.
             * @default 3
             */
            max_resubmissions?: number;
            /** @description Closed periods. */
            closed_periods?: components["schemas"]["ClosedPeriod"][];
        };
        /**
         * DeskUpdate
         * @description Change desk name, description, settings or quotas (quotas: IT only).
         */
        DeskUpdate: {
            /**
             * @description Name.
             * @default null
             */
            name?: string | null;
            /**
             * @description Description.
             * @default null
             */
            description?: string | null;
            /**
             * @description Settings.
             * @default null
             */
            settings?: components["schemas"]["DeskSettings"] | null;
            /**
             * @description Quotas (IT only).
             * @default null
             */
            quotas?: components["schemas"]["DeskQuotas"] | null;
        };
        /**
         * DigitSet
         * @description Digits used in stored text: ASCII, Persian (U+06F0-06F9), Arabic-Indic (U+0660-0669), mixed or none.
         * @enum {string}
         */
        DigitSet: "ascii" | "persian" | "arabic_indic" | "mixed" | "none";
        /**
         * DirectChange
         * @description A cell written by the change set.
         */
        DirectChange: {
            /** @description Cell (file_id set). */
            address: components["schemas"]["CellAddress"];
            /** @description Value before. */
            before: components["schemas"]["CellValue"];
            /** @description Value after. */
            after: components["schemas"]["CellValue"];
            /** @description Operation that wrote it. */
            op_index: number;
            /**
             * @description Table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Column.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Row key.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
            /**
             * @description Set when before and after look identical.
             * @default null
             */
            lookalike?: components["schemas"]["LookalikeNote"] | null;
        };
        /**
         * DiscoveryInfo
         * @description How a model version was discovered.
         */
        DiscoveryInfo: {
            /**
             * Format: date-time
             * @description Discovery start.
             */
            started_at: string;
            /**
             * Format: date-time
             * @description Discovery end.
             */
            finished_at: string;
            /** @description Versions of discovery components and engines. */
            component_versions?: {
                [key: string]: string;
            };
            /**
             * @description Past file versions mined for rules.
             * @default 0
             */
            history_versions_used?: number;
            /** @description Linked workbooks read during discovery. */
            linked_file_ids?: components["schemas"]["FileId"][];
        };
        /**
         * DocumentCheck
         * @description A self-consistency gate on the document: arithmetic, checksums, bilingual agreement.
         */
        DocumentCheck: {
            /**
             * @description Which gate.
             * @enum {string}
             */
            check: "line_sum" | "vat" | "total" | "running_balance" | "bilingual_match" | "checksum" | "page_count";
            /** @description Whether it passed. */
            ok: boolean;
            /**
             * @description Explanation, e.g. the expected and found totals.
             * @default null
             */
            detail?: components["schemas"]["MessageTemplate"] | null;
        };
        /**
         * DocumentRef
         * @description A source document (PDF or image) identified by content.
         */
        DocumentRef: {
            /** @description Hash of the document bytes; the primary identity of a document. */
            sha256: components["schemas"]["Sha256"];
            /**
             * @description Library file it came from, if any.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /**
             * @description Library version it came from, if any.
             * @default null
             */
            version_id?: components["schemas"]["FileVersionId"] | null;
            /**
             * @description File name for display.
             * @default null
             */
            name?: components["schemas"]["FileName"] | null;
            /**
             * @description Number of pages.
             * @default null
             */
            pages?: number | null;
        };
        /**
         * EmployeeId
         * @description AI employee identifier (prefix emp_).
         */
        EmployeeId: string;
        /**
         * EmptyValue
         * @description An empty cell.
         */
        EmptyValue: {
            /**
             * @description Value type. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            type: "empty";
        };
        /**
         * Engine
         * @description Calculation engine: LibreOffice headless (UNO) or Aspose.Cells.
         * @enum {string}
         */
        Engine: "libreoffice" | "aspose";
        /**
         * EngineCheck
         * @description Whether an engine could open and recalculate the workbook.
         */
        EngineCheck: {
            /** @description Engine. */
            engine: components["schemas"]["Engine"];
            /** @description Engine version. */
            version: string;
            /** @description Opened the copy. */
            opened: boolean;
            /** @description Recalculated it. */
            recalculated: boolean;
            /**
             * @description Formula cells it could not compute.
             * @default 0
             */
            uncomputed_cells?: number;
            /**
             * @description Cells where it disagreed with the cached values.
             * @default 0
             */
            disagreements?: number;
            /**
             * @description Error, if it failed.
             * @default null
             */
            error?: string | null;
        };
        /**
         * EngineDisagreement
         * @description A cell where the engines disagree after the change; it goes to a person.
         */
        EngineDisagreement: {
            /** @description Cell. */
            address: components["schemas"]["CellAddress"];
            /** @description Each engine's values. */
            values: components["schemas"]["EngineValue"][];
        };
        /**
         * EngineSelfTest
         * @description Engine self-test at onboarding (X5 self_test plus both engines).
         */
        EngineSelfTest: {
            /** @description All steps passed; otherwise the workbook is read-only for AI. */
            ok: boolean;
            /**
             * Format: date-time
             * @description When it ran.
             */
            ran_at: string;
            /** @description No-op patch passes the proof. */
            noop_patch: components["schemas"]["SelfTestStep"];
            /** @description A patch and its reverse restore identical bytes. */
            reversible_patch: components["schemas"]["SelfTestStep"];
            /** @description Per-engine results. */
            engines?: components["schemas"]["EngineCheck"][];
        };
        /**
         * EngineValue
         * @description A cell's value before and after the change from one source.
         */
        EngineValue: {
            /** @description cached value, or an engine's recalculation. */
            source: components["schemas"]["ValueSource"];
            /**
             * @description Before; None if not computed.
             * @default null
             */
            before?: components["schemas"]["CellValue"] | null;
            /**
             * @description After; None if not computed.
             * @default null
             */
            after?: components["schemas"]["CellValue"] | null;
        };
        /**
         * ErrorValue
         * @description An Excel error value.
         */
        ErrorValue: {
            /**
             * @description Value type. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            type: "error";
            /** @description The error code. */
            value: components["schemas"]["ExcelError"];
        };
        /**
         * Escalation
         * @description Escalation state; decisions never expire silently.
         */
        Escalation: {
            /**
             * @description 0 until escalated, then 1, 2 ...
             * @default 0
             */
            level?: number;
            /**
             * @description Next escalation time.
             * @default null
             */
            escalate_at?: string | null;
            /** @description Who it was escalated to. */
            escalated_to?: components["schemas"]["Principal"][];
        };
        /**
         * EvalExample
         * @description A labelled example captured from normal use (V1). Production data only.
         */
        EvalExample: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Id. */
            id: components["schemas"]["EvalExampleId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /**
             * @description Always production: synthetic data is never stored as examples.
             * @constant
             */
            data_kind: "production";
            /**
             * @description Event that yielded it.
             * @enum {string}
             */
            source: "approval_uncorrected" | "rejection" | "cell_correction" | "dispute_resolution" | "ai_cell_overwrite" | "second_approval" | "reperformance" | "finding_not_a_problem";
            /**
             * @description weak only for an uncorrected approval.
             * @enum {string}
             */
            strength: "weak" | "strong";
            /**
             * @description What it evaluates.
             * @enum {string}
             */
            task: "extraction_field" | "book_value" | "reader_choice" | "rule_relaxation";
            /** @description Inputs. */
            inputs: components["schemas"]["EvalInputs"];
            /**
             * @description What the AI produced.
             * @default null
             */
            produced?: components["schemas"]["ProducedValue"] | null;
            /** @description Label. */
            label: components["schemas"]["EvalLabel"];
            /**
             * @description Whether produced equals the label after normalisation.
             * @default null
             */
            ai_was_correct?: boolean | null;
            /** @description Component versions. */
            versions?: components["schemas"]["ComponentVersions"];
            /**
             * Format: date-time
             * @description Captured.
             */
            created_at: string;
        };
        /**
         * EvalExampleId
         * @description Evaluation example identifier (prefix evx_).
         */
        EvalExampleId: string;
        /**
         * EvalInputs
         * @description Inputs of an evaluation example, by reference (resolved from the evidence store only).
         */
        EvalInputs: {
            /**
             * @description Document.
             * @default null
             */
            document_sha256?: components["schemas"]["Sha256"] | null;
            /**
             * @description Page.
             * @default null
             */
            page?: number | null;
            /**
             * @description Region.
             * @default null
             */
            box?: components["schemas"]["Box"] | null;
            /**
             * @description Extraction.
             * @default null
             */
            extraction_id?: components["schemas"]["ExtractionId"] | null;
            /**
             * @description Field.
             * @default null
             */
            field_name?: string | null;
            /**
             * @description Workbook version.
             * @default null
             */
            file?: components["schemas"]["FileVersionRef"] | null;
            /**
             * @description Workbook model version.
             * @default null
             */
            model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description Change set.
             * @default null
             */
            change_set_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description Part of the change set.
             * @default null
             */
            selection?: components["schemas"]["CellSelection"] | null;
            /**
             * @description Rule, for rule-relaxation examples.
             * @default null
             */
            rule_id?: components["schemas"]["RuleId"] | null;
            /**
             * @description Finding.
             * @default null
             */
            finding_id?: components["schemas"]["FindingId"] | null;
            /**
             * @description Decision that produced the label.
             * @default null
             */
            decision_id?: components["schemas"]["DecisionId"] | null;
        };
        /**
         * EvalLabel
         * @description The label: the right value or choice.
         */
        EvalLabel: {
            /**
             * @description Right value.
             * @default null
             */
            value?: string | null;
            /**
             * @description Right choice, e.g. a reader engine or a verdict.
             * @default null
             */
            choice?: string | null;
            /** @description Who provided it. */
            by: components["schemas"]["Actor"];
            /**
             * Format: date-time
             * @description When.
             */
            at: string;
        };
        /**
         * Event
         * @description An event: appended to the audit chain and pushed on the desk's live stream.
         *     data carries the event's payload; its fields per type are documented in EventType's catalogue in
         *     office/contracts/README.md and never include secrets or document text beyond short labels.
         */
        Event: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Event id. */
            id: components["schemas"]["EventId"];
            /** @description Per-desk stream sequence; clients replay from a cursor (Last-Event-ID). */
            seq: number;
            /** @description Type. */
            type: components["schemas"]["EventType"];
            /**
             * Format: date-time
             * @description When.
             */
            at: string;
            /**
             * @description Desk; None for service-wide events.
             * @default null
             */
            desk_id?: components["schemas"]["DeskId"] | null;
            /** @description Who or what caused it. */
            actor: components["schemas"]["Actor"];
            /** @description Object it is about. */
            subject: components["schemas"]["SubjectRef"];
            /** @description Payload: small scalar fields, e.g. from_state, to_state, tier, progress. */
            data?: {
                [key: string]: components["schemas"]["JsonScalar"] | components["schemas"]["JsonScalar"][];
            };
        };
        /**
         * EventId
         * @description Event identifier (prefix evt_).
         */
        EventId: string;
        /**
         * EventPage
         * @description A page of events, in sequence order.
         */
        EventPage: {
            /** @description Items. */
            items: components["schemas"]["Event"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * EventType
         * @description Event types on the audit chain and the live stream.
         * @enum {string}
         */
        EventType: "change_set.created" | "change_set.state_changed" | "decision.created" | "decision.updated" | "finding.opened" | "finding.updated" | "file.version_added" | "human_change.recorded" | "onboarding.progress" | "model.version_saved" | "model.item_reviewed" | "autonomy.changed" | "employee.activity" | "extraction.completed" | "work_item.changed" | "desk.changed" | "audit.checkpoint";
        /**
         * EvidenceContent
         * @description File content already in the evidence store (e.g. a document being filed).
         */
        EvidenceContent: {
            /**
             * @description Content kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "evidence";
            /** @description Evidence-store hash. */
            sha256: components["schemas"]["Sha256"];
            /** @description Media type. */
            media_type: components["schemas"]["MediaType"];
        };
        /**
         * EvidenceRef
         * @description Where a proposed value comes from: a citation, a person's instruction or a workbook cell.
         */
        EvidenceRef: components["schemas"]["CitationEvidence"] | components["schemas"]["InstructionEvidence"] | components["schemas"]["WorkbookEvidence"];
        /**
         * ExcelError
         * @description Excel error values.
         * @enum {string}
         */
        ExcelError: "#NULL!" | "#DIV/0!" | "#VALUE!" | "#REF!" | "#NAME?" | "#NUM!" | "#N/A" | "#GETTING_DATA" | "#SPILL!" | "#CALC!" | "#FIELD!" | "#BLOCKED!" | "#CONNECT!" | "#BUSY!" | "#UNKNOWN!";
        /**
         * Expression
         * @description Row expression in the rule grammar documented on Rule, over column ids of the rule's table.
         */
        Expression: string;
        /**
         * ExternalWorkbook
         * @description An external link of the workbook.
         */
        ExternalWorkbook: {
            /** @description Number of the externalLink part. */
            index: number;
            /** @description Target as stored in the link, verbatim and untrusted (may be absolute, a URL or contain '..'). Display only: never used as a library path; links resolve only through file_id. */
            target: string;
            /**
             * @description Library file the target resolved to.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /** @description Whether the target was found in the library. */
            resolved: boolean;
        };
        /**
         * ExtractedField
         * @description One field of a document as extracted, with its provenance.
         */
        ExtractedField: {
            /** @description Field name from the document type's schema, e.g. invoice_number, total, vat, issue_date. */
            name: string;
            /**
             * @description accepted: two independent readers agree and gates pass; disputed: unresolved, a decision is open; missing: not found.
             * @enum {string}
             */
            status: "accepted" | "disputed" | "missing";
            /**
             * @description Accepted value; None when disputed or missing.
             * @default null
             */
            value?: components["schemas"]["FieldValue"] | null;
            /**
             * @description Citation of the accepted value.
             * @default null
             */
            citation_id?: components["schemas"]["CitationId"] | null;
            /** @description Every reader's reading of this field. */
            reads?: components["schemas"]["ReaderRead"][];
            /** @description Flags raised for the field. */
            flags?: components["schemas"]["Flag"][];
            /**
             * @description Decision opened for a disputed field.
             * @default null
             */
            decision_id?: components["schemas"]["DecisionId"] | null;
        };
        /**
         * ExtractedRow
         * @description One row of a repeated section (invoice lines, statement transactions).
         */
        ExtractedRow: {
            /** @description Section name, e.g. lines or transactions. */
            section: string;
            /** @description 0-based row index in the section, in document order. */
            index: number;
            /** @description Fields of the row. */
            fields: components["schemas"]["ExtractedField"][];
        };
        /**
         * Extraction
         * @description Everything read from one document, with a citation per accepted value.
         */
        Extraction: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Extraction id. */
            id: components["schemas"]["ExtractionId"];
            /** @description Desk that owns it. */
            desk_id: components["schemas"]["DeskId"];
            /** @description The document. */
            document: components["schemas"]["DocumentRef"];
            /**
             * @description Classified document type.
             * @enum {string}
             */
            doc_type: "invoice" | "bank_statement" | "letter" | "unknown";
            /** @description Languages detected on the document. */
            languages?: components["schemas"]["Lang"][];
            /**
             * @description complete: all required fields accepted; partial: some missing; disputed: at least one decision open; failed: could not be read.
             * @enum {string}
             */
            status: "complete" | "partial" | "disputed" | "failed";
            /** @description Header-level fields. */
            fields?: components["schemas"]["ExtractedField"][];
            /** @description Repeated sections. */
            rows?: components["schemas"]["ExtractedRow"][];
            /** @description Self-consistency gates. */
            checks?: components["schemas"]["DocumentCheck"][];
            /** @description Citations referenced by citation_id in fields and rows. */
            citations?: components["schemas"]["Citation"][];
            /** @description Version of the extraction pipeline; part of the cache key with the hash. */
            pipeline_version: string;
            /**
             * Format: date-time
             * @description When the extraction finished.
             */
            created_at: string;
        };
        /**
         * ExtractionId
         * @description Extraction identifier (prefix ext_).
         */
        ExtractionId: string;
        /**
         * FieldValue
         * @description A typed extracted value: text, amount, date, number or identifier.
         */
        FieldValue: components["schemas"]["TextFieldValue"] | components["schemas"]["AmountFieldValue"] | components["schemas"]["DateFieldValue"] | components["schemas"]["NumberFieldValue"] | components["schemas"]["IdentifierFieldValue"];
        /**
         * FileContent
         * @description Content of a new file: inline base64 or an evidence-store hash.
         */
        FileContent: components["schemas"]["InlineContent"] | components["schemas"]["EvidenceContent"];
        /**
         * FileId
         * @description Library file identifier (prefix fil_); stable across moves, renames and versions.
         */
        FileId: string;
        /**
         * FileInfo
         * @description Everything about one library file.
         */
        FileInfo: {
            /** @description Entry. */
            entry: components["schemas"]["LibraryEntry"];
            /** @description Recent versions, newest first. */
            versions?: components["schemas"]["FileVersion"][];
            /**
             * @description Lock state.
             * @default null
             */
            lock?: components["schemas"]["LockState"] | null;
            /**
             * @description Workbook state, for workbooks.
             * @default null
             */
            workbook?: components["schemas"]["WorkbookStatus"] | null;
            /** @description Extractions, for documents. */
            extraction_ids?: components["schemas"]["ExtractionId"][];
        };
        /**
         * FileName
         * @description One file or folder name: a single LibraryPath segment of 1-255 characters, not '.' or '..', no '/', backslash, control or bidi-control character, Unicode NFC (non-NFC is rejected).
         */
        FileName: string;
        /**
         * FileRequest
         * @description Input naming one file (file_info).
         */
        FileRequest: {
            /** @description File. */
            file_id: components["schemas"]["FileId"];
        };
        /**
         * FileVersion
         * @description One stored version of a file.
         */
        FileVersion: {
            /** @description Version id. */
            id: components["schemas"]["FileVersionId"];
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /** @description Hash. */
            sha256: components["schemas"]["Sha256"];
            /** @description Bytes. */
            size: number;
            /**
             * @description Library ETag.
             * @default null
             */
            etag?: string | null;
            /**
             * Format: date-time
             * @description When stored.
             */
            created_at: string;
            /**
             * @description Who wrote it, if known.
             * @default null
             */
            author?: components["schemas"]["Actor"] | null;
            /**
             * @description Version label (e.g. change set id and employee).
             * @default null
             */
            label?: string | null;
            /**
             * @description Change set that wrote it, for AI applies.
             * @default null
             */
            change_set_id?: components["schemas"]["ChangeSetId"] | null;
        };
        /**
         * FileVersionId
         * @description Identifier of one stored version of a library file (prefix fv_).
         */
        FileVersionId: string;
        /**
         * FileVersionRef
         * @description One exact version of a library file.
         */
        FileVersionRef: {
            /** @description Library file. */
            file_id: components["schemas"]["FileId"];
            /** @description Version of that file. */
            version_id: components["schemas"]["FileVersionId"];
            /** @description Hash of the version's bytes. */
            sha256: components["schemas"]["Sha256"];
            /**
             * @description File name at that version, for display (server-filled).
             * @default null
             */
            name?: components["schemas"]["FileName"] | null;
            /**
             * @description Path relative to its attached folder at that version, for display (server-filled).
             * @default null
             */
            path?: components["schemas"]["LibraryPath"] | null;
        };
        /**
         * Finding
         * @description A discrepancy found by a rule, a declared check, a human edit or an AI employee.
         */
        Finding: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Finding id. */
            id: components["schemas"]["FindingId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Stable key: reruns update the same finding. */
            key: string;
            /**
             * @description Origin.
             * @enum {string}
             */
            source: "rule_exception" | "reconciliation" | "human_change" | "onboarding" | "ai_employee";
            /**
             * @description Rule, for rule exceptions.
             * @default null
             */
            rule_id?: components["schemas"]["RuleId"] | null;
            /**
             * @description Model version, for rule exceptions.
             * @default null
             */
            model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description Declared reconciliation check.
             * @default null
             */
            check_id?: string | null;
            /**
             * @description Reconciliation match rule.
             * @default null
             */
            match_rule_id?: string | null;
            /**
             * @description Severity.
             * @enum {string}
             */
            severity: "info" | "low" | "medium" | "high";
            /**
             * @description Status.
             * @enum {string}
             */
            status: "open" | "resolved" | "not_a_problem" | "closed_not_reproduced" | "waived";
            /** @description Title. */
            title: components["schemas"]["MessageTemplate"];
            /** @description Subject. */
            subject: components["schemas"]["FindingSubject"];
            /** @description Supporting citations. */
            citations?: components["schemas"]["CitationId"][];
            /**
             * @description Amount at stake.
             * @default null
             */
            amount?: components["schemas"]["Money"] | null;
            /** @description Who opened it. */
            opened_by: components["schemas"]["Actor"];
            /**
             * Format: date-time
             * @description First seen.
             */
            opened_at: string;
            /**
             * Format: date-time
             * @description Last reproduced.
             */
            last_seen_at: string;
            /**
             * @description Runs that reproduced it.
             * @default 1
             */
            run_count?: number;
            /**
             * @description Closed.
             * @default null
             */
            closed_at?: string | null;
            /**
             * @description Ruling.
             * @default null
             */
            ruling?: components["schemas"]["FindingRuling"] | null;
            /**
             * @description Ruling decision.
             * @default null
             */
            decision_id?: components["schemas"]["DecisionId"] | null;
        };
        /**
         * FindingId
         * @description Finding identifier (prefix fnd_).
         */
        FindingId: string;
        /**
         * FindingPage
         * @description A page of findings.
         */
        FindingPage: {
            /** @description Items. */
            items: components["schemas"]["Finding"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * FindingRuling
         * @description A person's ruling on a finding.
         */
        FindingRuling: {
            /**
             * @description Ruling.
             * @enum {string}
             */
            verdict: "fix_needed" | "not_a_problem" | "waive_rule";
            /** @description Who. */
            by: components["schemas"]["Actor"];
            /**
             * Format: date-time
             * @description When.
             */
            at: string;
            /**
             * @description Note.
             * @default null
             */
            note?: string | null;
        };
        /**
         * FindingRulingRequest
         * @description Rule on a finding.
         */
        FindingRulingRequest: {
            /**
             * @description Ruling.
             * @enum {string}
             */
            verdict: "fix_needed" | "not_a_problem" | "waive_rule";
            /**
             * @description Note.
             * @default null
             */
            note?: string | null;
        };
        /**
         * FindingSubject
         * @description What a finding is about.
         */
        FindingSubject: {
            /**
             * @description Workbook or document file.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /**
             * @description Version where found.
             * @default null
             */
            version_id?: components["schemas"]["FileVersionId"] | null;
            /**
             * @description Table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Row.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
            /** @description Cells. */
            cells?: components["schemas"]["CellAddress"][];
            /**
             * @description Document, for document-to-book findings.
             * @default null
             */
            document_sha256?: components["schemas"]["Sha256"] | null;
        };
        /**
         * Fingerprint
         * @description Fingerprint of a workbook package (X1).
         */
        Fingerprint: {
            /** @description Hash of the whole file. */
            sha256: components["schemas"]["Sha256"];
            /** @description Hash of every package part, by part name (e.g. xl/worksheets/sheet1.xml). */
            parts: {
                [key: string]: components["schemas"]["Sha256"];
            };
            /** @description Counts per sheet. */
            sheets: components["schemas"]["SheetCounts"][];
            /** @description Number of defined names. */
            defined_names: number;
            /** @description Number of external links. */
            external_links: number;
            /** @description Has a VBA project part. */
            has_macros: boolean;
            /**
             * @description Workbook structure protection on.
             * @default false
             */
            workbook_protected?: boolean;
        };
        /**
         * Flag
         * @description Normalisation flag slug. Known values: ambiguous_slash, mixed_digit_sets, persian_digits, arabic_digits, bidi_stripped, toman_converted, multiplier_applied, negative_parentheses, trailing_minus, unparseable, ambiguous_calendar, future_date, checksum_failed, lookalike_characters, half_space_removed.
         */
        Flag: string;
        /**
         * FolderId
         * @description Attached-folder identifier (prefix fld_).
         */
        FolderId: string;
        /**
         * FolderPath
         * @description A folder inside one of the desk's attached folders.
         */
        FolderPath: {
            /** @description Attached folder. */
            folder_id: components["schemas"]["FolderId"];
            /**
             * @description Path inside it; None for its root.
             * @default null
             */
            path?: components["schemas"]["LibraryPath"] | null;
        };
        /**
         * ForgeInstanceId
         * @description Registered Forge instance identifier (prefix fgi_).
         */
        ForgeInstanceId: string;
        /**
         * ForgeTriggerPayload
         * @description Body of the batched event posted to a desk's Forge trigger (B1). At most 256 KB, 120 per hour.
         */
        ForgeTriggerPayload: {
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Key; duplicates are ignored. */
            idempotency_key: string;
            /** @description Queued items. */
            items_waiting: number;
            /** @description Queued items per work-item kind. */
            by_kind?: {
                [key: string]: number;
            };
            /**
             * @description Oldest queued item.
             * @default null
             */
            oldest_at?: string | null;
            /** @description One line for the bot, e.g. '12 items need attention; call next_items'. */
            message: string;
        };
        /**
         * FormulaRegion
         * @description A run of cells carrying one relative formula (a node of the dependency graph).
         */
        FormulaRegion: {
            /** @description Region id. */
            id: components["schemas"]["Slug"];
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Cells of the region. */
            range: components["schemas"]["RangeRef"];
            /** @description The shared relative formula. */
            formula_r1c1: string;
            /** @description Number of formula cells. */
            cell_count: number;
            /**
             * @description Table the region lies in.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Column the region fills.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /** @description Ranges it reads (file_id set for other workbooks). */
            reads?: components["schemas"]["RangeAddress"][];
            /** @description Functions used, upper case without _xlfn. */
            functions?: string[];
            /**
             * @description Uses volatile functions (NOW, RAND, OFFSET ...).
             * @default false
             */
            volatile?: boolean;
            /**
             * @description Uses INDIRECT, OFFSET or unknown functions; references not resolvable.
             * @default false
             */
            dynamic?: boolean;
        };
        /**
         * FormulaUniformityRule
         * @description Every row of a calculated column carries the same relative (R1C1) formula.
         */
        FormulaUniformityRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "formula_uniformity";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Calculated column. */
            column_id: components["schemas"]["Slug"];
            /** @description The column's formula in R1C1 form. */
            formula_r1c1: string;
        };
        /**
         * GetExtractionRequest
         * @description get_extraction tool input: give extraction_id, or a document hash or file.
         */
        GetExtractionRequest: {
            /**
             * @description Extraction.
             * @default null
             */
            extraction_id?: components["schemas"]["ExtractionId"] | null;
            /**
             * @description Document hash.
             * @default null
             */
            document_sha256?: components["schemas"]["Sha256"] | null;
            /**
             * @description Document file (current version).
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
        };
        /**
         * GraphVerification
         * @description Check of the dependency graph against an engine's own precedent tracing.
         */
        GraphVerification: {
            /** @description Engine used. */
            engine: components["schemas"]["Engine"];
            /** @description Cells compared. */
            sampled_cells: number;
            /** @description Cells whose precedents differed. */
            mismatches: number;
            /**
             * Format: date-time
             * @description When it ran.
             */
            verified_at: string;
        };
        /**
         * Health
         * @description Service health.
         */
        Health: {
            /**
             * @description Status.
             * @enum {string}
             */
            status: "ok" | "degraded" | "down";
            /** @description Service version. */
            version: string;
            /** @description Contract version (CONTRACT_VERSION). */
            contract_version: string;
        };
        /**
         * HumanChange
         * @description A person's write to an onboarded workbook (H1).
         */
        HumanChange: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Id. */
            id: components["schemas"]["HumanChangeId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Previous version. */
            from_version: components["schemas"]["FileVersionRef"];
            /** @description New version. */
            to_version: components["schemas"]["FileVersionRef"];
            /** @description The person. */
            by: components["schemas"]["Actor"];
            /**
             * Format: date-time
             * @description When written.
             */
            at: string;
            /** @description Differing cells. */
            cells?: components["schemas"]["CellDiff"][];
            /**
             * @description Rows appended.
             * @default 0
             */
            rows_added?: number;
            /**
             * @description Structure changed (raises model drift).
             * @default false
             */
            structural?: boolean;
            /** @description Findings opened for new rule violations. */
            finding_ids?: components["schemas"]["FindingId"][];
            /** @description Waiting change sets marked for re-basing. */
            rebased_change_set_ids?: components["schemas"]["ChangeSetId"][];
        };
        /**
         * HumanChangeId
         * @description Human change identifier (prefix hch_).
         */
        HumanChangeId: string;
        /**
         * HygieneResult
         * @description One hygiene rule (X6 check_hygiene).
         */
        HygieneResult: {
            /**
             * @description Rule.
             * @enum {string}
             */
            rule: "protection_unchanged" | "no_new_external_links" | "no_new_macros" | "no_new_volatile_functions" | "no_data_leaking_functions" | "defined_names_intact";
            /** @description Passed. */
            ok: boolean;
            /** @description Offending cells. */
            addresses?: components["schemas"]["CellAddress"][];
            /**
             * @description Explanation.
             * @default null
             */
            detail?: string | null;
        };
        /**
         * IdentifierFieldValue
         * @description An identifier field value with its checksum result.
         */
        IdentifierFieldValue: {
            /**
             * @description Field value kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "identifier";
            /**
             * @description Identifier scheme.
             * @enum {string}
             */
            scheme: "iban" | "card" | "ir_national_id" | "uae_trn" | "invoice_number" | "other";
            /** @description Text as written. */
            raw: string;
            /** @description Normalised form (ASCII digits, no spaces) used for matching. */
            normalized: string;
            /**
             * @description Checksum or format result; None when the scheme has no check.
             * @default null
             */
            valid?: boolean | null;
        };
        /**
         * ImpactReport
         * @description Everything a change set affects, everywhere: direct cells, dependents in every sheet and linked
         *     workbook with before and after per engine, every rule re-checked, formula integrity, unresolved items.
         */
        ImpactReport: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Report id. */
            id: components["schemas"]["ImpactReportId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /**
             * @description Change set; None for a preview.
             * @default null
             */
            change_set_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * Format: date-time
             * @description When computed.
             */
            created_at: string;
            /** @description Workbooks changed, at their base versions. */
            base_files: components["schemas"]["FileVersionRef"][];
            /** @description Linked workbooks recalculated with them. */
            linked_files?: components["schemas"]["FileVersionRef"][];
            /** @description Model versions used. */
            model_versions?: components["schemas"]["ModelVersionId"][];
            /** @description Engine name to version. */
            engines?: {
                [key: string]: string;
            };
            /** @description Cells written. */
            direct?: components["schemas"]["DirectChange"][];
            /** @description Dependent formulas by workbook and sheet. */
            dependents?: components["schemas"]["DependentGroup"][];
            /** @description Rule results. */
            rules?: components["schemas"]["RuleResults"];
            /** @description Formula-integrity checks. */
            formula_integrity?: components["schemas"]["IntegrityResult"][];
            /** @description Unresolved items reached. */
            unresolved?: components["schemas"]["UnresolvedReach"][];
            /** @description Engine disagreements. */
            engine_disagreements?: components["schemas"]["EngineDisagreement"][];
            /** @description Cells no engine could compute (cached value removed). */
            uncomputed?: components["schemas"]["CellAddress"][];
            /** @description Counts. */
            summary: components["schemas"]["ImpactSummary"];
            /** @description True when the change cannot proceed (confirmed rule broken, new error value ...). */
            blocking: boolean;
            /** @description Blocking reasons and warnings. */
            reasons?: components["schemas"]["Reason"][];
        };
        /**
         * ImpactReportId
         * @description Impact report identifier (prefix imp_).
         */
        ImpactReportId: string;
        /**
         * ImpactSummary
         * @description Counts for the top of the impact tab.
         */
        ImpactSummary: {
            /** @description Cells written. */
            direct_cells: number;
            /** @description Dependent formula cells. */
            dependent_cells: number;
            /** @description Dependent cells whose value changed. */
            moved_cells: number;
            /** @description Workbooks with any change or moved value. */
            files_affected: number;
            /** @description Rules checked. */
            rules_checked: number;
            /** @description Rules newly violated. */
            newly_violated: number;
            /** @description Unresolved items reached. */
            unresolved: number;
            /** @description Cells where engines disagree. */
            engine_disagreements: number;
        };
        /**
         * InlineContent
         * @description File content sent inline (small generated reports).
         */
        InlineContent: {
            /**
             * @description Content kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "inline_base64";
            /** @description Media type, e.g. text/csv. */
            media_type: components["schemas"]["MediaType"];
            /** @description Base64 bytes, at most 10 MiB decoded. */
            data: string;
        };
        /**
         * InspectCell
         * @description One cell as seen by xlsx_inspect.
         */
        InspectCell: {
            /** @description Cell. */
            cell: components["schemas"]["CellRef"];
            /** @description Value. */
            value: components["schemas"]["CellValue"];
            /**
             * @description Formula (A1), if any.
             * @default null
             */
            formula?: string | null;
            /**
             * @description Number format.
             * @default null
             */
            number_format?: string | null;
            /**
             * @description Merged range it belongs to.
             * @default null
             */
            merged_in?: components["schemas"]["RangeRef"] | null;
            /**
             * @description Model table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Model column.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Has a comment.
             * @default false
             */
            has_comment?: boolean;
        };
        /**
         * InspectResult
         * @description xlsx_inspect output.
         */
        InspectResult: {
            /** @description Version inspected. */
            file: components["schemas"]["FileVersionRef"];
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Range inspected. */
            range: components["schemas"]["RangeRef"];
            /** @description Sheet is right-to-left. */
            rtl: boolean;
            /** @description Non-empty cells, row by row. */
            cells: components["schemas"]["InspectCell"][];
            /**
             * @description More cells exist than returned.
             * @default false
             */
            truncated?: boolean;
        };
        /**
         * InstructionEvidence
         * @description The value was given by a person. A bot only points at the stored record that holds the instruction;
         *     it never states who the person was or what they said. The server resolves the reference (it must belong
         *     to this desk and, for a decision, be answered), and stores who, what and when in ChangeSet.instructions.
         *     A work item must be one the proposing employee has claimed; a decision must belong to that work item or
         *     the employee's own ask_human. Every person cited this way is barred from approving the change set.
         */
        InstructionEvidence: {
            /**
             * @description Evidence kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "instruction";
            /**
             * @description Answered decision (ask_human answer) that gave it.
             * @default null
             */
            decision_id?: components["schemas"]["DecisionId"] | null;
            /**
             * @description Work item whose person-written instructions gave it (decision_id preferred).
             * @default null
             */
            work_item_id?: components["schemas"]["WorkItemId"] | null;
        } & ({
            /** @description Given. */
            decision_id: string;
        } | {
            /** @description Given. */
            work_item_id: string;
        });
        /**
         * IntegrityIssue
         * @description A formula-integrity problem at a cell.
         */
        IntegrityIssue: {
            /** @description Cell. */
            address: components["schemas"]["CellAddress"];
            /** @description Explanation. */
            detail: components["schemas"]["MessageTemplate"];
        };
        /**
         * IntegrityResult
         * @description One formula-integrity check.
         */
        IntegrityResult: {
            /**
             * @description Check.
             * @enum {string}
             */
            check: "no_formula_replaced" | "uniformity_kept" | "aggregation_covers_rows" | "no_reference_to_empty" | "no_new_error_value";
            /** @description Passed. */
            ok: boolean;
            /** @description Problems found. */
            issues?: components["schemas"]["IntegrityIssue"][];
        };
        /**
         * ItemStatus
         * @description Review state of a workbook-model item or rule. inferred: discovered, not yet reviewed;
         *     confirmed: a person accepted it (enforced, blocks violations); rejected: a person said it is
         *     wrong (ignored); waived: true but not enforced (kept for information).
         * @enum {string}
         */
        ItemStatus: "inferred" | "confirmed" | "rejected" | "waived";
        /**
         * JsonScalar
         * @description A JSON string, integer, boolean or null (exact decimals travel as strings).
         */
        JsonScalar: string | number | boolean | null;
        /**
         * KeyFigure
         * @description The figure a T3 approver must type; the expected value is never sent to the client.
         */
        KeyFigure: {
            /** @description What to type, e.g. the invoice total. */
            label: components["schemas"]["MessageTemplate"];
            /** @description Where the figure is in the change set. */
            selection: components["schemas"]["CellSelection"];
        };
        /**
         * KeyModel
         * @description A column combination that identifies a row.
         */
        KeyModel: {
            /** @description Key id. */
            id: components["schemas"]["Slug"];
            /** @description Key columns. */
            columns: components["schemas"]["Slug"][];
            /**
             * @description primary: used to address rows; candidate: alternative.
             * @enum {string}
             */
            kind: "primary" | "candidate";
            /** @description Share of rows whose key is unique in the base version. */
            unique_ratio: components["schemas"]["Ratio"];
            /**
             * @description Whether keys kept their rows across past versions.
             * @default null
             */
            stable_across_versions?: boolean | null;
            /**
             * @description Discovery confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
        };
        /**
         * Lang
         * @description User interface and text language: English, Persian (Farsi) or Arabic.
         * @enum {string}
         */
        Lang: "en" | "fa" | "ar";
        /**
         * LibraryAccounts
         * @description The desk's two library accounts (names only; credentials never leave the Desk service).
         */
        LibraryAccounts: {
            /** @description Account used for all AI reading. */
            read_account: string;
            /** @description Account that writes approved change sets. */
            applier_account: string;
        };
        /**
         * LibraryEntry
         * @description A file or folder in the desk's library.
         */
        LibraryEntry: {
            /** @description File id (also for folders). */
            file_id: components["schemas"]["FileId"];
            /**
             * @description Kind.
             * @enum {string}
             */
            kind: "file" | "folder";
            /** @description Name. */
            name: components["schemas"]["FileName"];
            /** @description Attached folder it lies in. */
            folder_id: components["schemas"]["FolderId"];
            /** @description Path relative to the attached folder, ending in name. */
            path: components["schemas"]["LibraryPath"];
            /**
             * @description Media type, for files.
             * @default null
             */
            media_type?: components["schemas"]["MediaType"] | null;
            /**
             * @description Bytes, for files.
             * @default null
             */
            size?: number | null;
            /**
             * Format: date-time
             * @description Last modification.
             */
            modified_at: string;
            /**
             * @description Current version.
             * @default null
             */
            version_id?: components["schemas"]["FileVersionId"] | null;
            /**
             * @description Library ETag.
             * @default null
             */
            etag?: string | null;
            /** @description Collaborative tags. */
            tags?: components["schemas"]["Tag"][];
            /**
             * @description A workbook with a model.
             * @default false
             */
            onboarded?: boolean;
        };
        /**
         * LibraryListRequest
         * @description library_list tool input.
         */
        LibraryListRequest: {
            /**
             * @description Attached folder; None lists the attached folders.
             * @default null
             */
            folder_id?: components["schemas"]["FolderId"] | null;
            /**
             * @description Path inside it; None for its root (needs folder_id).
             * @default null
             */
            path?: components["schemas"]["LibraryPath"] | null;
            /**
             * @description Include subfolders.
             * @default false
             */
            recursive?: boolean;
            /**
             * @description Cursor from a previous page.
             * @default null
             */
            cursor?: components["schemas"]["Cursor"] | null;
            /**
             * @description Entries.
             * @default 100
             */
            limit?: number;
        };
        /**
         * LibraryPage
         * @description A page of library entries.
         */
        LibraryPage: {
            /** @description Entries. */
            items: components["schemas"]["LibraryEntry"][];
            /**
             * @description Cursor for the next page.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * LibraryPath
         * @description Relative library path: '/'-separated segments (each a FileName), no leading or trailing '/', no empty, '.' or '..' segment, no backslash, no control character (U+0000-U+001F, U+007F-U+009F), no bidi embedding/override/isolate (U+202A-U+202E, U+2066-U+2069), Unicode NFC (non-NFC is rejected, never normalised), at most 1024 characters. Not a security boundary on its own: the server canonicalises it again and checks containment under the desk's folder root before any library access.
         */
        LibraryPath: string;
        /**
         * LibrarySearchRequest
         * @description library_search tool input.
         */
        LibrarySearchRequest: {
            /** @description Words to find in names and paths (any script). */
            query: string;
            /**
             * @description Limit to one attached folder.
             * @default null
             */
            folder_id?: components["schemas"]["FolderId"] | null;
            /** @description Limit to media types. */
            media_types?: components["schemas"]["MediaType"][];
            /**
             * @description Only files modified after.
             * @default null
             */
            modified_after?: string | null;
            /**
             * @description Results.
             * @default 20
             */
            limit?: number;
        };
        /**
         * Link
         * @description A relation between tables, within or across workbooks.
         */
        Link: {
            /** @description Link id. */
            id: components["schemas"]["Slug"];
            /**
             * @description formula_lookup: from lookup formulas; validation_list: from a data-validation list; value_inclusion: values of one column contained in another table's key.
             * @enum {string}
             */
            kind: "formula_lookup" | "validation_list" | "value_inclusion";
            /** @description Referencing side (e.g. PO_Lines supplier code). */
            source: components["schemas"]["LinkEnd"];
            /** @description Referenced side (e.g. Suppliers code). */
            target: components["schemas"]["LinkEnd"];
            /** @description True when source and target are in different workbooks. */
            cross_workbook: boolean;
            /**
             * @description Lookup function for formula links, e.g. XLOOKUP.
             * @default null
             */
            function?: string | null;
            /**
             * @description Share of source values found in the target.
             * @default null
             */
            coverage?: components["schemas"]["Ratio"] | null;
            /** @description Source values not found (at most 200 listed). */
            exceptions?: components["schemas"]["LinkException"][];
            /** @description Sample formulas or ranges supporting the link. */
            evidence?: string[];
            /**
             * @description Discovery confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
        };
        /**
         * LinkEnd
         * @description One end of a link: a table's columns, or a raw range when not in a table.
         */
        LinkEnd: {
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /**
             * @description Table, if the end lies in one.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /** @description Columns of the table. */
            column_ids?: components["schemas"]["Slug"][];
            /**
             * @description Range, when the end is not a table (e.g. a validation list).
             * @default null
             */
            range?: components["schemas"]["RangeAddress"] | null;
        };
        /**
         * LinkException
         * @description A value of the source side not found in the target side.
         */
        LinkException: {
            /**
             * @description Key of the source row.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
            /**
             * @description Source cell.
             * @default null
             */
            cell?: components["schemas"]["CellAddress"] | null;
            /** @description The value as written. */
            value: string;
            /**
             * @description orphan: no match; lookalike_mismatch: matches only after folding letters or digits (e.g. ي vs ی).
             * @enum {string}
             */
            kind: "orphan" | "lookalike_mismatch";
        };
        /**
         * LocalizedText
         * @description Text in one or more of the three interface languages. At least one language is present.
         */
        LocalizedText: {
            /**
             * @description English text.
             * @default null
             */
            en?: string | null;
            /**
             * @description Persian text.
             * @default null
             */
            fa?: string | null;
            /**
             * @description Arabic text.
             * @default null
             */
            ar?: string | null;
        };
        /**
         * LockState
         * @description Library lock and editor state of a file.
         */
        LockState: {
            /** @description Locked. */
            locked: boolean;
            /**
             * @description Lock owner.
             * @default null
             */
            locked_by?: string | null;
            /**
             * @description Open editor sessions.
             * @default 0
             */
            editing_sessions?: number;
        };
        /**
         * LookalikeNote
         * @description A change that looks identical but uses different characters.
         */
        LookalikeNote: {
            /**
             * @description Kind.
             * @enum {string}
             */
            kind: "arabic_persian_letters" | "digits_as_text" | "mixed_digit_sets" | "invisible_characters";
            /**
             * @description Which characters.
             * @default null
             */
            detail?: string | null;
        };
        /**
         * Me
         * @description The signed-in user.
         */
        Me: {
            /** @description User. */
            user: components["schemas"]["Principal"];
            /** @description Preferred language (from Nextcloud). */
            language: components["schemas"]["Lang"];
            /** @description Desks. */
            desks: components["schemas"]["DeskMembership"][];
            /**
             * @description May create desks.
             * @default true
             */
            can_create_desk?: boolean;
            /**
             * @description Sees all desks and quotas.
             * @default false
             */
            is_it_admin?: boolean;
        };
        /**
         * MediaType
         * @description Media type type/subtype in lower case without parameters, e.g. text/csv. Informational: the server sniffs content itself and never trusts this for handling.
         */
        MediaType: string;
        /**
         * MessageTemplate
         * @description A translatable message: a template key from the Desk app's catalogue plus parameters.
         *     The app renders it in the user's language using the workbook's own header names in params.
         */
        MessageTemplate: {
            /** @description Dotted template key, e.g. rule.row_arithmetic or finding.orphan_code. */
            key: string;
            /** @description Template parameters. Header names and values are given as written in the source. */
            params?: {
                [key: string]: components["schemas"]["JsonScalar"];
            };
        };
        /**
         * MetricValue
         * @description One measured figure, always labelled with its data kind.
         */
        MetricValue: {
            /**
             * @description Metric.
             * @enum {string}
             */
            name: "shadow_agreement" | "straight_through_rate" | "override_rate" | "mutation_catch_rate" | "canary_catch_rate" | "checker_disagreement_rate" | "reader_agreement" | "approval_time_median_s" | "fast_approval_share" | "after_the_fact_errors" | "unreconciled_items" | "proposals" | "applied" | "rejected_by_checks" | "tokens_per_task" | "gpu_seconds_per_task";
            /**
             * @description Value; None when the denominator is zero.
             * @default null
             */
            value?: number | null;
            /**
             * @description Numerator of a rate.
             * @default null
             */
            numerator?: number | null;
            /**
             * @description Denominator of a rate.
             * @default null
             */
            denominator?: number | null;
            /** @description Data kind; only production may be called accuracy. */
            data_kind: components["schemas"]["DataKind"];
            /**
             * @description Workbook scope.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /**
             * @description Task-type scope.
             * @default null
             */
            task_type?: components["schemas"]["TaskType"] | null;
            /**
             * @description Employee scope.
             * @default null
             */
            employee_id?: components["schemas"]["EmployeeId"] | null;
        };
        /**
         * ModelAlias
         * @description Model gateway alias (LiteLLM), by function.
         * @enum {string}
         */
        ModelAlias: "fast" | "build" | "deep" | "check" | "vlm" | "embed" | "rerank";
        /**
         * ModelChange
         * @description One added, removed or changed item between two model versions.
         */
        ModelChange: {
            /**
             * @description Kind of item.
             * @enum {string}
             */
            entity: "sheet" | "table" | "column" | "key" | "link" | "region" | "rule" | "unresolved" | "defined_name";
            /**
             * @description What happened.
             * @enum {string}
             */
            change: "added" | "removed" | "changed";
            /** @description Item id (slug, rule id or sheet name). */
            id: string;
            /**
             * @description Table the item belongs to.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /** @description Changed fields for 'changed'. */
            fields_changed?: string[];
            /**
             * @description Item before (its JSON), None when added.
             * @default null
             */
            before?: {
                [key: string]: unknown;
            } | null;
            /**
             * @description Item after (its JSON), None when removed.
             * @default null
             */
            after?: {
                [key: string]: unknown;
            } | null;
            /**
             * @description Plain-language summary.
             * @default null
             */
            summary?: components["schemas"]["MessageTemplate"] | null;
        };
        /**
         * ModelDiff
         * @description Difference between two model versions of one workbook (W7).
         */
        ModelDiff: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Older model version. */
            from_model: components["schemas"]["ModelVersionId"];
            /**
             * @description Newer model version; None for a candidate not yet saved.
             * @default null
             */
            to_model?: components["schemas"]["ModelVersionId"] | null;
            /** @description File version of the older model. */
            from_file_version: components["schemas"]["FileVersionId"];
            /** @description File version compared. */
            to_file_version: components["schemas"]["FileVersionId"];
            /**
             * @description rows_only: only rows added or changed (no new model version); additive: new columns, sheets, rules or links; structural: anything moved, removed or changed. additive and structural raise a drift decision.
             * @enum {string}
             */
            classification: "rows_only" | "additive" | "structural";
            /** @description Item changes. */
            changes?: components["schemas"]["ModelChange"][];
            /** @description Rule support changes. */
            support_changes?: components["schemas"]["SupportChange"][];
            /** @description Tables whose AI writes are held until the diff is accepted. */
            affected_tables?: components["schemas"]["Slug"][];
        };
        /**
         * ModelInfo
         * @description Which model produced something. Pinned so replay can compare like with like.
         */
        ModelInfo: {
            /** @description Gateway alias the call went through. */
            alias: components["schemas"]["ModelAlias"];
            /** @description Served model name, e.g. GLM-5.3-Flash. */
            model: string;
            /** @description Model family used for the checker-family rule, e.g. glm, qwen, deepseek, kimi, gemma. */
            family: string;
            /**
             * @description Hash of the served weights, when known.
             * @default null
             */
            weights_sha256?: components["schemas"]["Sha256"] | null;
            /**
             * @description Version tag of the prompt or step definition used.
             * @default null
             */
            prompt_version?: string | null;
        };
        /**
         * ModelItemReview
         * @description Review of one model item.
         */
        ModelItemReview: {
            /**
             * @description Item kind.
             * @enum {string}
             */
            entity: "table" | "column" | "key" | "link" | "rule" | "unresolved";
            /** @description Item id (slug or rule id). */
            id: string;
            /**
             * @description Table, for columns and keys.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Action.
             * @enum {string}
             */
            action: "confirm" | "reject" | "waive" | "edit";
            /**
             * @description New field values for edit (validated against the item's shape).
             * @default null
             */
            edit?: {
                [key: string]: unknown;
            } | null;
            /**
             * @description Note.
             * @default null
             */
            note?: string | null;
        };
        /**
         * ModelReviewRequest
         * @description Review model items; optionally confirm everything above a support threshold.
         */
        ModelReviewRequest: {
            /** @description Item reviews. */
            items?: components["schemas"]["ModelItemReview"][];
            /**
             * @description Confirm every inferred rule with support at or above this.
             * @default null
             */
            confirm_all_above?: components["schemas"]["Ratio"] | null;
            /**
             * @description Accept the model version (confirmation or drift) after these reviews.
             * @default false
             */
            accept_model?: boolean;
        };
        /**
         * ModelVersionId
         * @description Identifier of one workbook model version (prefix mv_).
         */
        ModelVersionId: string;
        /**
         * Money
         * @description An exact amount of money in a currency.
         */
        Money: {
            /** @description Amount in the currency's base unit. */
            value: components["schemas"]["DecimalStr"];
            /** @description ISO 4217 currency. */
            currency: components["schemas"]["Currency"];
        };
        /**
         * MoveOp
         * @description Move a file to another folder of the desk.
         */
        MoveOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "move";
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /** @description Destination folder. */
            to: components["schemas"]["FolderPath"];
            /**
             * @description Why, in a sentence.
             * @default null
             */
            note?: string | null;
        };
        /**
         * NextItemsRequest
         * @description next_items tool input: claim up to limit items for the calling employee.
         */
        NextItemsRequest: {
            /**
             * @description Items to claim.
             * @default 5
             */
            limit?: number;
            /** @description Only these kinds; empty for any. */
            kinds?: components["schemas"]["WorkItemKind"][];
        };
        /**
         * NumberFieldValue
         * @description A plain number (quantity, rate) field value.
         */
        NumberFieldValue: {
            /**
             * @description Field value kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "number";
            /** @description Text as written. */
            raw: string;
            /**
             * @description Parsed number, or None when unparseable.
             * @default null
             */
            value?: components["schemas"]["DecimalStr"] | null;
            /** @description Normalisation flags. */
            flags?: components["schemas"]["Flag"][];
        };
        /**
         * NumberValue
         * @description A numeric cell value.
         */
        NumberValue: {
            /**
             * @description Value type. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            type: "number";
            /** @description The number, exact, as a decimal string. */
            value: components["schemas"]["DecimalStr"];
        };
        /**
         * Op
         * @description An operation a bot may propose. Not available: inserting or deleting rows mid-sheet, formulas, restructuring, deleting anything.
         */
        Op: components["schemas"]["UpdateRowOp"] | components["schemas"]["SetCellOp"] | components["schemas"]["AppendRowsOp"] | components["schemas"]["AddFileOp"] | components["schemas"]["MoveOp"] | components["schemas"]["RenameOp"] | components["schemas"]["TagOp"];
        /**
         * OpResolution
         * @description Result of resolving operations (X6 resolve): either resolved ops or issues, never both.
         */
        OpResolution: {
            /** @description Resolved operations, when there are no issues. */
            resolved?: components["schemas"]["ResolvedOp"][];
            /** @description Issues (OpIssue); non-empty means nothing was resolved. */
            issues?: components["schemas"]["Reason"][];
        };
        /**
         * OpenFindingRequest
         * @description open_finding tool input.
         */
        OpenFindingRequest: {
            /** @description Title. */
            title: string;
            /** @description What is wrong and why. */
            detail: string;
            /**
             * @description Severity.
             * @enum {string}
             */
            severity: "info" | "low" | "medium" | "high";
            /** @description Subject. */
            subject: components["schemas"]["FindingSubject"];
            /** @description Supporting citations. */
            citations?: components["schemas"]["CitationId"][];
            /**
             * @description Amount at stake.
             * @default null
             */
            amount?: components["schemas"]["Money"] | null;
        };
        /**
         * PatchReport
         * @description What the surgical patcher did (X2).
         */
        PatchReport: {
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Hash of the patched copy. */
            output_sha256: components["schemas"]["Sha256"];
            /** @description Package parts rewritten. */
            parts_changed: string[];
            /** @description Cells written. */
            cells_written: number;
            /** @description Rows appended. */
            rows_appended: number;
            /** @description Table objects whose reference was extended. */
            tables_extended?: string[];
        };
        /**
         * PreviewResult
         * @description Result of preview_change_set: nothing is stored.
         */
        PreviewResult: {
            /** @description Op issues; when non-empty there is no impact report. */
            issues?: components["schemas"]["Reason"][];
            /**
             * @description Impact report when the ops resolve.
             * @default null
             */
            impact_report?: components["schemas"]["ImpactReport"] | null;
            /**
             * @description Tier it would get, before the checker.
             * @default null
             */
            tier_estimate?: components["schemas"]["Tier"] | null;
            /** @description Why. */
            tier_reasons?: components["schemas"]["Reason"][];
        };
        /**
         * Principal
         * @description A person or a directory group, as known to Keycloak.
         */
        Principal: {
            /** @description User or group. */
            kind: components["schemas"]["PrincipalKind"];
            /** @description Keycloak subject id for a user; group path or name for a group. */
            id: components["schemas"]["PrincipalRef"];
            /**
             * @description Name to show, in any script.
             * @default null
             */
            display_name?: string | null;
        };
        /**
         * PrincipalKind
         * @description A single user or a directory group (Active Directory through Keycloak).
         * @enum {string}
         */
        PrincipalKind: "user" | "group";
        /**
         * PrincipalRef
         * @description Keycloak subject id or group path, as stored by the server; no control characters.
         */
        PrincipalRef: string;
        /**
         * ProducedValue
         * @description What the AI produced.
         */
        ProducedValue: {
            /**
             * @description Value (text form).
             * @default null
             */
            value?: string | null;
            /**
             * @description Model.
             * @default null
             */
            model?: components["schemas"]["ModelInfo"] | null;
            /**
             * @description Reader.
             * @default null
             */
            reader?: components["schemas"]["ReaderInfo"] | null;
        };
        /**
         * Proof
         * @description Post-apply proof (X5 prove): only the planned cells differ.
         */
        Proof: {
            /** @description No violation. */
            ok: boolean;
            /** @description Violations. */
            violations?: components["schemas"]["ProofViolation"][];
        };
        /**
         * ProofViolation
         * @description One proof failure.
         */
        ProofViolation: {
            /**
             * @description Kind.
             * @enum {string}
             */
            kind: "extra_cell" | "missing_cell" | "formula_changed" | "style_changed" | "part_changed" | "count_changed" | "value_mismatch";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /**
             * @description Package part, if part-level.
             * @default null
             */
            part?: string | null;
            /**
             * @description Cell, if cell-level.
             * @default null
             */
            address?: components["schemas"]["CellAddress"] | null;
            /**
             * @description Expected (text form).
             * @default null
             */
            expected?: string | null;
            /**
             * @description Found (text form).
             * @default null
             */
            actual?: string | null;
        };
        /**
         * ProposeResult
         * @description Result of propose_change_set.
         */
        ProposeResult: {
            /** @description Created change set; validation continues asynchronously. */
            change_set_id: components["schemas"]["ChangeSetId"];
            /** @description State at return (usually validating). */
            state: components["schemas"]["ChangeSetState"];
            /** @description Issues found synchronously, if any. */
            issues?: components["schemas"]["Reason"][];
        };
        /**
         * ProposedValue
         * @description A value a bot proposes for one column or cell, with its evidence. The resolver parses it per the
         *     column's type and locale (N1-N3); unparseable or mismatching values become issues, never guesses.
         */
        ProposedValue: {
            /** @description The value. Numbers as decimal strings ("1250.75") or integers, dates as ISO (2026-03-01) or as written with the column's calendar, text as it should be stored. null clears an input cell. */
            value: string | number | boolean | null;
            /**
             * @description The value as it appears in the source, if different.
             * @default null
             */
            as_written?: string | null;
            /** @description Evidence; the evidence check rejects a new value without any. */
            evidence?: components["schemas"]["EvidenceRef"][];
        };
        /**
         * Quantity
         * @description One side of a cross_equality rule: a cell, an aggregate, or keyed column values.
         */
        Quantity: components["schemas"]["CellQuantity"] | components["schemas"]["AggregateQuantity"] | components["schemas"]["ColumnQuantity"];
        /**
         * RangeAddress
         * @description A cell range, whole column or whole row. file_id is absent when clear from context.
         */
        RangeAddress: {
            /**
             * @description Workbook, when not clear from context.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /** @description Worksheet name as in the workbook. */
            sheet: components["schemas"]["SheetName"];
            /** @description A1 range, e.g. B2:B1201, C:C or 5:5. */
            range: components["schemas"]["RangeRef"];
        };
        /**
         * RangeRef
         * @description A1 cell or range reference, whole column (A:C) or whole row (3:5).
         */
        RangeRef: string;
        /**
         * Ratio
         * @description Fraction in [0, 1].
         */
        Ratio: number;
        /**
         * ReaderEngine
         * @description Document reader: the PDF text layer, reader A (PaddleOCR-VL), reader B (Qwen-VL), reader C (ABBYY
         *     FineReader Engine), reader D (Tesseract), or a person who resolved a dispute.
         * @enum {string}
         */
        ReaderEngine: "text_layer" | "paddleocr_vl" | "qwen_vl" | "abbyy" | "tesseract" | "person";
        /**
         * ReaderInfo
         * @description Which document reader produced a reading.
         */
        ReaderInfo: {
            /** @description Reader engine. */
            engine: components["schemas"]["ReaderEngine"];
            /** @description Engine or model version string. */
            version: string;
            /** @description Independence family; two readers of one family do not count as independent. */
            family: string;
        };
        /**
         * ReaderRead
         * @description One reader's reading of one field.
         */
        ReaderRead: {
            /** @description The reader. */
            reader: components["schemas"]["ReaderInfo"];
            /**
             * @description What the reader read, as written; None if it read nothing.
             * @default null
             */
            raw?: string | null;
            /**
             * @description The reading after normalisation.
             * @default null
             */
            normalized?: string | null;
            /**
             * @description Whether it agrees with the accepted value; None if no value accepted.
             * @default null
             */
            agrees?: boolean | null;
        };
        /**
         * Reason
         * @description A machine-readable reason with optional location. Also used as the op issue shape (OpIssue).
         */
        Reason: {
            /** @description Reason code. */
            code: components["schemas"]["ReasonCode"];
            /** @description Short English explanation for logs and bots; the app translates by code. */
            message: string;
            /** @description Values the message refers to, e.g. threshold and actual. */
            params?: {
                [key: string]: components["schemas"]["JsonScalar"];
            };
            /**
             * @description Index of the operation in the change set this concerns, if any.
             * @default null
             */
            op_index?: number | null;
            /**
             * @description Index of the row within an append_rows operation, if any.
             * @default null
             */
            row_offset?: number | null;
            /**
             * @description Column of the workbook model this concerns, if any.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Cell this concerns, if any.
             * @default null
             */
            address?: components["schemas"]["CellAddress"] | null;
        };
        /**
         * ReasonCode
         * @description Machine-readable reason. Used for op issues, check failures, tier reasons, rejections and holds.
         *     The Desk app translates each code; adding a code is an additive contract change.
         * @enum {string}
         */
        ReasonCode: "unknown_file" | "file_not_in_desk" | "base_version_mismatch" | "workbook_not_onboarded" | "workbook_read_only_for_ai" | "model_not_confirmed" | "table_held_for_drift" | "unknown_table" | "unknown_column" | "unknown_key" | "duplicate_key" | "key_columns_missing" | "calculated_column" | "not_input_cell" | "formula_cell" | "merged_non_anchor" | "missing_sheet" | "type_mismatch" | "unparseable_value" | "calendar_mismatch" | "ambiguous_calendar" | "unit_mismatch" | "currency_mismatch" | "digit_set_mismatch" | "required_missing" | "op_not_allowed" | "folder_outside_desk" | "name_conflict" | "file_too_large" | "unsupported_media_type" | "patch_failed" | "proof_extra_cell" | "proof_missing_cell" | "proof_formula_changed" | "proof_style_changed" | "proof_part_changed" | "proof_count_changed" | "proof_value_mismatch" | "confirmed_rule_violated" | "unconfirmed_rule_warning" | "new_error_value" | "formula_replaced" | "uniformity_broken" | "aggregation_not_covering" | "reference_to_empty" | "unresolved_reached" | "engine_disagreement" | "uncomputed_cell" | "recalc_failed" | "linked_file_missing" | "protection_changed" | "new_external_link" | "new_macro" | "new_volatile_function" | "data_leaking_function" | "defined_names_changed" | "missing_evidence" | "citation_not_found" | "citation_value_mismatch" | "evidence_outside_desk" | "checker_disagrees" | "checker_cannot_tell" | "checker_failed" | "above_m1" | "above_m2" | "closed_period" | "bulk_above_n" | "shadow_workbook" | "autonomy_level" | "file_operation" | "file_changed_since_base" | "file_locked" | "file_open_in_editor" | "rebased" | "apply_failed" | "proof_failed_after_apply" | "employee_stopped" | "rate_limited" | "invalid_library_path" | "path_outside_folder" | "folder_access_denied" | "instruction_not_found" | "max_resubmissions" | "superseded" | "cancelled_by_person" | "lookalike_characters" | "digits_as_text" | "model_drift" | "after_the_fact_error" | "unreplayed_change" | "insufficient_evidence";
        /**
         * ReferentialRule
         * @description Every value of the columns exists in the target table's key.
         */
        ReferentialRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "referential";
            /** @description Referencing table. */
            table_id: components["schemas"]["Slug"];
            /** @description Referencing columns. */
            columns: components["schemas"]["Slug"][];
            /** @description Referenced table and key columns (file_id set when cross-workbook). */
            target: components["schemas"]["LinkEnd"];
            /**
             * @description Link of the model this rule was derived from.
             * @default null
             */
            link_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Compare exactly or by folded match key.
             * @default match_key
             * @enum {string}
             */
            match?: "exact" | "match_key";
        };
        /**
         * RenameOp
         * @description Rename a file in place.
         */
        RenameOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "rename";
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /** @description New file name. */
            new_name: components["schemas"]["FileName"];
            /**
             * @description Why, in a sentence.
             * @default null
             */
            note?: string | null;
        };
        /**
         * RequiredRule
         * @description Columns must be filled, optionally only when a condition holds.
         */
        RequiredRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "required";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Required columns. */
            columns: components["schemas"]["Slug"][];
            /**
             * @description Condition under which they are required, e.g. present(amount).
             * @default null
             */
            when?: components["schemas"]["Condition"] | null;
        };
        /**
         * ResolvedCell
         * @description One cell of an appended row.
         */
        ResolvedCell: {
            /** @description Cell in the appended row. */
            cell: components["schemas"]["CellRef"];
            /** @description Model column. */
            column_id: components["schemas"]["Slug"];
            /** @description Value to write. */
            value: components["schemas"]["CellValue"];
        };
        /**
         * ResolvedInstruction
         * @description Server-filled record of a person's instruction cited by a change set. Never accepted from a bot.
         */
        ResolvedInstruction: {
            /**
             * @description Decision it came from.
             * @default null
             */
            decision_id?: components["schemas"]["DecisionId"] | null;
            /**
             * @description Work item it came from.
             * @default null
             */
            work_item_id?: components["schemas"]["WorkItemId"] | null;
            /** @description The person, from the stored record. */
            by: components["schemas"]["Actor"];
            /** @description The instruction as stored, verbatim. */
            quote: string;
            /**
             * Format: date-time
             * @description When it was given.
             */
            at: string;
        };
        /**
         * ResolvedOp
         * @description Cell-level operation consumed by the surgical patcher (X2), produced by the resolver (X6).
         */
        ResolvedOp: components["schemas"]["WriteCellOp"] | components["schemas"]["AppendRowOp"];
        /**
         * RestoreFileOp
         * @description Service-only: restore a file to a pre-image (revert). Never accepted from a bot.
         */
        RestoreFileOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "restore_file";
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /** @description Evidence-store hash of the bytes to restore. */
            pre_image_sha256: components["schemas"]["Sha256"];
            /** @description Change set being reverted. */
            reverts: components["schemas"]["ChangeSetId"];
        };
        /**
         * RevertRequest
         * @description Request a revert of an applied change set.
         */
        RevertRequest: {
            /** @description Why. */
            reason: string;
        };
        /**
         * Review
         * @description A person's review of a model item.
         */
        Review: {
            /** @description Review state after this review. */
            status: components["schemas"]["ItemStatus"];
            /**
             * @description Who reviewed; absent while inferred.
             * @default null
             */
            by?: components["schemas"]["Actor"] | null;
            /**
             * @description When it was reviewed.
             * @default null
             */
            at?: string | null;
            /**
             * @description True if the person edited the item before confirming it.
             * @default false
             */
            edited?: boolean;
            /**
             * @description Free-text note by the reviewer.
             * @default null
             */
            note?: string | null;
        };
        /**
         * RoleAssignment
         * @description A role given to a person or group.
         */
        RoleAssignment: {
            /** @description Role. */
            role: components["schemas"]["DeskRole"];
            /** @description Person or group. */
            principal: components["schemas"]["Principal"];
        };
        /**
         * RolesUpdate
         * @description Replace the desk's roles (owners only).
         */
        RolesUpdate: {
            /** @description All role assignments. */
            roles: components["schemas"]["RoleAssignment"][];
        };
        /**
         * RowArithmeticRule
         * @description target column = expression over other columns of the same row, within tolerance.
         */
        RowArithmeticRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "row_arithmetic";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Column whose value the expression must equal. */
            target_column: components["schemas"]["Slug"];
            /** @description Expression over column ids, e.g. qty * unit_price. */
            expression: components["schemas"]["Expression"];
            /** @description Numeric tolerance. */
            tolerance?: components["schemas"]["Tolerance"];
        };
        /**
         * RowKey
         * @description Identifies one row of a table: key column id to the key value as written. Values are matched with N3 match keys (Persian/Arabic letters and digit sets folded), stored values are never changed.
         */
        RowKey: {
            [key: string]: string | number;
        };
        /**
         * Rule
         * @description A machine-checkable invariant of a workbook, discriminated by kind. Expressions and conditions use this grammar (no other syntax is accepted; W2 rejects malformed expressions at load):
         *
         *     expr      := term (("+" | "-") term)*
         *     term      := unary (("*" | "/") unary)*
         *     unary     := "-" unary | atom
         *     atom      := NUMBER | COLUMN | call | "(" expr ")"
         *     call      := FUNC "(" [expr ("," expr)*] ")"
         *     FUNC      := "round" | "abs" | "min" | "max" | "coalesce" | "prev"
         *     cond      := disj
         *     disj      := conj ("or" conj)*
         *     conj      := neg ("and" neg)*
         *     neg       := "not" neg | cmp | "present(" COLUMN ")" | "empty(" COLUMN ")" | "(" cond ")"
         *     cmp       := expr ("=" | "!=" | "<" | "<=" | ">" | ">=") expr | COLUMN "in" "[" STRING ("," STRING)* "]"
         *     NUMBER    := [0-9]+ ("." [0-9]+)?
         *     COLUMN    := [a-z][a-z0-9_]*        (a column id of the rule's table)
         *     STRING    := '"' any characters except '"' '"'
         *     prev(c)   is the value of column c in the previous row of the same partition (running_balance only).
         *     Evaluation is exact decimal arithmetic on normalised values; empty cells are 0 in expr and absent in present().
         */
        Rule: components["schemas"]["RowArithmeticRule"] | components["schemas"]["TotalCoverageRule"] | components["schemas"]["RunningBalanceRule"] | components["schemas"]["CrossEqualityRule"] | components["schemas"]["CheckCellRule"] | components["schemas"]["FormulaUniformityRule"] | components["schemas"]["UniqueRule"] | components["schemas"]["SequenceRule"] | components["schemas"]["ReferentialRule"] | components["schemas"]["DateOrderRule"] | components["schemas"]["StatusDomainRule"] | components["schemas"]["StatusTransitionRule"] | components["schemas"]["UnitConsistencyRule"] | components["schemas"]["RequiredRule"];
        /**
         * RuleId
         * @description Rule identifier (prefix rul_), derived from the rule's content so it survives re-discovery.
         */
        RuleId: string;
        /**
         * RuleOutcome
         * @description One rule's result in an impact report.
         */
        RuleOutcome: {
            /** @description Rule. */
            rule_id: components["schemas"]["RuleId"];
            /** @description Rule kind. */
            kind: string;
            /** @description Rule review state at the time. */
            status: components["schemas"]["ItemStatus"];
            /** @description Workbooks the rule spans. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Rule sentence. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Support before the change.
             * @default null
             */
            support_before?: components["schemas"]["Support"] | null;
            /** @description Support after the change. */
            support_after: components["schemas"]["Support"];
            /** @description New violations (newly_violated) or existing ones (pre_existing); empty otherwise. */
            violations?: components["schemas"]["RuleViolation"][];
            /**
             * @description blocks: confirmed rule newly violated; warns: unconfirmed rule (>= 99% support) newly violated.
             * @enum {string}
             */
            effect: "blocks" | "warns" | "none";
        };
        /**
         * RuleResults
         * @description Every rule of every affected and linked workbook, split by outcome.
         */
        RuleResults: {
            /** @description Rules that hold before and after. */
            held?: components["schemas"]["RuleOutcome"][];
            /** @description Rules the change breaks. */
            newly_violated?: components["schemas"]["RuleOutcome"][];
            /** @description Rules the change repairs. */
            newly_satisfied?: components["schemas"]["RuleOutcome"][];
            /** @description Violations that existed before and still exist. */
            pre_existing?: components["schemas"]["RuleOutcome"][];
        };
        /**
         * RuleSource
         * @description Where a rule was mined from.
         */
        RuleSource: {
            /**
             * @description Source kind.
             * @enum {string}
             */
            kind: "formula" | "data_fit" | "version_history" | "link" | "validation_list" | "label" | "person";
            /**
             * @description Evidence, e.g. the formula or the label text.
             * @default null
             */
            detail?: string | null;
            /** @description Formula regions it was derived from. */
            region_ids?: components["schemas"]["Slug"][];
        };
        /**
         * RuleViolation
         * @description One place where a rule does not hold.
         */
        RuleViolation: {
            /**
             * @description Table of the row, if row-based.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Key of the row, if the table has one.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
            /**
             * @description Sheet row number (1-based), for display and when there is no key.
             * @default null
             */
            row?: number | null;
            /** @description Cells involved. */
            cells?: components["schemas"]["CellAddress"][];
            /**
             * @description Value the rule expects, if it computes one.
             * @default null
             */
            expected?: components["schemas"]["CellValue"] | null;
            /**
             * @description Value found.
             * @default null
             */
            actual?: components["schemas"]["CellValue"] | null;
            /**
             * @description Explanation, e.g. the transition that is not allowed.
             * @default null
             */
            detail?: components["schemas"]["MessageTemplate"] | null;
        };
        /**
         * RunningBalanceRule
         * @description balance = expression of the previous balance and this row's movements, per partition and order.
         */
        RunningBalanceRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "running_balance";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Balance column. */
            balance_column: components["schemas"]["Slug"];
            /** @description Expression using prev(column), e.g. prev(balance) + debit - credit. */
            expression: components["schemas"]["Expression"];
            /** @description Columns that separate independent balances, e.g. supplier code. */
            partition_by?: components["schemas"]["Slug"][];
            /** @description Columns giving row order; empty means sheet order. */
            order_by?: components["schemas"]["Slug"][];
            /**
             * @description Balance before the first row, if not zero.
             * @default null
             */
            opening_balance?: components["schemas"]["DecimalStr"] | null;
            /** @description Numeric tolerance. */
            tolerance?: components["schemas"]["Tolerance"];
        };
        /**
         * SelfTestStep
         * @description One step of the engine self-test.
         */
        SelfTestStep: {
            /** @description Whether it passed. */
            ok: boolean;
            /**
             * @description What failed.
             * @default null
             */
            detail?: string | null;
        };
        /**
         * SequenceRule
         * @description Values of a column increase in row order, optionally without gaps, optionally with a pattern.
         */
        SequenceRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "sequence";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Sequenced column. */
            column_id: components["schemas"]["Slug"];
            /**
             * @description Required order.
             * @enum {string}
             */
            order: "increasing" | "strictly_increasing";
            /**
             * @description Whether numeric gaps are allowed.
             * @default true
             */
            gaps_allowed?: boolean;
            /**
             * @description Pattern with {n} for the number, e.g. PO-{n}.
             * @default null
             */
            pattern?: string | null;
            /** @description Columns separating independent sequences. */
            partition_by?: components["schemas"]["Slug"][];
        };
        /**
         * SetCellOp
         * @description Set one input cell outside any table (e.g. a parameter cell).
         */
        SetCellOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "set_cell";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Cell; must be an input cell. */
            cell: components["schemas"]["CellRef"];
            /** @description New value. */
            value: components["schemas"]["ProposedValue"];
            /**
             * @description Why, in a sentence.
             * @default null
             */
            note?: string | null;
        };
        /**
         * Sha256
         * @description Lower-case hex SHA-256 of exact bytes.
         */
        Sha256: string;
        /**
         * ShadowCell
         * @description One compared cell.
         */
        ShadowCell: {
            /** @description Column. */
            column_id: components["schemas"]["Slug"];
            /**
             * @description Cell the person wrote.
             * @default null
             */
            address?: components["schemas"]["CellAddress"] | null;
            /**
             * @description AI's proposed value.
             * @default null
             */
            ai_value?: components["schemas"]["CellValue"] | null;
            /**
             * @description Person's value.
             * @default null
             */
            human_value?: components["schemas"]["CellValue"] | null;
            /** @description Equal after normalisation. */
            equal: boolean;
        };
        /**
         * ShadowComparison
         * @description A shadow proposal compared with what a person actually entered (V2).
         */
        ShadowComparison: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Id. */
            id: components["schemas"]["ShadowComparisonId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Task type. */
            task_type: components["schemas"]["TaskType"];
            /**
             * @description Whether both sides exist for this document and row.
             * @enum {string}
             */
            match: "matched" | "ai_only" | "human_only";
            /**
             * @description Shadow change set.
             * @default null
             */
            change_set_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description Human change.
             * @default null
             */
            human_change_id?: components["schemas"]["HumanChangeId"] | null;
            /**
             * @description Source document.
             * @default null
             */
            document_sha256?: components["schemas"]["Sha256"] | null;
            /**
             * @description Table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Row.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
            /** @description Compared cells. */
            cells?: components["schemas"]["ShadowCell"][];
            /** @description Cells compared. */
            compared: number;
            /** @description Cells equal. */
            agreed: number;
            /**
             * @description From a candidate model running beside the incumbent.
             * @default false
             */
            candidate?: boolean;
            /**
             * @description Model of the proposal.
             * @default null
             */
            model?: components["schemas"]["ModelInfo"] | null;
            /**
             * @description Optional disagreement question.
             * @default null
             */
            question_decision_id?: components["schemas"]["DecisionId"] | null;
            /**
             * Format: date-time
             * @description Created.
             */
            created_at: string;
        };
        /**
         * ShadowComparisonId
         * @description Shadow comparison identifier (prefix shc_).
         */
        ShadowComparisonId: string;
        /**
         * ShadowComparisonPage
         * @description A page of shadow comparisons.
         */
        ShadowComparisonPage: {
            /** @description Items. */
            items: components["schemas"]["ShadowComparison"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * SheetCounts
         * @description Per-sheet counts of the fingerprint.
         */
        SheetCounts: {
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Non-empty cells. */
            cells: number;
            /** @description Formula cells. */
            formulas: number;
            /** @description Cells holding an error value. */
            errors: number;
            /** @description Merged ranges. */
            merges: number;
            /** @description Data-validation ranges. */
            validations: number;
            /** @description Conditional-format ranges. */
            conditional_formats: number;
            /** @description Table objects. */
            tables: number;
            /** @description Charts. */
            charts: number;
            /** @description Pivot tables. */
            pivots: number;
            /** @description Images. */
            images: number;
            /** @description Comments and notes. */
            comments: number;
            /** @description Hyperlinks. */
            hyperlinks: number;
        };
        /**
         * SheetModel
         * @description One worksheet.
         */
        SheetModel: {
            /** @description Sheet name as in the workbook. */
            name: components["schemas"]["SheetName"];
            /** @description 0-based position. */
            index: number;
            /**
             * @description Visibility.
             * @enum {string}
             */
            state: "visible" | "hidden" | "very_hidden";
            /** @description Right-to-left sheet view; the patcher never changes it. */
            rtl: boolean;
            /**
             * @description Used range, None for an empty sheet.
             * @default null
             */
            used_range?: components["schemas"]["RangeRef"] | null;
            /**
             * @description Sheet protection on.
             * @default false
             */
            protected?: boolean;
            /** @description Tables on this sheet. */
            table_ids?: components["schemas"]["Slug"][];
        };
        /**
         * SheetName
         * @description Worksheet name exactly as in the workbook (any script, at most 31 characters).
         */
        SheetName: string;
        /**
         * Slug
         * @description Model-local identifier: ASCII lower-case slug, stable across model versions while the item is unchanged.
         */
        Slug: string;
        /**
         * StateTransition
         * @description One state change of a change set.
         */
        StateTransition: {
            /**
             * @description State before; None at creation.
             * @default null
             */
            from_state?: components["schemas"]["ChangeSetState"] | null;
            /** @description State after. */
            to_state: components["schemas"]["ChangeSetState"];
            /**
             * Format: date-time
             * @description When.
             */
            at: string;
            /** @description Who or what. */
            by: components["schemas"]["Actor"];
            /** @description Why. */
            reasons?: components["schemas"]["Reason"][];
        };
        /**
         * StatusDomainRule
         * @description A status column takes one of a fixed set of values.
         */
        StatusDomainRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "status_domain";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Status column. */
            column_id: components["schemas"]["Slug"];
            /** @description Allowed values as written. */
            values: string[];
            /**
             * @description Compare exactly or by folded match key.
             * @default match_key
             * @enum {string}
             */
            match?: "exact" | "match_key";
        };
        /**
         * StatusTransition
         * @description One allowed status change between consecutive versions.
         */
        StatusTransition: {
            /** @description Status before, as written. */
            from_state: string;
            /** @description Status after, as written. */
            to_state: string;
        };
        /**
         * StatusTransitionRule
         * @description A row's status changes only along allowed transitions between workbook versions.
         */
        StatusTransitionRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "status_transition";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Status column. */
            column_id: components["schemas"]["Slug"];
            /** @description Columns identifying the row across versions. */
            key_columns: components["schemas"]["Slug"][];
            /** @description States in their natural order. */
            states: string[];
            /** @description Allowed transitions. */
            allowed: components["schemas"]["StatusTransition"][];
            /**
             * @description Whether staying in the same state is allowed.
             * @default true
             */
            allow_unchanged?: boolean;
        };
        /**
         * StopRequest
         * @description Stop or resume an AI employee.
         */
        StopRequest: {
            /**
             * @description Why.
             * @default null
             */
            reason?: string | null;
        };
        /**
         * SubjectRef
         * @description The object an event is about.
         */
        SubjectRef: {
            /**
             * @description Kind.
             * @enum {string}
             */
            kind: "change_set" | "decision" | "finding" | "file" | "workbook_model" | "desk" | "employee" | "extraction" | "work_item" | "human_change" | "audit";
            /** @description Its id. */
            id: string;
        };
        /**
         * Support
         * @description How often a rule or link holds: rows (or cells) where it held out of those tested.
         */
        Support: {
            /** @description Number of tested rows where it held. */
            held: number;
            /** @description Number of rows tested. */
            tested: number;
        };
        /**
         * SupportChange
         * @description Change of a rule's support between versions.
         */
        SupportChange: {
            /** @description Rule. */
            rule_id: components["schemas"]["RuleId"];
            /** @description Support before. */
            before: components["schemas"]["Support"];
            /** @description Support after. */
            after: components["schemas"]["Support"];
        };
        /**
         * TableHold
         * @description AI writes to a table are held (model drift not yet accepted).
         */
        TableHold: {
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Why. */
            reason: components["schemas"]["Reason"];
            /**
             * @description Drift decision.
             * @default null
             */
            decision_id?: components["schemas"]["DecisionId"] | null;
        };
        /**
         * TableModel
         * @description One table region on a sheet.
         */
        TableModel: {
            /** @description Table id, stable across versions; what bots use to address the table. */
            id: components["schemas"]["Slug"];
            /** @description Table name: the Excel table object name, or the sheet name plus position. */
            name: string;
            /** @description Sheet holding the table. */
            sheet: components["schemas"]["SheetName"];
            /** @description Whole table range including headers and totals, in the base version. */
            range: components["schemas"]["RangeRef"];
            /** @description Sheet row numbers of header rows. */
            header_rows: number[];
            /** @description First data row (sheet row number). */
            first_data_row: number;
            /** @description Last data row (sheet row number); first_data_row - 1 when empty. */
            last_data_row: number;
            /** @description Sheet row numbers of totals rows. */
            totals_rows?: number[];
            /**
             * @description Excel table object (ListObject) name, if the region is one.
             * @default null
             */
            table_object?: string | null;
            /**
             * @description Found from a table part or inferred from cells.
             * @enum {string}
             */
            source: "table_object" | "inferred";
            /** @description Columns left to right. */
            columns: components["schemas"]["ColumnModel"][];
            /** @description Keys; at most one primary. */
            keys?: components["schemas"]["KeyModel"][];
            /** @description Number of data rows. */
            row_count: number;
            /**
             * @description Model-written name in the users' languages.
             * @default null
             */
            display_name?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Discovery confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
        };
        /**
         * Tag
         * @description Collaborative tag: 1-64 characters, no control or bidi-control character, Unicode NFC.
         */
        Tag: string;
        /**
         * TagOp
         * @description Add or remove collaborative tags on a file.
         */
        TagOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "tag";
            /** @description File. */
            file_id: components["schemas"]["FileId"];
            /** @description Tags to add. */
            add?: components["schemas"]["Tag"][];
            /** @description Tags to remove. */
            remove?: components["schemas"]["Tag"][];
            /**
             * @description Why, in a sentence.
             * @default null
             */
            note?: string | null;
        };
        /**
         * TaskType
         * @description Kind of work, used for autonomy per workbook and task type, e.g. invoice_entry, filing.
         */
        TaskType: string;
        /**
         * TextFieldValue
         * @description A text field value.
         */
        TextFieldValue: {
            /**
             * @description Field value kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "text";
            /** @description The text as written. */
            value: string;
        };
        /**
         * TextValue
         * @description A text cell value, exactly as stored (digits and letters untouched).
         */
        TextValue: {
            /**
             * @description Value type. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            type: "text";
            /** @description The text as stored. */
            value: string;
        };
        /**
         * Threshold
         * @description Materiality thresholds: M1 (T1 ceiling), M2 (T3 floor), N (bulk cells for T3).
         */
        Threshold: {
            /** @description Scope. */
            scope: components["schemas"]["ThresholdScope"];
            /**
             * @description Values below M1 may be T1.
             * @default null
             */
            m1?: components["schemas"]["DecimalStr"] | null;
            /**
             * @description Values at or above M2 are T3.
             * @default null
             */
            m2?: components["schemas"]["DecimalStr"] | null;
            /**
             * @description Change sets touching more than N cells are T3.
             * @default null
             */
            bulk_n?: number | null;
            /**
             * @description Currency of m1 and m2.
             * @default null
             */
            currency?: components["schemas"]["Currency"] | null;
            /**
             * @description Set by the owner, or derived (M2 = 95th percentile, N = 50).
             * @enum {string}
             */
            source: "owner" | "derived";
            /**
             * Format: date-time
             * @description Last change.
             */
            updated_at: string;
        };
        /**
         * ThresholdScope
         * @description What a threshold applies to; absent fields widen the scope.
         */
        ThresholdScope: {
            /**
             * @description Workbook.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /**
             * @description Table.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Column.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
        };
        /**
         * ThresholdsUpdate
         * @description Replace owner-set thresholds.
         */
        ThresholdsUpdate: {
            /** @description Thresholds. */
            thresholds: components["schemas"]["Threshold"][];
        };
        /**
         * Tier
         * @description Risk tier of a change set. T0: applied then sampled; T1: batch review; T2: one approver;
         *     T3: two approvers and a typed key figure.
         * @enum {string}
         */
        Tier: "T0" | "T1" | "T2" | "T3";
        /**
         * TimelineEntry
         * @description One entry of a file's timeline.
         */
        TimelineEntry: {
            /**
             * Format: date-time
             * @description When.
             */
            at: string;
            /**
             * @description Kind.
             * @enum {string}
             */
            kind: "version" | "human_change" | "change_set_applied" | "revert" | "model_version";
            /**
             * @description File version.
             * @default null
             */
            version_id?: components["schemas"]["FileVersionId"] | null;
            /**
             * @description Human change.
             * @default null
             */
            human_change_id?: components["schemas"]["HumanChangeId"] | null;
            /**
             * @description Change set.
             * @default null
             */
            change_set_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description Model version.
             * @default null
             */
            model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description Who.
             * @default null
             */
            actor?: components["schemas"]["Actor"] | null;
        };
        /**
         * TimelinePage
         * @description A page of timeline entries, newest first.
         */
        TimelinePage: {
            /** @description Items. */
            items: components["schemas"]["TimelineEntry"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * Tolerance
         * @description Numeric tolerance: a comparison holds when |a - b| <= max(absolute, relative * |b|).
         */
        Tolerance: {
            /**
             * @description Absolute tolerance.
             * @default 0
             */
            absolute?: components["schemas"]["DecimalStr"];
            /**
             * @description Relative tolerance as a fraction, e.g. 0.0001.
             * @default 0
             */
            relative?: components["schemas"]["DecimalStr"];
        };
        /**
         * TotalCoverageRule
         * @description A total cell aggregates a column and its range covers every data row, including appended rows.
         */
        TotalCoverageRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "total_coverage";
            /** @description The total cell. */
            total: components["schemas"]["CellAddress"];
            /** @description Aggregated table. */
            table_id: components["schemas"]["Slug"];
            /** @description Aggregated column. */
            column_id: components["schemas"]["Slug"];
            /**
             * @description Aggregation function.
             * @enum {string}
             */
            function: "sum" | "sumifs" | "count" | "countifs" | "subtotal" | "average" | "aggregate";
            /** @description Criteria columns for the IFS forms. */
            criteria_columns?: components["schemas"]["Slug"][];
            /** @description Numeric tolerance. */
            tolerance?: components["schemas"]["Tolerance"];
        };
        /**
         * UniqueRule
         * @description The column combination is unique across rows.
         */
        UniqueRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "unique";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Columns that together must be unique. */
            columns: components["schemas"]["Slug"][];
            /**
             * @description Compare exactly or by folded match key.
             * @default match_key
             * @enum {string}
             */
            match?: "exact" | "match_key";
        };
        /**
         * UnitConsistencyRule
         * @description Columns use one currency or unit, or a selector column says which.
         */
        UnitConsistencyRule: {
            /** @description Rule id, stable while the rule's content is unchanged. */
            id: components["schemas"]["RuleId"];
            /** @description Workbooks the rule spans; more than one for cross-workbook rules. The first is the rule's home. */
            file_ids: components["schemas"]["FileId"][];
            /** @description Review state; only confirmed rules block changes. */
            status: components["schemas"]["ItemStatus"];
            /** @description Rows where it held out of rows tested, in the model's base version. */
            support: components["schemas"]["Support"];
            /** @description Places where it does not hold in the base version (at most 200 listed). */
            exceptions?: components["schemas"]["RuleViolation"][];
            /**
             * @description Total number of exceptions, including those not listed.
             * @default 0
             */
            exception_count?: number;
            /** @description Where it was mined from. */
            source: components["schemas"]["RuleSource"];
            /** @description Plain-language sentence key and params (header names as written) for RuleSentence rendering. */
            template: components["schemas"]["MessageTemplate"];
            /**
             * @description Model-written sentence in the users' languages, display only.
             * @default null
             */
            text?: components["schemas"]["LocalizedText"] | null;
            /**
             * @description Miner's confidence.
             * @default 1
             */
            confidence?: components["schemas"]["Ratio"];
            /**
             * @description Latest review.
             * @default null
             */
            review?: components["schemas"]["Review"] | null;
            /**
             * @description Rule kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "unit_consistency";
            /** @description Table. */
            table_id: components["schemas"]["Slug"];
            /** @description Amount columns. */
            column_ids: components["schemas"]["Slug"][];
            /**
             * @description Expected currency, if fixed.
             * @default null
             */
            currency?: components["schemas"]["Currency"] | null;
            /**
             * @description Expected display unit, e.g. rial or toman, if fixed.
             * @default null
             */
            unit?: string | null;
            /**
             * @description Column that selects the currency per row, if any.
             * @default null
             */
            selector_column?: components["schemas"]["Slug"] | null;
        };
        /**
         * UnresolvedItem
         * @description Something the model could not resolve. Any change that could reach it goes to T3.
         */
        UnresolvedItem: {
            /** @description Item id. */
            id: components["schemas"]["Slug"];
            /**
             * @description What could not be resolved.
             * @enum {string}
             */
            kind: "indirect" | "offset" | "macro" | "addin_function" | "unknown_function" | "missing_linked_file" | "external_data_connection" | "pivot_source" | "other";
            /** @description Where it is. */
            location: components["schemas"]["RangeAddress"];
            /**
             * @description The formula, if any.
             * @default null
             */
            formula?: string | null;
            /** @description Conservative set of ranges it might read. */
            reach?: components["schemas"]["RangeAddress"][];
            /**
             * @description True when its reach cannot be bounded at all.
             * @default false
             */
            reaches_everything?: boolean;
            /**
             * @description Explanation.
             * @default null
             */
            detail?: string | null;
        };
        /**
         * UnresolvedReach
         * @description An unresolved item the change could reach.
         */
        UnresolvedReach: {
            /** @description The unresolved item. */
            item: components["schemas"]["UnresolvedItem"];
            /** @description Changed cells that may reach it. */
            reached_from?: components["schemas"]["CellAddress"][];
        };
        /**
         * UpdateRowOp
         * @description Change input columns of one row, addressed by table and key.
         */
        UpdateRowOp: {
            /**
             * @description Operation kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            op: "update_row";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Table id from the workbook model. */
            table: components["schemas"]["Slug"];
            /** @description Key of the row (primary key columns). */
            key: components["schemas"]["RowKey"];
            /** @description New values by input column id. */
            values: {
                [key: string]: components["schemas"]["ProposedValue"];
            };
            /**
             * @description Why, in a sentence.
             * @default null
             */
            note?: string | null;
        };
        /**
         * ValueSource
         * @description Where a cell value came from: cached in the file, or recalculated by an engine.
         * @enum {string}
         */
        ValueSource: "cached" | "libreoffice" | "aspose";
        /**
         * ValueVerdict
         * @description The checker's verdict on one proposed value.
         */
        ValueVerdict: {
            /** @description Operation. */
            op_index: number;
            /**
             * @description Row within append_rows.
             * @default null
             */
            row_offset?: number | null;
            /**
             * @description Column (None for set_cell).
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Proposed value (text form).
             * @default null
             */
            proposed?: string | null;
            /**
             * @description Verdict.
             * @enum {string}
             */
            verdict: "agree" | "disagree" | "cannot_tell";
            /**
             * @description Value the checker derived from the source.
             * @default null
             */
            checker_value?: string | null;
            /**
             * @description Short reason.
             * @default null
             */
            note?: string | null;
        };
        /**
         * WorkItem
         * @description A unit of work for an AI employee, pulled with next_items.
         */
        WorkItem: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Item id. */
            id: components["schemas"]["WorkItemId"];
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Kind. */
            kind: components["schemas"]["WorkItemKind"];
            /**
             * @description Status.
             * @enum {string}
             */
            status: "queued" | "claimed" | "done" | "skipped" | "needs_person";
            /** @description 0 (highest) to 9. */
            priority: number;
            /**
             * @description Role expected to handle it.
             * @default null
             */
            role?: components["schemas"]["AiRole"] | null;
            /** @description Title. */
            title: components["schemas"]["MessageTemplate"];
            /**
             * @description Instructions for the bot (English).
             * @default null
             */
            instructions?: string | null;
            /** @description Referenced objects. */
            refs?: components["schemas"]["WorkRefs"];
            /**
             * @description Claiming employee.
             * @default null
             */
            claimed_by?: components["schemas"]["EmployeeId"] | null;
            /**
             * @description Claim expiry; then the item returns to the queue.
             * @default null
             */
            claim_expires_at?: string | null;
            /**
             * Format: date-time
             * @description Created.
             */
            created_at: string;
        };
        /**
         * WorkItemId
         * @description Work item identifier (prefix itm_).
         */
        WorkItemId: string;
        /**
         * WorkItemKind
         * @description Kind of work item.
         * @enum {string}
         */
        WorkItemKind: "document_received" | "extraction_ready" | "entry_needed" | "change_set_rejected" | "decision_returned" | "finding_to_investigate" | "reconciliation_leftover" | "question_answered" | "report_due" | "other";
        /**
         * WorkItemList
         * @description Claimed items.
         */
        WorkItemList: {
            /** @description Items, highest priority first. */
            items: components["schemas"]["WorkItem"][];
        };
        /**
         * WorkRefs
         * @description Objects a work item or question refers to.
         */
        WorkRefs: {
            /**
             * @description File.
             * @default null
             */
            file_id?: components["schemas"]["FileId"] | null;
            /**
             * @description Document.
             * @default null
             */
            document_sha256?: components["schemas"]["Sha256"] | null;
            /**
             * @description Extraction.
             * @default null
             */
            extraction_id?: components["schemas"]["ExtractionId"] | null;
            /**
             * @description Change set.
             * @default null
             */
            change_set_id?: components["schemas"]["ChangeSetId"] | null;
            /**
             * @description Finding.
             * @default null
             */
            finding_id?: components["schemas"]["FindingId"] | null;
            /**
             * @description Decision.
             * @default null
             */
            decision_id?: components["schemas"]["DecisionId"] | null;
        };
        /**
         * WorkbookEvidence
         * @description The value is copied from another workbook cell. The server resolves the version's hash, name and path.
         */
        WorkbookEvidence: {
            /**
             * @description Evidence kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "workbook";
            /** @description Source workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Source workbook version (from checkout or file_info). */
            version_id: components["schemas"]["FileVersionId"];
            /** @description Source sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Source cell. */
            cell: components["schemas"]["CellRef"];
        };
        /**
         * WorkbookModel
         * @description The discovered and confirmed definition of one workbook version: tables, columns, keys, links,
         *     dependency graph summary, rules, unresolved items, self-test and compatibility. Immutable per version.
         */
        WorkbookModel: {
            /**
             * @description Contract schema version of this document.
             * @default 1
             * @constant
             */
            schema_version?: 1;
            /** @description Model version id. */
            id: components["schemas"]["ModelVersionId"];
            /** @description 1 for the first model of the file, then increasing. */
            version_number: number;
            /**
             * @description Model version this one replaces.
             * @default null
             */
            previous_id?: components["schemas"]["ModelVersionId"] | null;
            /** @description Desk. */
            desk_id: components["schemas"]["DeskId"];
            /** @description Workbook version the model describes. */
            file: components["schemas"]["FileVersionRef"];
            /**
             * @description draft: awaiting the owner's confirmation; confirmed: in force; superseded: replaced by a newer version.
             * @enum {string}
             */
            status: "draft" | "confirmed" | "superseded";
            /**
             * Format: date-time
             * @description When it was saved.
             */
            created_at: string;
            /** @description Discovery run. */
            discovery: components["schemas"]["DiscoveryInfo"];
            /** @description Worksheets. */
            sheets: components["schemas"]["SheetModel"][];
            /** @description Tables. */
            tables?: components["schemas"]["TableModel"][];
            /** @description Links between tables and workbooks. */
            links?: components["schemas"]["Link"][];
            /** @description Defined names. */
            defined_names?: components["schemas"]["DefinedName"][];
            /** @description Formula dependency graph summary. */
            dependency_summary: components["schemas"]["DependencySummary"];
            /** @description Rules. */
            rules?: components["schemas"]["Rule"][];
            /** @description Unresolved items. */
            unresolved?: components["schemas"]["UnresolvedItem"][];
            /**
             * @description Engine self-test; None before it ran.
             * @default null
             */
            self_test?: components["schemas"]["EngineSelfTest"] | null;
            /** @description Whether AI may propose writes. */
            ai_access: components["schemas"]["AiAccess"];
            /**
             * @description Browser-editor compatibility note.
             * @default null
             */
            compatibility?: components["schemas"]["CompatibilityNote"] | null;
            /** @description Fingerprint of the described version. */
            fingerprint: components["schemas"]["Fingerprint"];
        };
        /**
         * WorkbookModelRequest
         * @description workbook_model tool input.
         */
        WorkbookModelRequest: {
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /**
             * @description Model of this file version; None for the model in force.
             * @default null
             */
            version_id?: components["schemas"]["FileVersionId"] | null;
            /**
             * @description Only confirmed rules.
             * @default false
             */
            confirmed_rules_only?: boolean;
        };
        /**
         * WorkbookStatus
         * @description Onboarding and model state of a workbook.
         */
        WorkbookStatus: {
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description File name. */
            name: components["schemas"]["FileName"];
            /**
             * @description Onboarding state.
             * @enum {string}
             */
            onboarding: "not_onboarded" | "queued" | "discovering" | "awaiting_confirmation" | "active" | "read_only_for_ai" | "failed";
            /**
             * @description Discovery progress.
             * @default null
             */
            progress?: components["schemas"]["Ratio"] | null;
            /**
             * @description Model in force.
             * @default null
             */
            model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description Model awaiting confirmation.
             * @default null
             */
            draft_model_version_id?: components["schemas"]["ModelVersionId"] | null;
            /**
             * @description AI access.
             * @default null
             */
            ai_access?: components["schemas"]["AiAccess"] | null;
            /** @description Held tables. */
            holds?: components["schemas"]["TableHold"][];
            /** @description Autonomy per task type. */
            autonomy?: components["schemas"]["AutonomyEntry"][];
            /** @description Linked workbooks. */
            linked_file_ids?: components["schemas"]["FileId"][];
            /**
             * @description Onboarding error.
             * @default null
             */
            error?: string | null;
        };
        /**
         * WorkbookStatusPage
         * @description A page of workbooks.
         */
        WorkbookStatusPage: {
            /** @description Items. */
            items: components["schemas"]["WorkbookStatus"][];
            /**
             * @description Cursor for the next page; None at the end.
             * @default null
             */
            next_cursor?: components["schemas"]["Cursor"] | null;
        };
        /**
         * WriteCellOp
         * @description Patcher input: write one input cell.
         */
        WriteCellOp: {
            /**
             * @description Resolved op kind. (enum property replaced by openapi-typescript)
             * @enum {string}
             */
            kind: "write_cell";
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Cell. */
            cell: components["schemas"]["CellRef"];
            /** @description Value to write. */
            value: components["schemas"]["CellValue"];
            /** @description Source operation index in the change set. */
            op_index: number;
            /**
             * @description Table, if any.
             * @default null
             */
            table_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Column, if any.
             * @default null
             */
            column_id?: components["schemas"]["Slug"] | null;
            /**
             * @description Row key, if any.
             * @default null
             */
            row_key?: components["schemas"]["RowKey"] | null;
        };
        /**
         * XlsxInspectRequest
         * @description xlsx_inspect tool input; at most 5,000 cells are returned.
         */
        XlsxInspectRequest: {
            /** @description Workbook. */
            file_id: components["schemas"]["FileId"];
            /**
             * @description Version; None for current.
             * @default null
             */
            version_id?: components["schemas"]["FileVersionId"] | null;
            /** @description Sheet. */
            sheet: components["schemas"]["SheetName"];
            /** @description Range. */
            range: components["schemas"]["RangeRef"];
            /**
             * @description Return formulas.
             * @default true
             */
            include_formulas?: boolean;
        };
    };
    responses: never;
    parameters: never;
    requestBodies: never;
    headers: never;
    pathItems: never;
}
export type Actor = components['schemas']['Actor'];
export type ActorKind = components['schemas']['ActorKind'];
export type AddFileOp = components['schemas']['AddFileOp'];
export type AggregateQuantity = components['schemas']['AggregateQuantity'];
export type AiAccess = components['schemas']['AiAccess'];
export type AiEmployee = components['schemas']['AiEmployee'];
export type AiEmployeePage = components['schemas']['AiEmployeePage'];
export type AiRole = components['schemas']['AiRole'];
export type AiTeam = components['schemas']['AiTeam'];
export type Amount = components['schemas']['Amount'];
export type AmountFieldValue = components['schemas']['AmountFieldValue'];
export type ApiError = components['schemas']['ApiError'];
export type AppendRowOp = components['schemas']['AppendRowOp'];
export type AppendRowsOp = components['schemas']['AppendRowsOp'];
export type AppliedFile = components['schemas']['AppliedFile'];
export type Approval = components['schemas']['Approval'];
export type ApprovalPolicy = components['schemas']['ApprovalPolicy'];
export type AskHumanRequest = components['schemas']['AskHumanRequest'];
export type AskHumanResult = components['schemas']['AskHumanResult'];
export type AttachFolderRequest = components['schemas']['AttachFolderRequest'];
export type AuditEntry = components['schemas']['AuditEntry'];
export type AutonomyChange = components['schemas']['AutonomyChange'];
export type AutonomyEntry = components['schemas']['AutonomyEntry'];
export type AutonomyEvidence = components['schemas']['AutonomyEvidence'];
export type AutonomyLevel = components['schemas']['AutonomyLevel'];
export type BaseFile = components['schemas']['BaseFile'];
export type BoolValue = components['schemas']['BoolValue'];
export type Box = components['schemas']['Box'];
export type Calendar = components['schemas']['Calendar'];
export type CellAddress = components['schemas']['CellAddress'];
export type CellDiff = components['schemas']['CellDiff'];
export type CellQuantity = components['schemas']['CellQuantity'];
export type CellRef = components['schemas']['CellRef'];
export type CellSelection = components['schemas']['CellSelection'];
export type CellValue = components['schemas']['CellValue'];
export type CellVerdict = components['schemas']['CellVerdict'];
export type ChangeOp = components['schemas']['ChangeOp'];
export type ChangeSet = components['schemas']['ChangeSet'];
export type ChangeSetDraft = components['schemas']['ChangeSetDraft'];
export type ChangeSetFile = components['schemas']['ChangeSetFile'];
export type ChangeSetId = components['schemas']['ChangeSetId'];
export type ChangeSetPage = components['schemas']['ChangeSetPage'];
export type ChangeSetRef = components['schemas']['ChangeSetRef'];
export type ChangeSetState = components['schemas']['ChangeSetState'];
export type ChangeSetStatus = components['schemas']['ChangeSetStatus'];
export type CheckCellRule = components['schemas']['CheckCellRule'];
export type CheckResult = components['schemas']['CheckResult'];
export type CheckResultId = components['schemas']['CheckResultId'];
export type CheckResultPage = components['schemas']['CheckResultPage'];
export type CheckerVerdict = components['schemas']['CheckerVerdict'];
export type Checkout = components['schemas']['Checkout'];
export type CheckoutId = components['schemas']['CheckoutId'];
export type CheckoutRequest = components['schemas']['CheckoutRequest'];
export type Checkpoint = components['schemas']['Checkpoint'];
export type Citation = components['schemas']['Citation'];
export type CitationEvidence = components['schemas']['CitationEvidence'];
export type CitationId = components['schemas']['CitationId'];
export type ClosedPeriod = components['schemas']['ClosedPeriod'];
export type ColumnLocale = components['schemas']['ColumnLocale'];
export type ColumnModel = components['schemas']['ColumnModel'];
export type ColumnQuantity = components['schemas']['ColumnQuantity'];
export type ColumnType = components['schemas']['ColumnType'];
export type CompatibilityFeature = components['schemas']['CompatibilityFeature'];
export type CompatibilityNote = components['schemas']['CompatibilityNote'];
export type CompleteItemRequest = components['schemas']['CompleteItemRequest'];
export type ComponentVersions = components['schemas']['ComponentVersions'];
export type Condition = components['schemas']['Condition'];
export type CrossEqualityRule = components['schemas']['CrossEqualityRule'];
export type Currency = components['schemas']['Currency'];
export type Cursor = components['schemas']['Cursor'];
export type DataKind = components['schemas']['DataKind'];
export type DateCellValue = components['schemas']['DateCellValue'];
export type DateFieldValue = components['schemas']['DateFieldValue'];
export type DateOrderRule = components['schemas']['DateOrderRule'];
export type DateValue = components['schemas']['DateValue'];
export type DecimalStr = components['schemas']['DecimalStr'];
export type Decision = components['schemas']['Decision'];
export type DecisionAction = components['schemas']['DecisionAction'];
export type DecisionId = components['schemas']['DecisionId'];
export type DecisionKind = components['schemas']['DecisionKind'];
export type DecisionOption = components['schemas']['DecisionOption'];
export type DecisionPage = components['schemas']['DecisionPage'];
export type DecisionRefs = components['schemas']['DecisionRefs'];
export type DecisionResolution = components['schemas']['DecisionResolution'];
export type DefinedName = components['schemas']['DefinedName'];
export type DependencySummary = components['schemas']['DependencySummary'];
export type DependentCell = components['schemas']['DependentCell'];
export type DependentGroup = components['schemas']['DependentGroup'];
export type DependentRegion = components['schemas']['DependentRegion'];
export type DependentsResult = components['schemas']['DependentsResult'];
export type Desk = components['schemas']['Desk'];
export type DeskCreate = components['schemas']['DeskCreate'];
export type DeskFolder = components['schemas']['DeskFolder'];
export type DeskId = components['schemas']['DeskId'];
export type DeskMembership = components['schemas']['DeskMembership'];
export type DeskMetrics = components['schemas']['DeskMetrics'];
export type DeskMetricsRequest = components['schemas']['DeskMetricsRequest'];
export type DeskPage = components['schemas']['DeskPage'];
export type DeskQuotas = components['schemas']['DeskQuotas'];
export type DeskRole = components['schemas']['DeskRole'];
export type DeskSettings = components['schemas']['DeskSettings'];
export type DeskUpdate = components['schemas']['DeskUpdate'];
export type DigitSet = components['schemas']['DigitSet'];
export type DirectChange = components['schemas']['DirectChange'];
export type DiscoveryInfo = components['schemas']['DiscoveryInfo'];
export type DocumentCheck = components['schemas']['DocumentCheck'];
export type DocumentRef = components['schemas']['DocumentRef'];
export type EmployeeId = components['schemas']['EmployeeId'];
export type EmptyValue = components['schemas']['EmptyValue'];
export type Engine = components['schemas']['Engine'];
export type EngineCheck = components['schemas']['EngineCheck'];
export type EngineDisagreement = components['schemas']['EngineDisagreement'];
export type EngineSelfTest = components['schemas']['EngineSelfTest'];
export type EngineValue = components['schemas']['EngineValue'];
export type ErrorValue = components['schemas']['ErrorValue'];
export type Escalation = components['schemas']['Escalation'];
export type EvalExample = components['schemas']['EvalExample'];
export type EvalExampleId = components['schemas']['EvalExampleId'];
export type EvalInputs = components['schemas']['EvalInputs'];
export type EvalLabel = components['schemas']['EvalLabel'];
export type Event = components['schemas']['Event'];
export type EventId = components['schemas']['EventId'];
export type EventPage = components['schemas']['EventPage'];
export type EventType = components['schemas']['EventType'];
export type EvidenceContent = components['schemas']['EvidenceContent'];
export type EvidenceRef = components['schemas']['EvidenceRef'];
export type ExcelError = components['schemas']['ExcelError'];
export type Expression = components['schemas']['Expression'];
export type ExternalWorkbook = components['schemas']['ExternalWorkbook'];
export type ExtractedField = components['schemas']['ExtractedField'];
export type ExtractedRow = components['schemas']['ExtractedRow'];
export type Extraction = components['schemas']['Extraction'];
export type ExtractionId = components['schemas']['ExtractionId'];
export type FieldValue = components['schemas']['FieldValue'];
export type FileContent = components['schemas']['FileContent'];
export type FileId = components['schemas']['FileId'];
export type FileInfo = components['schemas']['FileInfo'];
export type FileName = components['schemas']['FileName'];
export type FileRequest = components['schemas']['FileRequest'];
export type FileVersion = components['schemas']['FileVersion'];
export type FileVersionId = components['schemas']['FileVersionId'];
export type FileVersionRef = components['schemas']['FileVersionRef'];
export type Finding = components['schemas']['Finding'];
export type FindingId = components['schemas']['FindingId'];
export type FindingPage = components['schemas']['FindingPage'];
export type FindingRuling = components['schemas']['FindingRuling'];
export type FindingRulingRequest = components['schemas']['FindingRulingRequest'];
export type FindingSubject = components['schemas']['FindingSubject'];
export type Fingerprint = components['schemas']['Fingerprint'];
export type Flag = components['schemas']['Flag'];
export type FolderId = components['schemas']['FolderId'];
export type FolderPath = components['schemas']['FolderPath'];
export type ForgeInstanceId = components['schemas']['ForgeInstanceId'];
export type ForgeTriggerPayload = components['schemas']['ForgeTriggerPayload'];
export type FormulaRegion = components['schemas']['FormulaRegion'];
export type FormulaUniformityRule = components['schemas']['FormulaUniformityRule'];
export type GetExtractionRequest = components['schemas']['GetExtractionRequest'];
export type GraphVerification = components['schemas']['GraphVerification'];
export type Health = components['schemas']['Health'];
export type HumanChange = components['schemas']['HumanChange'];
export type HumanChangeId = components['schemas']['HumanChangeId'];
export type HygieneResult = components['schemas']['HygieneResult'];
export type IdentifierFieldValue = components['schemas']['IdentifierFieldValue'];
export type ImpactReport = components['schemas']['ImpactReport'];
export type ImpactReportId = components['schemas']['ImpactReportId'];
export type ImpactSummary = components['schemas']['ImpactSummary'];
export type InlineContent = components['schemas']['InlineContent'];
export type InspectCell = components['schemas']['InspectCell'];
export type InspectResult = components['schemas']['InspectResult'];
export type InstructionEvidence = components['schemas']['InstructionEvidence'];
export type IntegrityIssue = components['schemas']['IntegrityIssue'];
export type IntegrityResult = components['schemas']['IntegrityResult'];
export type ItemStatus = components['schemas']['ItemStatus'];
export type JsonScalar = components['schemas']['JsonScalar'];
export type KeyFigure = components['schemas']['KeyFigure'];
export type KeyModel = components['schemas']['KeyModel'];
export type Lang = components['schemas']['Lang'];
export type LibraryAccounts = components['schemas']['LibraryAccounts'];
export type LibraryEntry = components['schemas']['LibraryEntry'];
export type LibraryListRequest = components['schemas']['LibraryListRequest'];
export type LibraryPage = components['schemas']['LibraryPage'];
export type LibraryPath = components['schemas']['LibraryPath'];
export type LibrarySearchRequest = components['schemas']['LibrarySearchRequest'];
export type Link = components['schemas']['Link'];
export type LinkEnd = components['schemas']['LinkEnd'];
export type LinkException = components['schemas']['LinkException'];
export type LocalizedText = components['schemas']['LocalizedText'];
export type LockState = components['schemas']['LockState'];
export type LookalikeNote = components['schemas']['LookalikeNote'];
export type Me = components['schemas']['Me'];
export type MediaType = components['schemas']['MediaType'];
export type MessageTemplate = components['schemas']['MessageTemplate'];
export type MetricValue = components['schemas']['MetricValue'];
export type ModelAlias = components['schemas']['ModelAlias'];
export type ModelChange = components['schemas']['ModelChange'];
export type ModelDiff = components['schemas']['ModelDiff'];
export type ModelInfo = components['schemas']['ModelInfo'];
export type ModelItemReview = components['schemas']['ModelItemReview'];
export type ModelReviewRequest = components['schemas']['ModelReviewRequest'];
export type ModelVersionId = components['schemas']['ModelVersionId'];
export type Money = components['schemas']['Money'];
export type MoveOp = components['schemas']['MoveOp'];
export type NextItemsRequest = components['schemas']['NextItemsRequest'];
export type NumberFieldValue = components['schemas']['NumberFieldValue'];
export type NumberValue = components['schemas']['NumberValue'];
export type Op = components['schemas']['Op'];
export type OpResolution = components['schemas']['OpResolution'];
export type OpenFindingRequest = components['schemas']['OpenFindingRequest'];
export type PatchReport = components['schemas']['PatchReport'];
export type PreviewResult = components['schemas']['PreviewResult'];
export type Principal = components['schemas']['Principal'];
export type PrincipalKind = components['schemas']['PrincipalKind'];
export type PrincipalRef = components['schemas']['PrincipalRef'];
export type ProducedValue = components['schemas']['ProducedValue'];
export type Proof = components['schemas']['Proof'];
export type ProofViolation = components['schemas']['ProofViolation'];
export type ProposeResult = components['schemas']['ProposeResult'];
export type ProposedValue = components['schemas']['ProposedValue'];
export type Quantity = components['schemas']['Quantity'];
export type RangeAddress = components['schemas']['RangeAddress'];
export type RangeRef = components['schemas']['RangeRef'];
export type Ratio = components['schemas']['Ratio'];
export type ReaderEngine = components['schemas']['ReaderEngine'];
export type ReaderInfo = components['schemas']['ReaderInfo'];
export type ReaderRead = components['schemas']['ReaderRead'];
export type Reason = components['schemas']['Reason'];
export type ReasonCode = components['schemas']['ReasonCode'];
export type ReferentialRule = components['schemas']['ReferentialRule'];
export type RenameOp = components['schemas']['RenameOp'];
export type RequiredRule = components['schemas']['RequiredRule'];
export type ResolvedCell = components['schemas']['ResolvedCell'];
export type ResolvedInstruction = components['schemas']['ResolvedInstruction'];
export type ResolvedOp = components['schemas']['ResolvedOp'];
export type RestoreFileOp = components['schemas']['RestoreFileOp'];
export type RevertRequest = components['schemas']['RevertRequest'];
export type Review = components['schemas']['Review'];
export type RoleAssignment = components['schemas']['RoleAssignment'];
export type RolesUpdate = components['schemas']['RolesUpdate'];
export type RowArithmeticRule = components['schemas']['RowArithmeticRule'];
export type RowKey = components['schemas']['RowKey'];
export type Rule = components['schemas']['Rule'];
export type RuleId = components['schemas']['RuleId'];
export type RuleOutcome = components['schemas']['RuleOutcome'];
export type RuleResults = components['schemas']['RuleResults'];
export type RuleSource = components['schemas']['RuleSource'];
export type RuleViolation = components['schemas']['RuleViolation'];
export type RunningBalanceRule = components['schemas']['RunningBalanceRule'];
export type SelfTestStep = components['schemas']['SelfTestStep'];
export type SequenceRule = components['schemas']['SequenceRule'];
export type SetCellOp = components['schemas']['SetCellOp'];
export type Sha256 = components['schemas']['Sha256'];
export type ShadowCell = components['schemas']['ShadowCell'];
export type ShadowComparison = components['schemas']['ShadowComparison'];
export type ShadowComparisonId = components['schemas']['ShadowComparisonId'];
export type ShadowComparisonPage = components['schemas']['ShadowComparisonPage'];
export type SheetCounts = components['schemas']['SheetCounts'];
export type SheetModel = components['schemas']['SheetModel'];
export type SheetName = components['schemas']['SheetName'];
export type Slug = components['schemas']['Slug'];
export type StateTransition = components['schemas']['StateTransition'];
export type StatusDomainRule = components['schemas']['StatusDomainRule'];
export type StatusTransition = components['schemas']['StatusTransition'];
export type StatusTransitionRule = components['schemas']['StatusTransitionRule'];
export type StopRequest = components['schemas']['StopRequest'];
export type SubjectRef = components['schemas']['SubjectRef'];
export type Support = components['schemas']['Support'];
export type SupportChange = components['schemas']['SupportChange'];
export type TableHold = components['schemas']['TableHold'];
export type TableModel = components['schemas']['TableModel'];
export type Tag = components['schemas']['Tag'];
export type TagOp = components['schemas']['TagOp'];
export type TaskType = components['schemas']['TaskType'];
export type TextFieldValue = components['schemas']['TextFieldValue'];
export type TextValue = components['schemas']['TextValue'];
export type Threshold = components['schemas']['Threshold'];
export type ThresholdScope = components['schemas']['ThresholdScope'];
export type ThresholdsUpdate = components['schemas']['ThresholdsUpdate'];
export type Tier = components['schemas']['Tier'];
export type TimelineEntry = components['schemas']['TimelineEntry'];
export type TimelinePage = components['schemas']['TimelinePage'];
export type Tolerance = components['schemas']['Tolerance'];
export type TotalCoverageRule = components['schemas']['TotalCoverageRule'];
export type UniqueRule = components['schemas']['UniqueRule'];
export type UnitConsistencyRule = components['schemas']['UnitConsistencyRule'];
export type UnresolvedItem = components['schemas']['UnresolvedItem'];
export type UnresolvedReach = components['schemas']['UnresolvedReach'];
export type UpdateRowOp = components['schemas']['UpdateRowOp'];
export type ValueSource = components['schemas']['ValueSource'];
export type ValueVerdict = components['schemas']['ValueVerdict'];
export type WorkItem = components['schemas']['WorkItem'];
export type WorkItemId = components['schemas']['WorkItemId'];
export type WorkItemKind = components['schemas']['WorkItemKind'];
export type WorkItemList = components['schemas']['WorkItemList'];
export type WorkRefs = components['schemas']['WorkRefs'];
export type WorkbookEvidence = components['schemas']['WorkbookEvidence'];
export type WorkbookModel = components['schemas']['WorkbookModel'];
export type WorkbookModelRequest = components['schemas']['WorkbookModelRequest'];
export type WorkbookStatus = components['schemas']['WorkbookStatus'];
export type WorkbookStatusPage = components['schemas']['WorkbookStatusPage'];
export type WriteCellOp = components['schemas']['WriteCellOp'];
export type XlsxInspectRequest = components['schemas']['XlsxInspectRequest'];
export type $defs = Record<string, never>;
export interface operations {
    getHealth: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Health"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getMe: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Me"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listDesks: {
        parameters: {
            query?: {
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["DeskPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    createDesk: {
        parameters: {
            query?: never;
            header?: never;
            path?: never;
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["DeskCreate"];
            };
        };
        responses: {
            /** @description OK. */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Desk"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getDesk: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Desk"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    updateDesk: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["DeskUpdate"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Desk"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    setDeskRoles: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RolesUpdate"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Desk"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    attachFolder: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AttachFolderRequest"];
            };
        };
        responses: {
            /** @description OK. */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["DeskFolder"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    detachFolder: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Folder id. */
                folder_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Done. */
            204: {
                headers: {
                    [name: string]: unknown;
                };
                content?: never;
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    setThresholds: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ThresholdsUpdate"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Desk"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listStaff: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AiEmployeePage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    stopEmployee: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Employee id. */
                employee_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["StopRequest"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AiEmployee"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    resumeEmployee: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Employee id. */
                employee_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["StopRequest"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AiEmployee"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listLibrary: {
        parameters: {
            query?: {
                /** @description Attached folder. */
                folder_id?: components["schemas"]["FolderId"];
                /** @description Path inside it (LibraryPath); omit for its root. */
                path?: components["schemas"]["LibraryPath"];
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["LibraryPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getFile: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FileInfo"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getFileTimeline: {
        parameters: {
            query?: {
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["TimelinePage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getHumanChange: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Human change id. */
                human_change_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["HumanChange"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listWorkbooks: {
        parameters: {
            query?: {
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkbookStatusPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    onboardWorkbook: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            202: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkbookStatus"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getWorkbookModel: {
        parameters: {
            query?: {
                /** @description Model version; default the one in force. */
                model_version_id?: string;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkbookModel"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    reviewModel: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
                /** @description Model version id. */
                model_version_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["ModelReviewRequest"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["WorkbookModel"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getModelDiff: {
        parameters: {
            query: {
                /** @description Older model version. */
                from: components["schemas"]["ModelVersionId"];
                /** @description Newer model version. */
                to: components["schemas"]["ModelVersionId"];
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ModelDiff"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getDependents: {
        parameters: {
            query: {
                /** @description Sheet. */
                sheet: components["schemas"]["SheetName"];
                /** @description A1 cell. */
                cell: components["schemas"]["CellRef"];
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["DependentsResult"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    setAutonomy: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Library file id. */
                file_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["AutonomyChange"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["AutonomyEntry"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listShadowComparisons: {
        parameters: {
            query?: {
                /** @description Workbook. */
                file_id?: components["schemas"]["FileId"];
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ShadowComparisonPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listChangeSets: {
        parameters: {
            query?: {
                /** @description Filter by state. */
                state?: components["schemas"]["ChangeSetState"];
                /** @description Filter by file. */
                file_id?: components["schemas"]["FileId"];
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ChangeSetPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getChangeSet: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Change set id. */
                change_set_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ChangeSet"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getImpactReport: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Change set id. */
                change_set_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ImpactReport"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listCheckResults: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Change set id. */
                change_set_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["CheckResultPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    revertChangeSet: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Change set id. */
                change_set_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["RevertRequest"];
            };
        };
        responses: {
            /** @description OK. */
            201: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ChangeSet"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listDecisions: {
        parameters: {
            query?: {
                /** @description Decision status. */
                status?: "open" | "decided" | "cancelled";
                /** @description Decision kind. */
                kind?: components["schemas"]["DecisionKind"];
                /** @description Only decisions waiting for the caller. */
                mine?: boolean;
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["DecisionPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getDecision: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Decision id. */
                decision_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Decision"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    actOnDecision: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Decision id. */
                decision_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["DecisionAction"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Decision"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listFindings: {
        parameters: {
            query?: {
                /** @description Status filter. */
                status?: "open" | "resolved" | "not_a_problem" | "closed_not_reproduced" | "waived";
                /** @description Cursor from the previous page. */
                cursor?: components["schemas"]["Cursor"];
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["FindingPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getFinding: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Finding id. */
                finding_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Finding"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    ruleOnFinding: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Finding id. */
                finding_id: string;
            };
            cookie?: never;
        };
        requestBody: {
            content: {
                "application/json": components["schemas"]["FindingRulingRequest"];
            };
        };
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Finding"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getExtraction: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Extraction id. */
                extraction_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Extraction"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getCitation: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Citation id. */
                citation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["Citation"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getCitationCrop: {
        parameters: {
            query?: never;
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Citation id. */
                citation_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description PNG image. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "image/png": string;
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getPageImage: {
        parameters: {
            query?: {
                /** @description Resolution. */
                dpi?: 72 | 150 | 300;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
                /** @description Document hash. */
                sha256: string;
                /** @description 1-based page. */
                page: number;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description PNG image. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "image/png": string;
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    listEvents: {
        parameters: {
            query?: {
                /** @description Return events with seq greater than this. */
                after_seq?: number;
                /** @description Page size. */
                limit?: number;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["EventPage"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    streamEvents: {
        parameters: {
            query?: never;
            header?: {
                /** @description Resume after this seq. */
                "Last-Event-ID"?: string;
            };
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description Event stream. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "text/event-stream": components["schemas"]["Event"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
    getDeskMetrics: {
        parameters: {
            query?: {
                /** @description Period start (RFC 3339). */
                from?: string;
                /** @description Period end (RFC 3339). */
                to?: string;
            };
            header?: never;
            path: {
                /** @description Desk id. */
                desk_id: string;
            };
            cookie?: never;
        };
        requestBody?: never;
        responses: {
            /** @description OK. */
            200: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["DeskMetrics"];
                };
            };
            /** @description Malformed request. */
            400: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not signed in. */
            401: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Not found, or not a member of the desk. */
            404: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Conflict with the current state (e.g. decision already decided, stale version). */
            409: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
            /** @description Request valid JSON but refused; reasons say why. */
            422: {
                headers: {
                    [name: string]: unknown;
                };
                content: {
                    "application/json": components["schemas"]["ApiError"];
                };
            };
        };
    };
}

import { describe, expect, it } from "vitest";
import type { CellValue, ChangeSetDraft, Decision, Op, paths } from "./types";

// Type-level checks: tsc (npm run typecheck) enforces the @ts-expect-error lines.
describe("generated API types", () => {
  it("describe bot operations by table and key, and money as decimal strings", () => {
    const op: Op = {
      op: "append_rows",
      file_id: "fil_purchases",
      table: "po_lines",
      rows: [
        {
          qty: { value: 12, as_written: "۱۲", evidence: [{ kind: "citation", citation_id: "cit_q" }] },
          unit_price: { value: "4250.00", as_written: "٤٬٢٥٠٫٠٠", evidence: [] },
        },
      ],
    };
    const draft: ChangeSetDraft = {
      files: [{ file_id: "fil_purchases", base_version_id: "fv_purchases_6" }],
      ops: [op],
      title: "Add invoice line",
      task_type: "invoice_entry",
    };
    const total: CellValue = { type: "number", value: "57100.00" };
    expect(draft.ops).toHaveLength(1);
    expect(total.type).toBe("number");
  });

  it("have no operation that deletes or restores from a bot", () => {
    // @ts-expect-error delete_row is not an operation
    const bad: Op = { op: "delete_row", file_id: "fil_x", table: "t", key: { id: "1" } };
    // @ts-expect-error restore_file is service-only (ChangeOp), not a bot Op
    const restore: Op = { op: "restore_file", file_id: "fil_x", pre_image_sha256: "0", reverts: "cs_x" };
    expect([bad, restore]).toHaveLength(2);
  });

  it("expose every API route under /api/v1 and never a canary flag", () => {
    type Path = keyof paths;
    const p: Path = "/api/v1/desks/{desk_id}/decisions/{decision_id}/actions";
    // @ts-expect-error decisions carry no canary flag
    const leaked: Decision["canary"] = true;
    expect(p.startsWith("/api/v1/")).toBe(true);
    expect(leaked).toBe(true);
  });
});

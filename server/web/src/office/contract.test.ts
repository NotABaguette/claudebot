// Type-level checks on the generated contract types (moved from office/review/src/api/types.test.ts).
// `npm run typecheck` (tsc -p web) enforces the @ts-expect-error lines; the runtime asserts keep vitest honest.
import { describe, expect, it } from "vitest";
import { CONTRACT_VERSION, operations, type CellValue, type ChangeSetDraft, type Decision, type InstructionEvidence, type LoginRequest, type LoginResult, type Me, type Op } from "./contract.gen.ts";

describe("generated contract types", () => {
  it("are contract 1.1.0, with the sign-in routes of the one-package edition", () => {
    expect(CONTRACT_VERSION).toBe("1.1.0");
    expect(operations.login).toEqual({ method: "POST", path: "/api/v1/auth/login" });
    expect(operations.getMe.path).toBe("/api/v1/me");
  });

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
    const draft: ChangeSetDraft = { files: [{ file_id: "fil_purchases", base_version_id: "fv_purchases_6" }], ops: [op], title: "Add invoice line", task_type: "invoice_entry" };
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

  it("let a bot reference an instruction but never state who gave it", () => {
    const ev: InstructionEvidence = { kind: "instruction", decision_id: "dec_fx_rate_q" };
    // @ts-expect-error the person is filled by the server from the stored decision
    const spoof: InstructionEvidence = { kind: "instruction", decision_id: "dec_x", by: { kind: "person", id: "u" } };
    expect([ev, spoof]).toHaveLength(2);
  });

  it("carry no canary flag on decisions and no session secret in a sign-in answer", () => {
    // @ts-expect-error decisions carry no canary flag
    const leaked: Decision["canary"] = true;
    // @ts-expect-error the session secret is only in the cookie
    const token: LoginResult["session_token"] = "x";
    const req: LoginRequest = { username: "s.ahmadi", password: "رمز عبور خیلی امن" };
    const lang: Me["language"] = "fa";
    // @ts-expect-error only en, fa and ar
    const other: Me["language"] = "de";
    expect([leaked, token, req, lang, other]).toHaveLength(5);
  });
});

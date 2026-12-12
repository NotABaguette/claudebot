// @vitest-environment node
// The generated contract types are in step with office/contracts (moved from office/review/scripts).
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { generate, outPath, readOperations, tsType } from "./gen-types.mjs";

describe("contract type generator", () => {
  it("web/src/office/contract.gen.ts is up to date with office/contracts", () => {
    expect(readFileSync(outPath, "utf8")).toBe(generate());
  });

  it("reads every operation of openapi.yaml with its method and path", () => {
    const ops = readOperations();
    expect(ops.get("login")).toEqual({ method: "POST", path: "/api/v1/auth/login" });
    expect(ops.get("streamEvents")).toEqual({ method: "GET", path: "/api/v1/desks/{desk_id}/events/stream" });
    expect(ops.size).toBeGreaterThan(60);
  });

  it("turns the schema forms the contract uses into TypeScript", () => {
    expect(tsType({ anyOf: [{ $ref: "#/$defs/Username" }, { type: "null" }] })).toBe("Username | null");
    expect(tsType({ enum: ["en", "fa", "ar"] })).toBe('"en" | "fa" | "ar"');
    expect(tsType({ const: 1 })).toBe("1");
    expect(tsType({ type: "array", items: { anyOf: [{ type: "string" }, { type: "integer" }] } })).toBe("(string | number)[]");
    expect(tsType({ type: "object", additionalProperties: { $ref: "#/$defs/JsonScalar" } })).toBe("{ [key: string]: JsonScalar }");
    expect(tsType({ type: "object", properties: { a: { type: "string" }, "b-c": { type: "boolean" } }, required: ["a"] })).toBe('{\n    a: string;\n    "b-c"?: boolean;\n}');
    expect(() => tsType({ $ref: "other.json#/x" })).toThrow();
  });
});

import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { generate, outPath } from "./gen-types.mjs";

it("src/api/types.ts is up to date with office/contracts/openapi.yaml", async () => {
  expect(readFileSync(outPath, "utf8")).toBe(await generate());
});

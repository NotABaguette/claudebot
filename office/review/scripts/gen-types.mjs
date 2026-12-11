// Generate src/api/types.ts from office/contracts/openapi.yaml (the frozen contract).
// Usage: node scripts/gen-types.mjs [--check]
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import openapiTS, { astToString } from "openapi-typescript";

const here = dirname(fileURLToPath(import.meta.url));
const spec = resolve(here, "../../contracts/openapi.yaml");
export const outPath = resolve(here, "../src/api/types.ts");

export async function generate() {
  const ast = await openapiTS(pathToFileURL(spec), {
    rootTypes: true,
    rootTypesNoSchemaPrefix: true,
    rootTypesKeepCasing: true,
    // Fields with defaults stay optional: the same types describe requests, where they may be omitted.
    defaultNonNullable: false,
    alphabetize: false,
  });
  const header =
    "/* eslint-disable */\n" +
    "// GENERATED from office/contracts/openapi.yaml by scripts/gen-types.mjs. Do not edit.\n" +
    "// Change the contract in office/desk/desk/types.py (see office/contracts/CHANGES.md), then\n" +
    "// run `uv run python -m desk.contractgen` in office/desk and `npm run gen:types` here.\n\n";
  return header + astToString(ast);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const text = await generate();
  if (process.argv.includes("--check")) {
    const current = existsSync(outPath) ? readFileSync(outPath, "utf8") : "";
    if (current !== text) {
      console.error("src/api/types.ts is out of date: run npm run gen:types");
      process.exit(1);
    }
    console.log("src/api/types.ts up to date");
  } else {
    writeFileSync(outPath, text);
    console.log(`wrote ${outPath}`);
  }
}

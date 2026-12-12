import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

// Tests for the web app's Office area (web/src/office/**) in a browser-like DOM (jsdom), plus the
// contract type generator. Run with: npx vitest run -c vitest.web.config.ts
// The server's own tests (vitest.config.ts) stay in Node and never load this.
export default defineConfig({
  plugins: [react()],
  test: {
    include: ["web/src/office/**/*.test.ts", "web/src/office/**/*.test.tsx", "web/scripts/**/*.test.mjs"],
    environment: "jsdom",
    environmentOptions: { jsdom: { url: "https://forge.test/app/office" } },
    testTimeout: 20_000,
    // The contract (examples, schemas, openapi.yaml) the tests build their fake Desk API from.
    env: { OFFICE_CONTRACTS: fileURLToPath(new URL("../office/contracts", import.meta.url)) },
  },
});

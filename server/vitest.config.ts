import { defineConfig } from "vitest/config";
// (GitHub's runners are several times slower than a laptop: a test that takes 2 s here can take 6 s there)
export default defineConfig({ test: { include: ["test/**/*.test.ts"], environment: "node", testTimeout: 20_000 } });

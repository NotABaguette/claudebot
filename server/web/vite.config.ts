import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The web app is served by the Forge server under /app/ (see src/webapp.ts). The API stays at the root.
// `npm run dev:web` proxies API calls to a local server (FORGE_DEV_API, default http://127.0.0.1:8787).
const api = process.env.FORGE_DEV_API ?? "http://127.0.0.1:8787";
const proxied = ["/auth", "/bots", "/chats", "/events", "/runs", "/loops", "/routines", "/goals", "/triggers", "/feed", "/learning", "/feedback", "/settings", "/spend", "/control", "/audit", "/approvals", "/health", "/machine"];

export default defineConfig({
  root: new URL(".", import.meta.url).pathname,
  base: "/app/",
  plugins: [react()],
  build: {
    outDir: new URL("../dist/web", import.meta.url).pathname,
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022",
    chunkSizeWarningLimit: 900,
    // The CSP allows fonts and images from this origin only, so never inline them as data: URLs.
    assetsInlineLimit: 0,
  },
  server: {
    proxy: Object.fromEntries(proxied.map((p) => [p, { target: api, changeOrigin: false, ws: p === "/chats" }])),
  },
});

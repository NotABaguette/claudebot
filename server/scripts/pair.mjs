#!/usr/bin/env node
// Prints the pairing link for the app. With --rotate, makes a new APP_TOKEN first (old links stop working).
// Usage: sudo node scripts/pair.mjs https://forge.example.com [--rotate]
import { randomBytes } from "node:crypto";
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";

const file = process.env.FORGE_ENV_FILE ?? "/etc/forge/forge.env";
const url = process.argv[2];
if (!url || !/^https:\/\//.test(url)) {
  console.error("Usage: node scripts/pair.mjs https://<your server's https address> [--rotate]");
  console.error("The app needs HTTPS: put Caddy (with a domain) or Tailscale in front of the server. See docs/SETUP.md.");
  process.exit(1);
}
let text = existsSync(file) ? readFileSync(file, "utf8") : "";
let token = /^APP_TOKEN=(.+)$/m.exec(text)?.[1]?.trim();
if (!token || process.argv.includes("--rotate")) {
  token = randomBytes(32).toString("base64url");
  text = /^APP_TOKEN=/m.test(text) ? text.replace(/^APP_TOKEN=.*$/m, `APP_TOKEN=${token}`) : `${text.trimEnd()}\nAPP_TOKEN=${token}\n`;
  writeFileSync(file, text, { mode: 0o600 });
  try {
    execFileSync("systemctl", ["restart", "forge"], { stdio: "ignore" });
  } catch {
    console.error("(restart the server so it picks up the new token)");
  }
}
if (!/^FORGE_PUBLIC_URL=/m.test(text)) writeFileSync(file, `${text.trimEnd()}\nFORGE_PUBLIC_URL=${url.replace(/\/$/, "")}\n`, { mode: 0o600 });
const link = `forge://pair?url=${encodeURIComponent(url.replace(/\/$/, ""))}&token=${token}`;
console.log("\nPairing link (open it on your iPhone, or paste it into the app):\n");
console.log(link + "\n");
console.log("Anyone with this link controls your bots and their machines. Keep it private; --rotate makes a new one.");

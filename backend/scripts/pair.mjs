#!/usr/bin/env node
// Creates a fresh APP_TOKEN, stores it as a Worker secret, and prints the pairing link for the app.
// Usage: node scripts/pair.mjs https://forge-backend.<you>.workers.dev
import { randomBytes } from "node:crypto";
import { execFileSync } from "node:child_process";

const url = process.argv[2];
if (!url || !/^https:\/\//.test(url)) {
  console.error("Usage: node scripts/pair.mjs https://forge-backend.<you>.workers.dev");
  process.exit(1);
}
const token = randomBytes(32).toString("base64url");
execFileSync("npx", ["wrangler", "secret", "put", "APP_TOKEN"], { input: token, stdio: ["pipe", "inherit", "inherit"] });
const link = `forge://pair?url=${encodeURIComponent(url.replace(/\/$/, ""))}&token=${token}`;
console.log("\nPairing link (open it on your iPhone, or paste it into the app):\n");
console.log(link + "\n");
console.log("Anyone with this link can use your backend. Keep it private; run this script again to rotate it.");

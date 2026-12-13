#!/usr/bin/env node
// Creates a Hetzner Cloud server that installs Forge on first boot (cloud-init), behind a firewall that only
// opens HTTP/HTTPS. Prints the address and the pairing link. Nothing secret is written to disk here.
//
//   HCLOUD_TOKEN=... [ANTHROPIC_API_KEY=sk-ant-...] node scripts/hetzner.mjs [--name forge] [--type cx33]
//       [--location nbg1] [--domain auto|forge.example.com] [--branch <name>] [--repo https://github.com/you/forge]
//
// Without --branch the server follows the repository's default branch.
// Without a domain the server uses https://<ip>.sslip.io. Install takes about 5-10 minutes after boot.
import { randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const args = Object.fromEntries(
  process.argv.slice(2).flatMap((a, i, all) => (a.startsWith("--") ? [[a.slice(2), all[i + 1] && !all[i + 1].startsWith("--") ? all[i + 1] : "true"]] : [])),
);
const token = process.env.HCLOUD_TOKEN;
if (!token) {
  console.error("Set HCLOUD_TOKEN (Hetzner Cloud console → your project → Security → API tokens, read & write).");
  process.exit(1);
}
const name = args.name ?? "forge";
const type = args.type ?? "cx33";
const location = args.location ?? "nbg1";
const domain = args.domain ?? "auto";
const repo = args.repo ?? "https://github.com/NotABaguette/claudebot";
const branch = args.branch ?? ""; // empty: cloud-init clones the repository's default branch
const apiKey = process.env.ANTHROPIC_API_KEY ?? "";
const appToken = randomBytes(32).toString("base64url");
const updateToken = randomBytes(32).toString("base64url"); // for forge-updater (scripts/update.mjs)

const api = async (method, path, body) => {
  const r = await fetch(`https://api.hetzner.cloud/v1${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, "content-type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await r.text();
  const data = text ? JSON.parse(text) : {};
  if (!r.ok) throw new Error(`${method} ${path}: ${r.status} ${data.error?.message ?? text}`);
  return data;
};
const safe = (v, what) => {
  if (!/^[\w.:/@+=-]*$/.test(v)) throw new Error(`${what} has characters that can't go in the install script`);
  return v;
};

const existing = await api("GET", `/servers?name=${encodeURIComponent(name)}`);
if (existing.servers.length) throw new Error(`a server named ${name} already exists (${existing.servers[0].public_net.ipv4?.ip}); pick another --name or delete it first`);

let firewall = (await api("GET", "/firewalls?name=forge")).firewalls[0];
if (!firewall) {
  const anyIp = ["0.0.0.0/0", "::/0"];
  firewall = (
    await api("POST", "/firewalls", {
      name: "forge",
      labels: { app: "forge" },
      rules: [
        { direction: "in", protocol: "tcp", port: "80", source_ips: anyIp, description: "HTTP (certificates, redirect)" },
        { direction: "in", protocol: "tcp", port: "443", source_ips: anyIp, description: "HTTPS (the app)" },
        { direction: "in", protocol: "icmp", source_ips: anyIp, description: "ping" },
      ],
    })
  ).firewall;
  console.log(`Created firewall "forge" (80, 443, ping; SSH closed)`);
}

const here = dirname(fileURLToPath(import.meta.url));
const userData = readFileSync(join(here, "..", "deploy", "cloud-init.sh"), "utf8")
  .replaceAll("__REPO__", safe(repo, "repo"))
  .replaceAll("__BRANCH__", safe(branch, "branch"))
  .replaceAll("__DOMAIN__", safe(domain, "domain"))
  .replaceAll("__APP_TOKEN__", safe(appToken, "token"))
  .replaceAll("__UPDATE_TOKEN__", safe(updateToken, "token"))
  .replaceAll("__ANTHROPIC_API_KEY__", safe(apiKey, "API key"));

const created = await api("POST", "/servers", {
  name,
  server_type: type,
  location,
  image: "ubuntu-24.04",
  firewalls: [{ firewall: firewall.id }],
  labels: { app: "forge" },
  public_net: { enable_ipv4: true, enable_ipv6: true },
  user_data: userData,
  start_after_create: true,
});
const server = created.server;
console.log(`Creating ${name} (${type}, ${location}) …`);
for (let i = 0; i < 60; i++) {
  const s = (await api("GET", `/servers/${server.id}`)).server;
  if (s.status === "running") break;
  await new Promise((r) => setTimeout(r, 3000));
}
const ip = server.public_net.ipv4.ip;
const host = domain === "auto" ? `${ip.replaceAll(".", "-")}.sslip.io` : domain;
const url = `https://${host}`;
console.log(JSON.stringify({ id: server.id, ip, url, appToken, updateToken, pair: `forge://pair?url=${encodeURIComponent(url)}&token=${appToken}` }, null, 2));
if (domain !== "auto") console.log(`Point an A record for ${domain} at ${ip} now.`);
console.log("Forge installs itself in about 5-10 minutes; then open the pairing link on your iPhone.");
console.log(`Update it later without SSH: FORGE_UPDATE_TOKEN=<updateToken> node scripts/update.mjs ${url}`);

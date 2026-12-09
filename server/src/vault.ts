import { createCipheriv, createDecipheriv, createHmac, randomBytes } from "node:crypto";
import { chmodSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import type { Env } from "./env.ts";

/**
 * Encryption at rest for stored credentials (secrets, MCP connection keys and OAuth tokens).
 * AES-256-GCM with a 32-byte key in secret.key next to forge.env (/etc/forge/secret.key), created 0600 on
 * first use. The database alone (a backup of /srv/forge) can't reveal a value.
 */
export class Vault {
  private key: Buffer;
  constructor(keyFile: string) {
    let key: Buffer | undefined;
    try {
      key = Buffer.from(readFileSync(keyFile, "utf8").trim(), "base64");
    } catch {
      // first use
    }
    if (!key || key.length !== 32) {
      key = randomBytes(32);
      mkdirSync(dirname(keyFile), { recursive: true });
      writeFileSync(keyFile, key.toString("base64") + "\n", { mode: 0o600 });
      chmodSync(keyFile, 0o600);
    }
    this.key = key;
  }

  seal(plain: string): string {
    const iv = randomBytes(12);
    const c = createCipheriv("aes-256-gcm", this.key, iv);
    const body = Buffer.concat([c.update(plain, "utf8"), c.final()]);
    return "v1:" + Buffer.concat([iv, c.getAuthTag(), body]).toString("base64");
  }

  /** A keyed hash (for tokens the server can check without storing them). */
  mac(data: string): string {
    return createHmac("sha256", this.key).update(data).digest("base64url");
  }

  open(sealed: string): string {
    if (!sealed.startsWith("v1:")) throw new Error("unknown secret format");
    const raw = Buffer.from(sealed.slice(3), "base64");
    const d = createDecipheriv("aes-256-gcm", this.key, raw.subarray(0, 12));
    d.setAuthTag(raw.subarray(12, 28));
    return Buffer.concat([d.update(raw.subarray(28)), d.final()]).toString("utf8");
  }
}

const vaults = new WeakMap<Env, Vault>();

export function keyFileOf(env: Env): string {
  return process.env.FORGE_SECRET_KEY_FILE || (env.ENV_FILE ? join(dirname(env.ENV_FILE), "secret.key") : join(env.DATA_DIR, "secret.key"));
}

export function vaultOf(env: Env): Vault {
  let v = vaults.get(env);
  if (!v) {
    v = new Vault(keyFileOf(env));
    vaults.set(env, v);
  }
  return v;
}

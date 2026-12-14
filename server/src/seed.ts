import { existsSync, readFileSync, rmSync } from "node:fs";
import { join } from "node:path";
import { audit } from "./audit.ts";
import { editorSettings, setEditorSettings } from "./coedit.ts";
import type { Ctx } from "./context.ts";
import { connectOffice, setNextcloud } from "./officeconnect.ts";
import { nextcloudPassword, nextcloudView } from "./officedesk.ts";

/**
 * The installer's one-shot hand-over (office/deploy/server/forge-office.sh, "seed_forge"): DATA_DIR/config/
 * office-seed.env, root only (600), KEY=VALUE lines. At startup Forge moves what it holds into its vault and
 * deletes the file, so the secrets are never kept in plain text after the first start:
 *
 *   ONLYOFFICE_JWT_SECRET   -> the live editor's JWT secret (coedit.ts), sealed
 *   NEXTCLOUD_URL, NEXTCLOUD_USER, NEXTCLOUD_APP_PASSWORD, NEXTCLOUD_ROOT
 *                           -> the Office account (officedesk.ts), the app password sealed
 *   and, with FORGE_DESK_URL set and no "office" connection yet, that connection for every team.
 *
 * Idempotent: the same values again change nothing (the installer re-writes the file on every install and
 * update with the values it keeps in /etc/forge-office/office.env, so nothing is rotated by accident).
 */

export const SEED_FILE = "office-seed.env";
export const seedPath = (dataDir: string) => join(dataDir, "config", SEED_FILE);

export function parseSeed(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const raw of text.split(/\r?\n/)) {
    const m = /^([A-Z_]+)=(.*)$/.exec(raw.trim());
    if (m) out[m[1]] = m[2];
  }
  return out;
}

export interface SeedResult {
  found: boolean;
  editor: "set" | "same" | "none";
  nextcloud: "set" | "same" | "none";
  connection: "added" | "kept" | "none";
}

export async function importOfficeSeed(ctx: Ctx): Promise<SeedResult> {
  const res: SeedResult = { found: false, editor: "none", nextcloud: "none", connection: "none" };
  const file = seedPath(ctx.env.DATA_DIR);
  if (!existsSync(file)) return res;
  res.found = true;
  const s = parseSeed(readFileSync(file, "utf8"));
  if (s.ONLYOFFICE_JWT_SECRET) {
    if (editorSettings(ctx.env).secret === s.ONLYOFFICE_JWT_SECRET) res.editor = "same";
    else {
      setEditorSettings(ctx.env, { jwtSecret: s.ONLYOFFICE_JWT_SECRET });
      res.editor = "set";
    }
  }
  if (s.NEXTCLOUD_URL && s.NEXTCLOUD_USER && s.NEXTCLOUD_APP_PASSWORD) {
    const v = nextcloudView(ctx.env);
    const root = s.NEXTCLOUD_ROOT || "/";
    let same = false;
    try {
      same = !!v && v.url === s.NEXTCLOUD_URL.replace(/\/+$/, "") && v.user === s.NEXTCLOUD_USER && v.root === root && nextcloudPassword(ctx.env) === s.NEXTCLOUD_APP_PASSWORD;
    } catch {
      same = false;
    }
    if (same) res.nextcloud = "same";
    else {
      await setNextcloud(ctx, { url: s.NEXTCLOUD_URL, user: s.NEXTCLOUD_USER, appPassword: s.NEXTCLOUD_APP_PASSWORD, root });
      res.nextcloud = "set";
    }
  }
  if (ctx.env.DESK_URL) {
    const has = await ctx.db.prepare("SELECT 1 AS x FROM connections WHERE name = 'office'").first();
    if (has) res.connection = "kept";
    else {
      await connectOffice(ctx, {});
      res.connection = "added";
    }
  }
  rmSync(file, { force: true });
  await audit(ctx.db, { actor: "installer", action: "office.seed", target: "office-seed.env", detail: { ...res } });
  return res;
}

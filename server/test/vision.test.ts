import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { activeIds, setRunQuery } from "../src/agents.ts";
import type { Env } from "../src/env.ts";
import { handle } from "../src/index.ts";
import { readSteer, visionTiers } from "../src/vision.ts";
import { type Harness, jsonReply, makeHarness, req, until } from "./helpers.ts";

/**
 * Bots are steered off files their model cannot read: images and PDFs unless the bot's tier is listed in
 * MODEL_VISION_TIERS (or the model is Claude itself, when nothing is set), and workbooks always (the Desk tools
 * read those properly). Every other path is untouched.
 */

const base = { ANTHROPIC_BASE_URL: "https://api.anthropic.com" } as Env;
const local = { ANTHROPIC_BASE_URL: "http://10.0.0.9:4000", MODEL_PROVIDER: "anthropic" } as Env;
const openai = { ANTHROPIC_BASE_URL: "http://10.0.0.9:8000/v1", MODEL_PROVIDER: "openai" } as Env;

describe("visionTiers", () => {
  it("parses a comma list of tiers, ignoring case, spaces and unknown names", () => {
    expect([...visionTiers({ ...local, MODEL_VISION_TIERS: " Build, deep ,bogus" })].sort()).toEqual(["build", "deep"]);
    expect([...visionTiers({ ...local, MODEL_VISION_TIERS: "none" })]).toEqual([]);
  });
  it("unset: every tier on the official Anthropic API or the Claude plan, none on any other host", () => {
    expect([...visionTiers(base)].sort()).toEqual(["build", "deep", "fast"]);
    expect([...visionTiers(local)]).toEqual([]);
    expect([...visionTiers(openai)]).toEqual([]);
    expect([...visionTiers(local, { subscription: true })].sort()).toEqual(["build", "deep", "fast"]);
  });
  it("set: exactly what is listed, even on the official API", () => {
    expect([...visionTiers({ ...base, MODEL_VISION_TIERS: "deep" })]).toEqual(["deep"]);
  });
});

describe("readSteer", () => {
  const images = ["/workspace/in/scan.png", "/workspace/in/Photo.JPG", "/workspace/a.jpeg", "/workspace/a.gif", "/workspace/a.webp", "/workspace/a.bmp", "/workspace/a.tif", "/workspace/a.tiff", "/workspace/a.heic"];
  const pdfs = ["/workspace/in/invoice.pdf", "/workspace/in/REPORT.PDF"];
  const books = ["/workspace/in/ledger.xlsx", "/workspace/in/macro.xlsm", "/workspace/in/old.xls", "/workspace/in/big.xlsb", "/workspace/in/calc.ods", "/workspace/in/LEDGER.XLSX"];
  const others = ["/workspace/notes.md", "/workspace/data.csv", "/workspace/src/app.ts", "/workspace/logo.svg", "/workspace/pdf/readme.txt", "/workspace/xlsx", "/workspace/a.pdf.txt", ""];
  const tiers = ["fast", "build", "deep"] as const;

  it("text-only tiers are refused images and PDFs, with a reason that names the Desk tools", () => {
    const env = { ...local, MODEL_VISION_TIERS: "deep" };
    for (const tier of ["fast", "build"] as const)
      for (const p of [...images, ...pdfs]) {
        const m = readSteer(env, tier, p);
        expect(m, `${tier} ${p}`).toBeTruthy();
        expect(m).toContain("get_extraction");
      }
    for (const p of [...images, ...pdfs]) expect(readSteer(env, "deep", p), p).toBeNull();
  });

  it("workbooks are refused on every tier and every provider, pointing at xlsx_inspect", () => {
    for (const env of [base, local, openai, { ...local, MODEL_VISION_TIERS: "fast,build,deep" }])
      for (const tier of tiers)
        for (const p of books) {
          const m = readSteer(env, tier, p);
          expect(m, `${tier} ${p}`).toContain("xlsx_inspect");
          expect(m).toContain("get_extraction");
        }
  });

  it("Claude on the official API keeps reading images and PDFs when nothing is set", () => {
    for (const tier of tiers) for (const p of [...images, ...pdfs]) expect(readSteer(base, tier, p)).toBeNull();
  });

  it("a local model with nothing set is refused images and PDFs on every tier", () => {
    for (const env of [local, openai]) for (const tier of tiers) for (const p of [...images, ...pdfs]) expect(readSteer(env, tier, p)).toBeTruthy();
  });

  it("changes nothing for any other path", () => {
    for (const env of [base, local, openai]) for (const tier of tiers) for (const p of others) expect(readSteer(env, tier, p), p).toBeNull();
  });
});

describe("in a background run", () => {
  let h: Harness;
  const call = async (method: string, path: string, body?: unknown) => {
    const r = await handle(req(method, path, body), h.ctx);
    return { status: r.status, body: (await r.json().catch(() => null)) as any };
  };
  beforeEach(async () => {
    h = makeHarness();
    (h.ctx.client as any).messages.create = async () => jsonReply({ memory_ops: [], skill_ops: [] });
    h.ctx.env.ANTHROPIC_BASE_URL = "http://10.0.0.9:4000";
    h.ctx.env.MODEL_VISION_TIERS = "deep";
    // a set window means the run never asks the (unreachable) provider for its /models listing
    h.ctx.env.MODEL_CONTEXT_WINDOW = "32768";
    await call("PUT", "/bots/clerk", { id: "clerk", name: "Clerk", role: "Keys invoices", mode: "fast", machine: "askRisky" });
    await call("PUT", "/chats/c1", { id: "c1", title: "Desk", botIds: ["clerk"] });
  });
  afterEach(async () => {
    await h.settle();
    await until(() => activeIds().length === 0);
    await h.settle();
  });

  it("canUseTool denies Read on a PDF and a workbook for a text-only tier, and allows other reads", async () => {
    const decisions: Record<string, { behavior: string; message?: string }> = {};
    setRunQuery(((args: { options: any }) =>
      (async function* () {
        yield { type: "system", subtype: "init", session_id: "s1", uuid: "i1" };
        for (const p of ["/workspace/in/invoice.pdf", "/workspace/in/ledger.xlsx", "/workspace/notes.md"])
          decisions[p] = await args.options.canUseTool("Read", { file_path: p }, { signal: new AbortController().signal, toolUseID: p });
        yield { type: "assistant", uuid: "a1", session_id: "s1", parent_tool_use_id: null, message: { content: [{ type: "text", text: "STATUS: done\nRead." }] } };
        yield { type: "result", subtype: "success", uuid: "r1", session_id: "s1", total_cost_usd: 0.01, result: "done" };
      })()) as never);
    expect((await call("POST", "/runs", { chatId: "c1", botId: "clerk", prompt: "key the invoice" })).status).toBe(200);
    await until(() => Object.keys(decisions).length === 3, 5000);
    expect(decisions["/workspace/in/invoice.pdf"].behavior).toBe("deny");
    expect(decisions["/workspace/in/invoice.pdf"].message).toContain("get_extraction");
    expect(decisions["/workspace/in/ledger.xlsx"].behavior).toBe("deny");
    expect(decisions["/workspace/in/ledger.xlsx"].message).toContain("xlsx_inspect");
    expect(decisions["/workspace/notes.md"].behavior).toBe("allow");
  });
});

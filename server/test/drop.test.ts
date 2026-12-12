import { describe, expect, it } from "vitest";
import { acceptsDrag, classifyFile, droppedText, insertAt, textOnlyRefusal } from "../web/src/ui/dropcore.ts";

describe("drag and drop into a composer", () => {
  it("sorts dropped files into the chat's attachment kinds", () => {
    expect(classifyFile({ name: "a.png", type: "image/png", size: 10 })).toEqual({ kind: "image" });
    expect(classifyFile({ name: "a.pdf", type: "application/pdf", size: 10 })).toEqual({ kind: "pdf" });
    expect(classifyFile({ name: "a.pdf", type: "", size: 10 })).toEqual({ kind: "pdf" });
    expect(classifyFile({ name: "notes.md", type: "", size: 10 })).toEqual({ kind: "text" });
    expect(classifyFile({ name: "x.json", type: "application/json", size: 10 })).toEqual({ kind: "text" });
    expect(classifyFile({ name: "main.ts", type: "video/mp2t", size: 10 }).kind).toBe("text");
  });

  it("refuses what the chat can't take, saying why", () => {
    const r = (f: { name: string; type: string; size: number }) => {
      const k = classifyFile(f);
      return k.kind === "refused" ? k.reason : null;
    };
    expect(r({ name: "a.tiff", type: "image/tiff", size: 10 })).toMatch(/PNG, JPEG, WebP or GIF/);
    expect(r({ name: "big.pdf", type: "application/pdf", size: 11_000_000 })).toMatch(/over 10 MB/);
    expect(r({ name: "big.txt", type: "text/plain", size: 400_000 })).toMatch(/over 300 KB/);
    expect(r({ name: "a.zip", type: "application/zip", size: 10 })).toMatch(/can't be attached/);
    expect(r({ name: "a.mp4", type: "video/mp4", size: 10 })).toMatch(/can't be attached/);
  });

  it("text-only boxes take text files and refuse images and PDFs", () => {
    expect(textOnlyRefusal({ name: "brief.txt", type: "text/plain", size: 10 })).toBeNull();
    expect(textOnlyRefusal({ name: "a.png", type: "image/png", size: 10 })).toMatch(/takes text/);
    expect(textOnlyRefusal({ name: "a.pdf", type: "application/pdf", size: 10 })).toMatch(/takes text/);
  });

  it("a dragged link wins over its text, comments left out", () => {
    expect(droppedText("# title\nhttps://a.example/x\r\nhttps://b.example", "Link title")).toBe("https://a.example/x\nhttps://b.example");
    expect(droppedText("", "plain words")).toBe("plain words");
  });

  it("inserts at the caret without running into the words around it", () => {
    expect(insertAt("look at please", 7, 7, "https://x.example")).toEqual({ value: "look at https://x.example please", caret: 25 });
    expect(insertAt("", 0, 0, "hi")).toEqual({ value: "hi", caret: 2 });
    expect(insertAt("ab", 1, 1, "x\ny").value).toBe("a\nx\ny\nb");
    expect(insertAt("replace ME now", 8, 10, "you").value).toBe("replace you now");
  });

  it("only highlights for drags that carry files, text or links", () => {
    expect(acceptsDrag(["Files"])).toBe(true);
    expect(acceptsDrag(["text/uri-list", "text/plain"])).toBe(true);
    expect(acceptsDrag(["application/x-moz-node"])).toBe(false);
  });
});

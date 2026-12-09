import DOMPurify from "dompurify";
import { Marked, type Tokens } from "marked";
import { memo, useEffect, useMemo, useRef } from "react";

// Bot output is untrusted: raw HTML is shown as text, links are limited to http(s)/mailto and open in a new
// tab without a referrer, and images are never loaded (they become links).

const escape = (s: string) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
const safeHref = (href: string) => (/^(https?:|mailto:)/i.test(href.trim()) ? href.trim() : null);

const marked = new Marked({
  gfm: true,
  breaks: true,
  renderer: {
    html({ text }: Tokens.HTML | Tokens.Tag) {
      return escape(text);
    },
    link(this: any, { href, tokens }: Tokens.Link) {
      const inner = this.parser.parseInline(tokens);
      const url = safeHref(href);
      return url ? `<a href="${escape(url)}">${inner}</a>` : inner;
    },
    image({ href, text }: Tokens.Image) {
      const url = safeHref(href);
      const label = escape(text || "image");
      return url ? `<a class="img-link" href="${escape(url)}">${label}</a>` : label;
    },
    code({ text, lang }: Tokens.Code) {
      const l = (lang ?? "").match(/^[\w+-]+/)?.[0] ?? "";
      return `<pre><code${l ? ` class="language-${escape(l)}"` : ""}>${escape(text)}</code></pre>`;
    },
  },
});

let hooked = false;
function purify(html: string): string {
  if (!hooked) {
    DOMPurify.addHook("afterSanitizeAttributes", (node) => {
      if (node.tagName === "A") {
        const href = node.getAttribute("href") ?? "";
        if (!safeHref(href)) node.removeAttribute("href");
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      }
    });
    hooked = true;
  }
  return DOMPurify.sanitize(html, { FORBID_TAGS: ["img", "style", "form", "input", "iframe", "svg", "math"], FORBID_ATTR: ["style", "src"], ADD_ATTR: ["target"] });
}

let hljs: Promise<typeof import("highlight.js/lib/common").default> | undefined;

export const Markdown = memo(function Markdown({ text, streaming }: { text: string; streaming?: boolean }) {
  const html = useMemo(() => purify(marked.parse(text, { async: false }) as string), [text]);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (streaming || !ref.current) return;
    const blocks = ref.current.querySelectorAll<HTMLElement>("pre code");
    if (!blocks.length) return;
    hljs ??= import("highlight.js/lib/common").then((m) => m.default);
    void hljs.then((h) => {
      blocks.forEach((b) => {
        if (b.dataset.highlighted || b.textContent!.length > 50_000) return;
        if (!/language-/.test(b.className)) {
          const r = h.highlightAuto(b.textContent ?? "");
          b.innerHTML = r.value; // highlight.js escapes the text it wraps
          b.dataset.highlighted = "yes";
        } else h.highlightElement(b);
      });
    });
  }, [html, streaming]);
  return <div ref={ref} className="md" dangerouslySetInnerHTML={{ __html: html }} />;
});

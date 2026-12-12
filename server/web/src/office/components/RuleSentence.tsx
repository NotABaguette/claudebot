// A workbook rule as one sentence in the reader's language, using the workbook's own header names (DESIGN.md
// section 6). The rule's MessageTemplate key picks the sentence from the rules strings file; its params (header
// names and values as written in the source, any script) are each isolated so they never reorder the sentence.
// Without a template for the key, the rule's own text in the reader's language is used, then its English text.
import type { LocalizedText, MessageTemplate } from "../contract.gen.ts";
import { interpolate, lookup, useLang } from "../i18n/index.tsx";

export interface RuleLike {
  kind?: string;
  template?: MessageTemplate | null;
  text?: LocalizedText | null;
}

export function RuleSentence({ rule }: { rule: RuleLike }) {
  const { lang } = useLang();
  const tpl = rule.template ? lookup("rules", lang, rule.template.key) : undefined;
  if (tpl && rule.template) {
    const params = Object.fromEntries(Object.entries(rule.template.params ?? {}).map(([k, v]) => [k, v == null ? "" : String(v)]));
    return (
      <span className="o-rule" data-key={rule.template.key}>
        {interpolate(tpl, params)}
      </span>
    );
  }
  const text = rule.text as Partial<Record<string, string>> | null | undefined;
  const own = text?.[lang] ?? text?.en;
  if (own) {
    return (
      <span className="o-rule" dir="auto">
        {own}
      </span>
    );
  }
  // Nothing to say it with: show the key and its parameters, as data.
  const key = rule.template?.key ?? rule.kind ?? "rule";
  const params = Object.entries(rule.template?.params ?? {});
  return (
    <span className="o-rule raw">
      <bdi dir="ltr">{key}</bdi>
      {params.map(([k, v]) => (
        <bdi key={k} dir="auto">
          {" "}
          {k}: {String(v)}
        </bdi>
      ))}
    </span>
  );
}

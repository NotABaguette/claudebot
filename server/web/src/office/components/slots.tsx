// Shell slots that later packages fill: the feedback button (FB1) and the synthetic-data banner (SD1 desks).
import { FlaskConical } from "lucide-react";
import { createContext, useContext, type ReactNode } from "react";
import type { DeskMembership } from "../contract.gen.ts";
import { useT } from "../i18n/index.tsx";

/** What the shell knows when it renders the feedback button: the screen and desk the person is looking at. */
export interface FeedbackContextValue {
  screen: string;
  deskId: string | null;
}

export type FeedbackRenderer = (ctx: FeedbackContextValue) => ReactNode;

const FeedbackRendererContext = createContext<FeedbackRenderer | null>(null);

/** FB1 provides its button here (OfficeApp's `feedback` prop); until then the slot renders nothing. */
export const FeedbackProvider = FeedbackRendererContext.Provider;

export function FeedbackSlot(ctx: FeedbackContextValue) {
  const render = useContext(FeedbackRendererContext);
  return (
    <div className="o-feedback-slot" data-slot="feedback">
      {render?.(ctx)}
    </div>
  );
}

/**
 * True for a desk holding synthetic (demo) data. Contract 1.1.0 has no flag for it on Desk or DeskMembership, so
 * until one is added the demo desk is recognised by its id (dsk_demo...), which SD1 creates. Every screen of such
 * a desk carries the banner.
 */
export function isSyntheticDesk(d: Pick<DeskMembership, "desk_id"> & { synthetic?: boolean }): boolean {
  return d.synthetic === true || /^dsk_demo(?:_|$)/.test(d.desk_id);
}

export function SyntheticBanner() {
  const t = useT("shell");
  return (
    <div className="o-synthetic" role="note" data-synthetic="true">
      <FlaskConical aria-hidden="true" />
      <strong>{t("synthetic.title")}</strong>
      <span>{t("synthetic.body")}</span>
    </div>
  );
}

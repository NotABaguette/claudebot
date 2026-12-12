// Mixed-direction text. Office content is Persian, Arabic and English side by side with Latin codes, file names
// and numbers. Two rules keep a row readable in either direction:
//   1. text that people or files wrote is `dir="auto"`: it takes its direction from its own first strong letter;
//   2. a code, id, file name or number inside a sentence is isolated in <bdi>, so it never drags the
//      punctuation and words around it to the other side.
import type { ReactNode } from "react";

/** Text as written (a desk name, a header, a person's name): its own direction, isolated from its neighbours. */
export function Text({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <bdi dir="auto" className={className}>
      {children}
    </bdi>
  );
}

/** A Latin code or identifier (PO-1042, fil_purchases, F390): always left to right, isolated. */
export function Code({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <bdi dir="ltr" className={`o-code${className ? ` ${className}` : ""}`}>
      {children}
    </bdi>
  );
}

/** One row of a list: a title and meta items, each item isolated so the row reads right in both directions. */
export function ListRow({ title, meta, end }: { title: ReactNode; meta?: ReactNode[]; end?: ReactNode }) {
  return (
    <div className="o-row" role="listitem">
      <div className="o-row-main">
        <div className="o-row-title">{title}</div>
        {!!meta?.length && (
          <div className="o-row-meta">
            {meta.map((m, i) => (
              <bdi key={i}>{m}</bdi>
            ))}
          </div>
        )}
      </div>
      {end && <div className="o-row-end">{end}</div>}
    </div>
  );
}

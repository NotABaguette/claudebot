import type { CSSProperties } from "react";
import type { Bot } from "../types.ts";

// Every bot gets a colour of its own, picked from its id, so a group chat reads at a glance.
export const HUES = ["#e0592a", "#2f7d6d", "#4062c9", "#a0469e", "#c48a12", "#2c8fb3", "#c23d5c", "#5f6b3a", "#7a55d6", "#3a7f3f"];

export function hueOf(id = ""): string {
  let h = 0;
  for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0;
  return HUES[h % HUES.length];
}

type Size = "xs" | "sm" | "md" | "lg" | "xl";
type Who = Pick<Bot, "id" | "emoji"> & { name?: string };

export function Avatar({ bot, size = "md", title }: { bot?: Who; size?: Size; title?: string }) {
  return (
    <span className={`ava${size === "md" ? "" : ` ${size}`}`} style={{ "--hue": hueOf(bot?.id) } as CSSProperties} title={title ?? bot?.name} aria-hidden={!title}>
      {bot?.emoji || "🤖"}
    </span>
  );
}

export function AvatarStack({ bots, size = "sm", max = 3 }: { bots: (Who | undefined)[]; size?: Size; max?: number }) {
  const list = bots.filter(Boolean) as Who[];
  return (
    <span className="ava-stack">
      {list.slice(0, max).map((b) => (
        <Avatar key={b.id} bot={b} size={size} />
      ))}
    </span>
  );
}

export function nameStyle(id?: string): CSSProperties {
  return { "--hue": hueOf(id) } as CSSProperties;
}

/** The Forge mark: a spark over an anvil. */
export function Mark({ size = 24 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="var(--ember)" />
      <path d="M7 19.5h18l-2.2 2.6H18l1.2 3.4h-6.4l1.2-3.4H9.2z" fill="#fff" />
      <path d="M16.6 5.5c.4 2.6 3.4 3.9 3.4 7.2a4 4 0 0 1-8 .2c0-1.5.7-2.6 1.6-3.5.1 1.1.7 1.9 1.5 2.1-.4-2.3.5-4.5 1.5-6z" fill="#fff" />
    </svg>
  );
}

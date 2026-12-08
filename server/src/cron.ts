/** Five-field cron (minute hour day-of-month month day-of-week) evaluated in an IANA time zone. */

const NAMES: Record<string, number> = { jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12, sun: 0, mon: 1, tue: 2, wed: 3, thu: 4, fri: 5, sat: 6 };
const RANGES: [number, number][] = [[0, 59], [0, 23], [1, 31], [1, 12], [0, 7]];

export interface Cron {
  sets: Set<number>[];
  domStar: boolean;
  dowStar: boolean;
}

function num(s: string): number {
  const v = NAMES[s.toLowerCase()] ?? Number(s);
  if (!Number.isInteger(v)) throw new Error(`bad cron value ${s}`);
  return v;
}

export function parseCron(expr: string): Cron {
  const fields = expr.trim().split(/\s+/);
  if (fields.length !== 5) throw new Error("cron must have 5 fields");
  const sets = fields.map((field, i) => {
    const [lo, hi] = RANGES[i];
    const set = new Set<number>();
    for (const part of field.split(",")) {
      const [range, stepS] = part.split("/");
      const step = stepS ? Number(stepS) : 1;
      if (!Number.isInteger(step) || step < 1) throw new Error(`bad cron step ${part}`);
      let a = lo;
      let b = hi;
      if (range !== "*") {
        const [x, y] = range.split("-");
        a = num(x);
        b = y !== undefined ? num(y) : stepS ? hi : a;
      }
      if (a < lo || b > hi || a > b) throw new Error(`cron value out of range: ${part}`);
      for (let v = a; v <= b; v += step) set.add(i === 4 && v === 7 ? 0 : v);
    }
    return set;
  });
  return { sets, domStar: fields[2] === "*", dowStar: fields[4] === "*" };
}

export function zonedParts(date: Date, timeZone: string): { minute: number; hour: number; day: number; month: number; weekday: number; key: string } {
  const f = new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", weekday: "short" });
  const p: Record<string, string> = {};
  for (const x of f.formatToParts(date)) p[x.type] = x.value;
  const weekday = NAMES[p.weekday.toLowerCase().slice(0, 3)];
  const minute = Number(p.minute);
  const hour = Number(p.hour) % 24;
  return { minute, hour, day: Number(p.day), month: Number(p.month), weekday, key: `${p.year}-${p.month}-${p.day}T${hour}:${minute}` };
}

export function cronMatches(c: Cron, date: Date, timeZone: string): boolean {
  const t = zonedParts(date, timeZone);
  if (!c.sets[0].has(t.minute) || !c.sets[1].has(t.hour) || !c.sets[3].has(t.month)) return false;
  const dom = c.sets[2].has(t.day);
  const dow = c.sets[4].has(t.weekday);
  if (c.domStar && c.dowStar) return true;
  if (c.domStar) return dow;
  if (c.dowStar) return dom;
  return dom || dow; // classic cron: either day field may match
}

/** The next `n` firing times after `from` (searches up to a year ahead). */
export function upcoming(expr: string, timeZone: string, from = new Date(), n = 3): string[] {
  const c = parseCron(expr);
  const out: string[] = [];
  let t = Math.floor(from.getTime() / 60_000) * 60_000 + 60_000;
  const end = t + 366 * 24 * 60 * 60_000;
  for (; t < end && out.length < n; t += 60_000) {
    if (cronMatches(c, new Date(t), timeZone)) out.push(new Date(t).toISOString());
  }
  return out;
}

export function validTimeZone(tz: string): boolean {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

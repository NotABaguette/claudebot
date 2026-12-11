import { lookup } from "node:dns/promises";
import { isIP } from "node:net";

/**
 * Private, loopback, link-local (cloud metadata), carrier-grade NAT and multicast addresses: places a request
 * on a bot's or the app's behalf must never reach (the updater, the model proxy, the cloud's metadata service).
 */
export function privateAddress(ip: string): boolean {
  if (isIP(ip) === 6) {
    const v = ip.toLowerCase();
    if (v.startsWith("::ffff:")) return privateAddress(v.slice(7));
    return v === "::1" || v === "::" || v.startsWith("fc") || v.startsWith("fd") || v.startsWith("fe80") || v.startsWith("ff");
  }
  const [a, b] = ip.split(".").map(Number);
  return a === 10 || a === 127 || a === 0 || a >= 224 || (a === 169 && b === 254) || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127);
}

/** An IPv6 address as its eight 16-bit groups, or null if it isn't one. */
function groups6(ip: string): number[] | null {
  if (isIP(ip) !== 6) return null;
  let v = ip.toLowerCase().replace(/%.*$/, "");
  const tail = /(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(v);
  if (tail) {
    const [a, b, c, d] = tail.slice(1).map(Number);
    v = `${v.slice(0, tail.index)}${((a << 8) | b).toString(16)}:${((c << 8) | d).toString(16)}`;
  }
  const [head, rest] = v.includes("::") ? v.split("::") : [v, null];
  const h = head ? head.split(":") : [];
  const t = rest ? rest.split(":") : [];
  const all = rest === null ? h : [...h, ...Array<string>(8 - h.length - t.length).fill("0"), ...t];
  if (all.length !== 8) return null;
  return all.map((x) => Number.parseInt(x, 16));
}

const v4 = (hi: number, lo: number) => `${hi >> 8}.${hi & 255}.${lo >> 8}.${lo & 255}`;

/**
 * The IPv4 address hidden in an IPv6 one, if any: mapped (::ffff:0:0/96), IPv4-compatible (::/96), NAT64
 * (64:ff9b::/96 and 64:ff9b:1::/48), 6to4 (2002::/16) and Teredo (2001::/32). A check that only looks at the
 * IPv6 form would let 169.254.169.254 through in any of these spellings.
 */
export function embeddedV4(ip: string): string | null {
  const g = groups6(ip);
  if (!g) return null;
  const zero = (from: number, to: number) => g.slice(from, to).every((x) => x === 0);
  if (zero(0, 5) && g[5] === 0xffff) return v4(g[6], g[7]);
  if (zero(0, 6) && (g[6] !== 0 || g[7] > 1)) return v4(g[6], g[7]);
  if (g[0] === 0x64 && g[1] === 0xff9b && (zero(2, 6) || g[2] === 1)) return v4(g[6], g[7]);
  if (g[0] === 0x2002) return v4(g[1], g[2]);
  if (g[0] === 0x2001 && g[1] === 0) return v4(g[6] ^ 0xffff, g[7] ^ 0xffff);
  return null;
}

/** A private address in any spelling, the IPv4 forms hidden in IPv6 included. */
export function privateAnyForm(ip: string): boolean {
  const e = embeddedV4(ip);
  return privateAddress(ip) || (e !== null && privateAddress(e));
}

const METADATA_V6 = new Set(["fd00:ec2:0:0:0:0:0:254", "fd20:ce:0:0:0:0:0:254"]);

/**
 * With FORGE_ALLOW_PRIVATE_MCP: may a connection reach this address? An allowlist: public addresses, RFC 1918,
 * carrier-grade NAT (100.64.0.0/10), loopback and IPv6 unique-local (fc00::/7), minus the cloud metadata
 * services. Everything else that isn't public (link-local, 0.0.0.0/8, multicast, reserved) is refused, and an
 * IPv4 address hidden in an IPv6 one is judged as IPv4.
 */
export function lanAllowed(ip: string): boolean {
  const kind = isIP(ip);
  if (kind === 4) {
    const [a, b] = ip.split(".").map(Number);
    if (ip === "100.100.100.200") return false; // Alibaba Cloud metadata, inside 100.64.0.0/10
    if (a === 10 || a === 127 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) || (a === 100 && b >= 64 && b <= 127)) return true;
    return !privateAddress(ip); // public yes; 0/8, 169.254/16 and 224+ no
  }
  const g = groups6(ip);
  if (!g) return false;
  if (g.every((x) => x === 0)) return false; // ::
  if (g.slice(0, 7).every((x) => x === 0) && g[7] === 1) return true; // ::1
  const e = embeddedV4(ip);
  if (e !== null) return lanAllowed(e);
  if (METADATA_V6.has(g.map((x) => x.toString(16)).join(":"))) return false;
  if ((g[0] & 0xfe00) === 0xfc00) return true; // fc00::/7 unique-local
  return (g[0] & 0xe000) === 0x2000; // global unicast 2000::/3; link-local, multicast and reserved are refused
}

export const METADATA_NAMES = new Set(["metadata", "metadata.google.internal", "metadata.goog", "instance-data", "instance-data.ec2.internal"]);

export type Resolver = (host: string) => Promise<string[]>;

export const systemResolver: Resolver = async (host) => (await lookup(host, { all: true })).map((a) => a.address);

/**
 * A URL a bot may ask the server to fetch: http(s), no credentials, and a host that resolves only to public
 * addresses. Returns the parsed URL or throws with a reason a bot can read.
 */
export async function checkPublicUrl(raw: string, opts: { resolve?: Resolver; allowPrivate?: boolean; allowLan?: boolean } = {}): Promise<URL> {
  let u: URL;
  try {
    u = new URL(String(raw).trim());
  } catch {
    throw new Error("That isn't a valid URL.");
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") throw new Error("Only http and https URLs can be read.");
  if (u.username || u.password) throw new Error("URLs with a user name or password can't be read.");
  if (opts.allowPrivate) return u;
  const host = u.hostname.replace(/^\[|\]$/g, "").toLowerCase();
  if (opts.allowLan) return checkLanHost(u, host, opts.resolve);
  if (host === "localhost" || host.endsWith(".localhost") || host.endsWith(".internal") || host.endsWith(".local")) throw new Error(`${host} is a local address; only public sites can be read.`);
  let addrs: string[];
  try {
    addrs = isIP(host) ? [host] : await (opts.resolve ?? systemResolver)(host);
  } catch {
    throw new Error(`Can't resolve ${host}.`);
  }
  if (!addrs.length) throw new Error(`Can't resolve ${host}.`);
  if (addrs.some(privateAnyForm)) throw new Error(`${host} is a private or local address; only public sites can be read.`);
  return u;
}

/**
 * allowLan: private addresses are fine (a server on your own network), but no address the host resolves to may
 * be link-local or a cloud metadata service.
 */
async function checkLanHost(u: URL, host: string, resolve?: Resolver): Promise<URL> {
  if (METADATA_NAMES.has(host.replace(/\.$/, ""))) throw new Error(`${host} is a cloud metadata address and is never allowed.`);
  let addrs: string[];
  try {
    addrs = isIP(host) ? [host] : await (resolve ?? systemResolver)(host);
  } catch {
    throw new Error(`Can't resolve ${host}.`);
  }
  if (!addrs.length) throw new Error(`Can't resolve ${host}.`);
  if (!addrs.every(lanAllowed)) throw new Error(`${host} is a link-local, cloud metadata or reserved address and is never allowed.`);
  return u;
}

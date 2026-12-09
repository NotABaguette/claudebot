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

export type Resolver = (host: string) => Promise<string[]>;

export const systemResolver: Resolver = async (host) => (await lookup(host, { all: true })).map((a) => a.address);

/**
 * A URL a bot may ask the server to fetch: http(s), no credentials, and a host that resolves only to public
 * addresses. Returns the parsed URL or throws with a reason a bot can read.
 */
export async function checkPublicUrl(raw: string, opts: { resolve?: Resolver; allowPrivate?: boolean } = {}): Promise<URL> {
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
  if (host === "localhost" || host.endsWith(".localhost") || host.endsWith(".internal") || host.endsWith(".local")) throw new Error(`${host} is a local address; only public sites can be read.`);
  let addrs: string[];
  try {
    addrs = isIP(host) ? [host] : await (opts.resolve ?? systemResolver)(host);
  } catch {
    throw new Error(`Can't resolve ${host}.`);
  }
  if (!addrs.length) throw new Error(`Can't resolve ${host}.`);
  if (addrs.some(privateAddress)) throw new Error(`${host} is a private or local address; only public sites can be read.`);
  return u;
}

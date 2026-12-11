import type { LookupAddress, LookupOneOptions } from "node:dns";
import { request as httpRequest } from "node:http";
import { request as httpsRequest } from "node:https";
import { type LookupFunction, isIP } from "node:net";
import { Readable } from "node:stream";
import { type Resolver, systemResolver } from "./addresses.ts";

/**
 * A fetch whose every connection is checked at the moment of connecting: each address the host resolves to
 * must pass `allowed`, so a name that passed the URL check can't switch to another address for the request
 * itself (DNS rebinding). Redirects are never followed (like redirect: "manual"); the 3xx comes back as is.
 * IP-literal hosts are not looked up, so the URL check already judged the one address they can reach.
 */
export function pinnedFetch(allowed: (ip: string) => boolean, resolve: Resolver = systemResolver): (url: string | URL, init?: RequestInit) => Promise<Response> {
  const lookup = ((hostname: string, options: LookupOneOptions & { all?: boolean }, callback: (err: Error | null, address: string | LookupAddress[], family?: number) => void) => {
    resolve(hostname).then(
      (list) => {
        if (!list.length) return callback(Object.assign(new Error(`Can't resolve ${hostname}`), { code: "ENOTFOUND" }), "", 4);
        const refused = list.find((a) => !allowed(a));
        if (refused) return callback(Object.assign(new Error(`${hostname} resolved to ${refused}, an address this server may not reach`), { code: "EBLOCKED" }), "", 4);
        if (options?.all) return callback(null, list.map((address) => ({ address, family: isIP(address) })));
        callback(null, list[0], isIP(list[0]));
      },
      (e: Error) => callback(Object.assign(new Error(`Can't resolve ${hostname}: ${e.message}`), { code: "ENOTFOUND" }), "", 4),
    );
  }) as unknown as LookupFunction;

  return async (input, init) => {
    const req = new Request(input, init);
    const u = new URL(req.url);
    if (u.protocol !== "http:" && u.protocol !== "https:") throw new TypeError("only http(s)");
    const body = req.body ? Buffer.from(await req.arrayBuffer()) : undefined;
    const headers: Record<string, string> = {};
    req.headers.forEach((v, k) => {
      headers[k] = v;
    });
    return new Promise<Response>((ok, fail) => {
      const send = u.protocol === "https:" ? httpsRequest : httpRequest;
      const r = send(u, { method: req.method, headers, lookup, signal: req.signal }, (res) => {
        const h = new Headers();
        for (let i = 0; i + 1 < res.rawHeaders.length; i += 2) h.append(res.rawHeaders[i], res.rawHeaders[i + 1]);
        const status = res.statusCode ?? 502;
        const empty = req.method === "HEAD" || status === 204 || status === 205 || status === 304;
        if (empty) res.resume();
        ok(new Response(empty ? null : (Readable.toWeb(res) as ReadableStream<Uint8Array>), { status, statusText: res.statusMessage, headers: h }));
      });
      r.on("error", fail);
      r.end(body);
    });
  };
}

import type { CommandPolicy } from "./db.ts";

/**
 * Which commands need the user's OK before a bot runs them on the team machine.
 * Errs toward asking: a false "risky" costs one tap, a missed one can cost the machine.
 */

export interface Risk {
  risky: boolean;
  reason?: string;
}

/** Folders a bot may freely write to (container paths). Others need approval. */
export const SAFE_WRITE_ROOTS = ["/workspace", "/tmp", "/mnt/memory", "/dev/null", "/dev/stdout", "/dev/stderr"];

/** Build outputs and caches that are safe to delete recursively. */
const REBUILDABLE = new Set(["node_modules", "dist", "build", ".next", ".nuxt", "out", "target", "__pycache__", ".cache", "coverage", ".pytest_cache", ".turbo", ".parcel-cache", "venv", ".venv"]);

interface Segment {
  words: string[];
  pipedInto: boolean; // receives stdin from a pipe
}

/** A small shell lexer: splits into simple commands, honoring quotes and escapes. */
export function segments(command: string): Segment[] {
  const out: Segment[] = [];
  let words: string[] = [];
  let word = "";
  let inWord = false;
  let quote: "'" | '"' | null = null;
  let pipedInto = false;
  const endWord = () => {
    if (inWord) words.push(word);
    word = "";
    inWord = false;
  };
  const endSeg = (nextPiped: boolean) => {
    endWord();
    if (words.length) out.push({ words, pipedInto });
    words = [];
    pipedInto = nextPiped;
  };
  for (let i = 0; i < command.length; i++) {
    const c = command[i];
    if (quote) {
      if (c === quote) quote = null;
      else if (c === "\\" && quote === '"' && i + 1 < command.length) word += command[++i];
      else word += c;
      continue;
    }
    if (c === "'" || c === '"') {
      quote = c;
      inWord = true;
      continue;
    }
    if (c === "\\" && i + 1 < command.length) {
      word += command[++i];
      inWord = true;
      continue;
    }
    if (c === "|" && command[i + 1] === "|") {
      endSeg(false);
      i++;
      continue;
    }
    if (c === "|") {
      endSeg(true);
      continue;
    }
    if (c === "&" && command[i + 1] === "&") {
      endSeg(false);
      i++;
      continue;
    }
    if (c === ";" || c === "\n" || c === "&" || c === "(" || c === ")" || c === "`") {
      endSeg(false);
      continue;
    }
    if (c === "$" && command[i + 1] === "(") {
      endSeg(false);
      i++;
      continue;
    }
    if (c === ">" || c === "<") {
      // redirections become their own words: ">", ">>", "2>", then the target
      endWord();
      let op = c;
      if (command[i + 1] === c) op += command[++i];
      if (command[i + 1] === "&") op += command[++i];
      words.push(op);
      continue;
    }
    if (/\s/.test(c)) {
      endWord();
      continue;
    }
    word += c;
    inWord = true;
  }
  endSeg(false);
  return out;
}

const SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh", "fish", "python", "python3", "node", "perl", "ruby", "php"]);
const WRAPPERS = new Set(["env", "time", "nohup", "nice", "ionice", "timeout", "stdbuf", "command", "builtin", "exec", "xargs", "watch"]);

function program(words: string[]): { name: string; args: string[] } | null {
  let i = 0;
  while (i < words.length) {
    const w = words[i];
    if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(w)) {
      i++;
      continue;
    }
    const base = w.split("/").pop() ?? w;
    if (WRAPPERS.has(base)) {
      i++;
      // skip wrapper options and a timeout's duration
      while (i < words.length && (words[i].startsWith("-") || (base === "timeout" && /^\d/.test(words[i])))) i++;
      continue;
    }
    return { name: base, args: words.slice(i + 1) };
  }
  return null;
}

function isSafeWritePath(p: string): boolean {
  if (!p.startsWith("/")) return !p.startsWith("~") && !p.split("/").includes(".."); // relative to /workspace
  const clean = p.replace(/\/+$/, "");
  return SAFE_WRITE_ROOTS.some((r) => clean === r || clean.startsWith(r + "/")) && !clean.split("/").includes("..");
}

function flags(args: string[]): Set<string> {
  const f = new Set<string>();
  for (const a of args) {
    if (a.startsWith("--")) f.add(a);
    else if (a.startsWith("-") && a.length > 1) for (const ch of a.slice(1)) f.add("-" + ch);
  }
  return f;
}

/** git's own options that take the next word as their value (git -C <path>, git -c <name>=<value> ...). */
const GIT_OPTS_WITH_VALUE = new Set(["-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix", "--exec-path", "--list-cmds", "--attr-source"]);

/** The git subcommand after git's own options ("git -C . -c x=y push" -> push), and any alias set with -c. */
function gitCommand(args: string[]): { sub: string | undefined; rest: string[]; alias: boolean } {
  let alias = false;
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (GIT_OPTS_WITH_VALUE.has(a)) {
      if (a === "-c" && /^alias./i.test(args[i + 1] ?? "")) alias = true;
      if (a === "--config-env" && /^alias./i.test(args[i + 1] ?? "")) alias = true;
      i++;
      continue;
    }
    if (/^-c.+/.test(a) && /^-calias./i.test(a)) alias = true;
    if (a.startsWith("-")) continue;
    return { sub: a, rest: args.slice(i + 1), alias };
  }
  return { sub: undefined, rest: [], alias };
}

/** The script of "sh -c 'script'" (also -lc, -ec ...), or null. */
function shellScript(name: string, args: string[]): string | null {
  if (!["sh", "bash", "zsh", "dash", "ksh"].includes(name)) return null;
  const i = args.findIndex((a) => /^-[a-zA-Z]*c[a-zA-Z]*$/.test(a));
  if (i < 0) return null;
  return args.slice(i + 1).find((a) => !a.startsWith("-")) ?? null;
}

function classifySegment(seg: Segment, depth = 0): string | null {
  const words = seg.words;
  // redirections that write outside the workspace
  for (let i = 0; i < words.length - 1; i++) {
    if (/^\d?>>?&?$/.test(words[i]) && !words[i].endsWith("&") && !isSafeWritePath(words[i + 1])) return `writes to ${words[i + 1]}`;
  }
  const prog = program(words.filter((w, i) => !/^\d?[<>]/.test(w) && !(i > 0 && /^\d?[<>]/.test(words[i - 1]))));
  if (!prog) return null;
  const { name, args } = prog;
  const f = flags(args);
  const sub = args.find((a) => !a.startsWith("-"));

  if (name === "sudo" || name === "su" || name === "doas") return "runs as superuser";
  if (seg.pipedInto && SHELLS.has(name)) return "pipes downloaded or generated code into a shell";
  if ((name === "sh" || name === "bash" || name === "zsh") && f.has("-c") && /(curl|wget)\b/.test(args.join(" "))) return "runs downloaded code";
  // "sh -c 'git push'" is the command inside: classify it the same way (bounded nesting)
  const script = shellScript(name, args);
  if (script !== null) {
    if (depth >= 3) return "runs deeply nested shell commands";
    const inner = classifyCommand(script, depth + 1);
    if (inner) return inner;
  }

  if (name === "rm") {
    const recursive = f.has("-r") || f.has("-R") || f.has("--recursive");
    const targets = args.filter((a) => !a.startsWith("-"));
    for (const t of targets) {
      if (t === "/" || t === "~" || t === "*" || t === "." || t === ".." || t.startsWith("~") || t === "/*") return `deletes ${t}`;
      if (t.startsWith("/") && !isSafeWritePath(t)) return `deletes ${t} outside the workspace`;
    }
    if (recursive) {
      const ok = targets.every((t) => t.startsWith("/tmp/") || REBUILDABLE.has(t.replace(/\/+$/, "").split("/").pop() ?? ""));
      if (!ok) return "deletes folders recursively";
    }
    return null;
  }
  if (name === "git") {
    const g = gitCommand(args);
    const sub = g.sub;
    if (g.alias) return "defines a git alias on the command line";
    if (sub === "push") return f.has("--force") || f.has("-f") || args.some((a) => a.startsWith("--force")) ? "force-pushes to a remote" : "pushes to a remote";
    if (sub === "reset" && f.has("--hard")) return "discards uncommitted work (reset --hard)";
    if (sub === "clean" && (f.has("-f") || f.has("--force"))) return "deletes untracked files (git clean)";
    if (sub === "branch" && f.has("-D")) return "force-deletes a branch";
    if (sub === "checkout" && args.includes("--") && args.includes(".")) return "discards local changes";
    if (sub === "restore" && !f.has("--staged")) return "discards local changes";
    if (sub === "filter-branch" || sub === "filter-repo") return "rewrites history";
    return null;
  }
  if (["apt", "apt-get", "aptitude", "yum", "dnf", "apk", "pacman", "zypper", "brew", "snap", "port"].includes(name)) {
    if (args.some((a) => ["install", "add", "remove", "purge", "upgrade", "dist-upgrade", "-S", "-R", "del", "uninstall"].includes(a))) return "changes system packages";
    return null;
  }
  if (["npm", "pnpm", "yarn", "bun"].includes(name)) {
    if (f.has("-g") || f.has("--global") || args.includes("global")) return "installs packages globally";
    if (sub === "publish" || sub === "unpublish" || sub === "deprecate") return "publishes a package";
    return null;
  }
  if (name === "pip" || name === "pip3" || (name.startsWith("python") && args[0] === "-m" && (args[1] === "pip" || args[1] === "pip3"))) {
    const a = name.startsWith("python") ? args.slice(2) : args;
    if (a[0] === "install" && !a.includes("-r") && !a.includes("-e") && !a.includes("--requirement")) return "installs Python packages";
    if (a[0] === "uninstall") return "removes Python packages";
    return null;
  }
  if (["cargo", "twine", "gem", "poetry"].includes(name) && (sub === "publish" || sub === "upload" || sub === "push")) return "publishes a package";
  if (name === "gh" && (sub === "release" || (sub === "repo" && args.includes("delete")))) return "changes a GitHub repository";
  if (["dd", "mkfs", "fdisk", "parted", "sfdisk", "wipefs", "mount", "umount", "losetup", "swapon", "swapoff"].includes(name) || name.startsWith("mkfs.")) return "touches disks or filesystems";
  if ((name === "chmod" || name === "chown" || name === "chgrp") && (f.has("-R") || f.has("--recursive"))) return "changes permissions recursively";
  if ((name === "chmod" || name === "chown") && args.some((a) => a.startsWith("/") && !isSafeWritePath(a))) return "changes permissions outside the workspace";
  if (["docker", "podman", "kubectl", "nerdctl", "ctr", "helm"].includes(name)) return "controls containers or clusters";
  if (["ssh", "scp", "sftp", "rsync", "telnet", "nc", "ncat", "socat"].includes(name)) {
    if (name === "rsync" && !args.some((a) => /^[^/]*:/.test(a) && !a.startsWith("/"))) return null; // local copy
    return "connects to another machine";
  }
  if (["shutdown", "reboot", "halt", "poweroff", "init", "systemctl", "service", "crontab", "iptables", "ufw", "useradd", "userdel", "passwd", "visudo"].includes(name)) return "changes the system";
  if ((name === "kill" || name === "pkill" || name === "killall") && args.some((a) => a === "1" || a === "-1")) return "kills every process";
  if ((name === "tee" || name === "cp" || name === "mv" || name === "ln" || name === "install" || name === "truncate") && args.some((a) => a.startsWith("/") && !a.startsWith("-") && !isSafeWritePath(a))) {
    // read-only sources are fine; only the last arg is a destination for cp/mv/ln/install
    const dests = name === "tee" || name === "truncate" ? args.filter((a) => !a.startsWith("-")) : [args.filter((a) => !a.startsWith("-")).at(-1) ?? ""];
    const bad = dests.find((d) => d.startsWith("/") && !isSafeWritePath(d));
    if (bad) return `writes to ${bad}`;
  }
  if (name === "curl" || name === "wget") {
    if (args.some((a) => /^-(X|-request)$/.test(a)) && args.some((a) => /^(DELETE|PUT|PATCH)$/i.test(a))) return "changes a remote resource";
    if (args.some((a) => a === "-o" || a === "-O" || a === "--output") && args.some((a) => a.startsWith("/") && !isSafeWritePath(a))) return "downloads outside the workspace";
  }
  if (name === "eval") return "evaluates generated code";
  return null;
}

function classifyCommand(command: string, depth: number): string | null {
  const cmd = command.trim();
  if (!cmd) return null;
  if (/:\(\)\s*\{.*:\|:/.test(cmd)) return "fork bomb";
  if (/base64\s+(-d|--decode)\b[^|]*\|\s*(sh|bash|zsh)\b/.test(cmd)) return "runs encoded code";
  for (const seg of segments(cmd)) {
    const reason = classifySegment(seg, depth);
    if (reason) return reason;
  }
  return null;
}

export function classify(command: string): Risk {
  const reason = classifyCommand(command, 0);
  return reason ? { risky: true, reason } : { risky: false };
}

/** `always`: the user chose to be asked (this bot asks every time, or a rule of theirs says ask), so nobody answers for them. */
export type Decision = { action: "allow" } | { action: "ask"; reason: string; always?: true } | { action: "deny"; reason: string };

/**
 * A bot's machine setting as it applies in a chat. With YOLO mode on, a bot that may use the machine uses it
 * without asking; a bot whose machine access is off stays off (that is what it can do, not how it asks).
 */
export function effectivePolicy(policy: CommandPolicy | undefined, yolo: boolean): CommandPolicy | undefined {
  return yolo && policy !== "off" ? "free" : policy;
}

export function decideCommand(policy: CommandPolicy | undefined, command: string): Decision {
  switch (policy ?? "askRisky") {
    case "off":
      return { action: "deny", reason: "machine access is off for this bot" };
    case "free":
      return { action: "allow" };
    case "askAlways":
      return { action: "ask", reason: "this bot asks before every command", always: true };
    default: {
      const r = classify(command);
      return r.risky ? { action: "ask", reason: r.reason ?? "risky command" } : { action: "allow" };
    }
  }
}

/** File writes by path (container paths). The skills library only changes through review. */
export function decideWrite(policy: CommandPolicy | undefined, path: string): Decision {
  if ((policy ?? "askRisky") === "off") return { action: "deny", reason: "machine access is off for this bot" };
  if (path === "/mnt/memory/skills" || path.startsWith("/mnt/memory/skills/")) return { action: "deny", reason: "the skills library is read-only; draft skills in your bot folder's skill-drafts/" };
  if (policy === "free") return { action: "allow" };
  if (policy === "askAlways") return { action: "ask", reason: "this bot asks before every change", always: true };
  return isSafeWritePath(path) ? { action: "allow" } : { action: "ask", reason: `writes to ${path} outside the workspace` };
}

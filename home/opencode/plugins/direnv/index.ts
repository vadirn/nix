// OpenCode's direnv loader: exports the approved .envrc environment into each
// shell invocation via V2's shell.create.before hook, without mutating the
// shared background service's process.env.
//
// When direnv rejects an unapproved .envrc (such as a brand-new git worktree),
// this plugin delegates once to ~/.claude/hooks/direnv-trust.sh — the same
// auto-trust check Claude Code and Codex use — which allows the worktree's
// .envrc only if it is byte-identical to the main checkout's allowed one, then
// retries `direnv export json`.

import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { homedir, userInfo } from "node:os";
import { delimiter, dirname, join } from "node:path";
import { promisify } from "node:util";

const execFileAsync = promisify(execFile);

const TIMEOUT_MS = 60_000;
const TRUST_TIMEOUT_MS = 5_000;
const MAX_BUFFER = 4 * 1024 * 1024;

function direnvBin(pathEnv?: string): string {
  if (process.env.OPENCODE_DIRENV_BIN) return process.env.OPENCODE_DIRENV_BIN;
  for (const dir of (pathEnv ?? "").split(delimiter)) {
    if (!dir) continue;
    const candidate = join(dir, "direnv");
    if (existsSync(candidate)) return candidate;
  }
  const fallbacks = [
    join("/etc/profiles/per-user", userInfo().username, "bin/direnv"),
    "/opt/homebrew/bin/direnv",
  ];
  for (const candidate of fallbacks) {
    if (existsSync(candidate)) return candidate;
  }
  return "direnv";
}

function trustHook(): string {
  return process.env.OPENCODE_DIRENV_TRUST_HOOK ?? join(homedir(), ".claude/hooks/direnv-trust.sh");
}

function hasEnvrc(startDir: string): boolean {
  let cur = startDir;
  while (true) {
    if (existsSync(join(cur, ".envrc"))) return true;
    const parent = dirname(cur);
    if (parent === cur) return false;
    cur = parent;
  }
}

async function exportDirenv(cwd: string, env: Record<string, string | undefined>): Promise<string> {
  const { stdout } = await execFileAsync(direnvBin(env.PATH), ["export", "json"], {
    cwd,
    env: { ...env, DIRENV_LOG_FORMAT: "" },
    encoding: "utf8",
    timeout: TIMEOUT_MS,
    maxBuffer: MAX_BUFFER,
  });
  return stdout;
}

async function tryAutoTrust(
  cwd: string,
  env: Record<string, string | undefined>,
): Promise<boolean> {
  const hook = trustHook();
  if (!existsSync(hook)) return false;
  try {
    await execFileAsync(hook, [cwd], {
      cwd,
      env,
      encoding: "utf8",
      timeout: TRUST_TIMEOUT_MS,
    });
    return true;
  } catch {
    return false;
  }
}

function parseChanges(stdout: string): Array<[string, string | null]> {
  let changes: unknown;
  try {
    changes = JSON.parse(stdout);
  } catch {
    throw new Error("direnv returned invalid JSON.");
  }
  if (typeof changes !== "object" || changes === null || Array.isArray(changes)) {
    throw new Error("direnv returned an invalid environment diff.");
  }

  const entries = Object.entries(changes as Record<string, unknown>);
  for (const [, value] of entries) {
    if (value !== null && typeof value !== "string") {
      throw new Error("direnv returned an invalid environment value.");
    }
  }
  return entries as Array<[string, string | null]>;
}

export default {
  id: "direnv",
  async setup(ctx: any) {
    await ctx.shell.hook("create.before", async (event: any) => {
      const cwd = typeof event.cwd === "string" ? event.cwd : "";
      if (!cwd) return;

      const mergedEnv: Record<string, string | undefined> = { ...process.env, ...event.env };
      if (!hasEnvrc(cwd) && !mergedEnv.DIRENV_DIR) return;

      let stdout: string;
      try {
        stdout = await exportDirenv(cwd, mergedEnv);
      } catch (err: any) {
        if (err?.code === "ENOENT") {
          throw new Error(
            `direnv binary not found (${direnvBin(mergedEnv.PATH)}). Check PATH for the OpenCode service.`,
          );
        }
        // A fresh git worktree starts blocked until trusted. Try the shared
        // byte-identical trust check once, then retry.
        const trusted = await tryAutoTrust(cwd, mergedEnv);
        if (trusted) {
          try {
            stdout = await exportDirenv(cwd, mergedEnv);
          } catch {
            // direnv's stderr/stdout can contain secrets from .envrc; never forward it.
            throw new Error(
              `Could not load direnv in ${cwd}. Run \`direnv status\` there, or \`direnv allow\` if the .envrc needs approval.`,
            );
          }
        } else {
          throw new Error(
            `Could not load direnv in ${cwd}. Run \`direnv status\` there, or \`direnv allow\` if the .envrc needs approval.`,
          );
        }
      }

      if (!stdout.trim()) return;

      for (const [key, value] of parseChanges(stdout)) {
        // Explicit undefined masks process.env when OpenCode spawns the shell.
        Object.defineProperty(event.env, key, {
          value: value === null ? undefined : value,
          enumerable: true,
          configurable: true,
          writable: true,
        });
      }
    });
  },
};

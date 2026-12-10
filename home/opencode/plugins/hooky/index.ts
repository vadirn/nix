// OpenCode's side of hooky: each shell call goes through hooky's Bash guards
// before it runs.
//
// OpenCode has no command hooks, so this plugin stands in for Claude Code's
// settings entry. On tool.execute.before it sends hooky the PreToolUse JSON
// Claude Code would send for a Bash call, and reads the answer as Claude Code
// would. A deny throws, which stops the call and shows the reason to the
// model as the tool's error. A new command replaces the input; OpenCode's own
// permission rules then check the replacement.
//
// tool.execute.before is the one hook that sees the whole command: the
// permission hook gets it split into subcommands, and hooky's guards parse
// the command themselves. Checked against OpenCode 2.0.21.

import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

const HOOKY = process.env.HOOKY_BIN ?? join(homedir(), ".local/bin/hooky");
// The guards run inside hooky in microseconds, so this only bounds a hooky
// that hangs.
const TIMEOUT_MS = 12_000;

type Ran = { code: number | null; stdout: string; stderr: string };

function runHooky(payload: unknown): Promise<Ran> {
  return new Promise((resolve, reject) => {
    const child = spawn(HOOKY, ["--harness", "opencode", "PreToolUse"], {
      stdio: ["pipe", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    const timer = setTimeout(() => {
      child.kill("SIGTERM");
      reject(new Error(`hooky took longer than ${TIMEOUT_MS / 1000}s`));
    }, TIMEOUT_MS);
    child.stdout.on("data", (d) => (stdout += d));
    child.stderr.on("data", (d) => (stderr += d));
    child.on("error", (e) => {
      clearTimeout(timer);
      reject(e);
    });
    child.on("close", (code) => {
      clearTimeout(timer);
      resolve({ code, stdout, stderr });
    });
    // A hooky that exits before reading stdin (an old binary refusing
    // `--harness opencode`, say) breaks the pipe; its exit code still answers.
    child.stdin.on("error", () => {});
    child.stdin.end(JSON.stringify(payload));
  });
}

export default {
  id: "hooky",
  async setup(ctx: any) {
    await ctx.tool.hook("execute.before", async (event: any) => {
      if (event.tool !== "shell") return;
      // A shell call whose input this plugin does not recognise is one the
      // guards cannot see, so it does not run.
      if (typeof event.input?.command !== "string") {
        throw new Error("hooky blocked this call: the shell input has no command string");
      }

      const payload = {
        session_id: event.sessionID,
        cwd: ctx.location.directory,
        hook_event_name: "PreToolUse",
        tool_name: "Bash",
        tool_use_id: event.id,
        tool_input: { command: event.input.command },
      };

      // A hooky that cannot start or answer blocks the call, as Claude Code's
      // onFailure: "block" does: a broken guard path must not let commands
      // through.
      let ran: Ran;
      try {
        ran = await runHooky(payload);
      } catch (e) {
        throw new Error(`hooky blocked this call: ${(e as Error).message}`);
      }

      // Claude Code's exit codes: 2 blocks with stderr as the reason, any
      // other non-zero is a non-blocking error, and 0 carries the JSON answer.
      // A hooky killed by a signal has no code, and blocks.
      if (ran.code === null) throw new Error("hooky blocked this call: hooky was killed");
      if (ran.code === 2) throw new Error(ran.stderr.trim() || "hooky blocked this call");
      if (ran.code !== 0) return;

      const text = ran.stdout.trim();
      if (!text.startsWith("{")) return;
      const out = JSON.parse(text)?.hookSpecificOutput ?? {};

      const decision = out.permissionDecision;
      const reason = out.permissionDecisionReason ?? "";
      if (decision === "deny") throw new Error(reason || "hooky denied this call");
      // This hook cannot prompt, so a guard that wants the user to decide
      // denies instead of letting the command through.
      if (decision === "ask" || decision === "defer") {
        throw new Error(`hooky wants approval, which OpenCode's plugin cannot ask for: ${reason}`);
      }

      const command = out.updatedInput?.command;
      if (typeof command === "string") event.input.command = command;
    });
  },
};

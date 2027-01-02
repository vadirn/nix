import { afterEach, beforeEach, expect, test } from "bun:test";
import { execFile } from "node:child_process";
import { mkdir, mkdtemp, realpath, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import plugin from "./index";

const execFileAsync = promisify(execFile);
const TRUST_HOOK = resolve(import.meta.dir, "../../../claude/hooks/direnv-trust.sh");

let root: string;
let baseEnv: Record<string, string | undefined>;
let hook: (event: any) => Promise<void>;
let prevTrustHook: string | undefined;

beforeEach(async () => {
  prevTrustHook = process.env.OPENCODE_DIRENV_TRUST_HOOK;
  process.env.OPENCODE_DIRENV_TRUST_HOOK = TRUST_HOOK;

  const temporary = join(tmpdir(), "opencode");
  await mkdir(temporary, { recursive: true });
  root = await realpath(await mkdtemp(join(temporary, "direnv-plugin-")));
  baseEnv = { ...process.env };
  for (const key of Object.keys(baseEnv)) {
    if (key.startsWith("DIRENV_")) baseEnv[key] = undefined;
  }
  baseEnv.XDG_CONFIG_HOME = join(root, "config");
  baseEnv.XDG_DATA_HOME = join(root, "data");
  baseEnv.XDG_CACHE_HOME = join(root, "cache");
  baseEnv.DIRENV_CONFIG = join(root, "config", "direnv");
  await mkdir(baseEnv.DIRENV_CONFIG, { recursive: true });

  await plugin.setup({
    shell: {
      async hook(name: string, callback: (event: any) => Promise<void>) {
        expect(name).toBe("create.before");
        hook = callback;
        return { async dispose() {} };
      },
    },
  });
});

afterEach(async () => {
  if (prevTrustHook === undefined) {
    delete process.env.OPENCODE_DIRENV_TRUST_HOOK;
  } else {
    process.env.OPENCODE_DIRENV_TRUST_HOOK = prevTrustHook;
  }
  await rm(root, { recursive: true, force: true });
});

async function makeProject(name: string, contents: string, approved = true): Promise<string> {
  const dir = join(root, name);
  await mkdir(dir, { recursive: true });
  await writeFile(join(dir, ".envrc"), contents);
  if (approved) {
    await execFileAsync("direnv", ["allow", dir], { env: baseEnv });
  }
  return dir;
}

async function runHook(cwd: string, env: Record<string, string | undefined> = baseEnv) {
  const event = { cwd, env: { ...env }, command: "true", shell: "/bin/sh", timeout: 120_000 };
  await hook(event);
  return event.env as Record<string, string | undefined>;
}

test("loads parent .envrc, PATH_add, empty values and unsets without mutating process.env", async () => {
  const before = { ...process.env };
  const dir = await makeProject(
    "project with spaces",
    'export OPENCODE_DIRENV_TEST="loaded value"\nexport OPENCODE_DIRENV_EMPTY=""\nunset OPENCODE_DIRENV_REMOVE\nPATH_add bin\n',
  );
  const nested = join(dir, "nested");
  await mkdir(nested);

  const env = await runHook(nested, { ...baseEnv, OPENCODE_DIRENV_REMOVE: "inherited" });
  expect(env.OPENCODE_DIRENV_TEST).toBe("loaded value");
  expect(env.OPENCODE_DIRENV_EMPTY).toBe("");
  expect(env.OPENCODE_DIRENV_REMOVE).toBeUndefined();
  expect(env.PATH?.split(":")[0]).toBe(join(dir, "bin"));
  expect(process.env).toEqual(before);
});

test("isolates concurrent projects and unloads inherited project env", async () => {
  const first = await makeProject("first", "export OPENCODE_DIRENV_FIRST=first\nPATH_add bin\n");
  const second = await makeProject("second", "export OPENCODE_DIRENV_SECOND=second\n");

  const [firstEnv, secondEnv] = await Promise.all([runHook(first), runHook(second)]);
  expect(firstEnv.OPENCODE_DIRENV_SECOND).toBeUndefined();
  expect(secondEnv.OPENCODE_DIRENV_FIRST).toBeUndefined();

  const switched = await runHook(second, firstEnv);
  expect(switched.OPENCODE_DIRENV_FIRST).toBeUndefined();
  expect(switched.OPENCODE_DIRENV_SECOND).toBe("second");
  expect(switched.PATH).toBe(baseEnv.PATH);

  const unloaded = await runHook(root, firstEnv);
  expect(unloaded.OPENCODE_DIRENV_FIRST).toBeUndefined();
  expect(unloaded.PATH).toBe(baseEnv.PATH);
});

test("auto-trusts a git worktree whose .envrc matches the main checkout, and rejects a modified one", async () => {
  const mainRepo = join(root, "repo");
  await mkdir(mainRepo, { recursive: true });
  await execFileAsync("git", ["init", "-q"], { cwd: mainRepo, env: baseEnv });
  await execFileAsync("git", ["config", "user.email", "test@example.com"], {
    cwd: mainRepo,
    env: baseEnv,
  });
  await execFileAsync("git", ["config", "user.name", "Test"], { cwd: mainRepo, env: baseEnv });
  await execFileAsync("git", ["config", "commit.gpgsign", "false"], {
    cwd: mainRepo,
    env: baseEnv,
  });
  await writeFile(join(mainRepo, ".envrc"), "export OPENCODE_WT_VAR=from-main\n");
  await execFileAsync("git", ["add", ".envrc"], { cwd: mainRepo, env: baseEnv });
  await execFileAsync("git", ["commit", "-q", "-m", "init"], { cwd: mainRepo, env: baseEnv });
  await execFileAsync("direnv", ["allow", mainRepo], { env: baseEnv });

  const wtSame = join(root, "wt-same");
  await execFileAsync("git", ["worktree", "add", "-q", "-b", "branch-same", wtSame], {
    cwd: mainRepo,
    env: baseEnv,
  });

  // Never explicitly allowed in wtSame — plugin should auto-trust via direnv-trust.sh and load it.
  const wtEnv = await runHook(wtSame);
  expect(wtEnv.OPENCODE_WT_VAR).toBe("from-main");

  // Modified .envrc in another worktree must NOT be auto-trusted.
  const wtModified = join(root, "wt-modified");
  await execFileAsync("git", ["worktree", "add", "-q", "-b", "branch-mod", wtModified], {
    cwd: mainRepo,
    env: baseEnv,
  });
  await writeFile(join(wtModified, ".envrc"), "export OPENCODE_WT_VAR=tampered\n");
  await expect(runHook(wtModified)).rejects.toThrow("Could not load direnv");
});

test("rejects unapproved and failing .envrc without exposing secrets", async () => {
  const blocked = await makeProject("blocked", "export OPENCODE_DIRENV_TEST=blocked\n", false);
  await expect(runHook(blocked)).rejects.toThrow("direnv allow");

  const failing = await makeProject("failing", "echo SECRET_TEST_VALUE >&2\nexit 1\n");
  try {
    await runHook(failing);
    throw new Error("Expected loading to fail");
  } catch (error: any) {
    expect(error.message).toContain("Could not load direnv");
    expect(error.message).not.toContain("SECRET_TEST_VALUE");
  }
});

test("fast-skips directories with no .envrc and no inherited DIRENV_DIR", async () => {
  expect(await runHook(root)).toEqual(baseEnv);
});

test("finds direnv via nix profile fallback even when PATH is bare", async () => {
  const dir = await makeProject("bare-path", "export OPENCODE_BARE_PATH=ok\n");
  const env = await runHook(dir, { ...baseEnv, PATH: "/usr/bin:/bin" });
  expect(env.OPENCODE_BARE_PATH).toBe("ok");
});

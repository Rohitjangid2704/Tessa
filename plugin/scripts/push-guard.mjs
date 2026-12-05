import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { runHook } from "./hook-common.mjs";
import { checkCommand } from "./push-rules.mjs";

const GIT_WAIT_MILLISECONDS = 1500;
const REMOTE_HEAD = "refs/remotes/origin/HEAD";

function git(directory, args) {
  try {
    return execFileSync("git", args, {
      cwd: directory,
      encoding: "utf8",
      timeout: GIT_WAIT_MILLISECONDS,
      stdio: ["ignore", "pipe", "ignore"],
      windowsHide: true,
    }).trim();
  } catch {
    return "";
  }
}

function readFacts(directory) {
  const current = git(directory, ["branch", "--show-current"]);
  const remoteHead = git(directory, ["symbolic-ref", "--short", REMOTE_HEAD]);
  const slash = remoteHead.indexOf("/");
  return {
    currentBranch: current.length > 0 ? current : null,
    defaultBranch: slash >= 0 && slash < remoteHead.length - 1 ? remoteHead.slice(slash + 1) : null,
  };
}

function deny(reason) {
  return {
    hookSpecificOutput: {
      hookEventName: "PreToolUse",
      permissionDecision: "deny",
      permissionDecisionReason: reason,
    },
  };
}

await runHook(async (input) => {
  const command = input.tool_input?.command;
  if (input.tool_name !== "Bash" || typeof command !== "string" || !command.includes("push")) {
    return undefined;
  }
  const base = typeof input.cwd === "string" && input.cwd.length > 0 ? input.cwd : process.cwd();
  const known = new Map();
  const factsFor = (directory) => {
    const where = directory === null ? base : resolve(base, directory);
    if (!known.has(where)) {
      known.set(where, readFacts(where));
    }
    return known.get(where);
  };
  const reason = checkCommand(command, factsFor);
  return reason === null ? undefined : deny(reason);
});

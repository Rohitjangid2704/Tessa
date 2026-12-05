const PROTECTED_BRANCHES = new Set(["main", "master"]);
const SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh"]);
const WRAPPERS = new Set(["env", "command", "sudo", "nohup", "time", "exec"]);
const GIT_OPTIONS_WITH_VALUE = new Set([
  "-C",
  "-c",
  "--git-dir",
  "--work-tree",
  "--namespace",
  "--super-prefix",
  "--config-env",
]);
const PUSH_OPTIONS_WITH_VALUE = new Set(["-o", "--push-option", "--repo", "--receive-pack", "--exec"]);
const ESCAPABLE = /[\s"'\\$`;&|()<>]/;
const ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*=/;
const FORCE_OPTION = /^--force(-with-lease|-if-includes)?(=|$)/;
const SHORT_OPTIONS = /^-[A-Za-z]+$/;
const SHELL_COMMAND_FLAG = /^-[A-Za-z]*c$/;
const MAX_DEPTH = 3;

export const FORCE_REASON =
  "Tessa blocks a forced push. Push the fix branch normally; if the remote rejects it, report that and ask the user.";

export function defaultBranchReason(name) {
  return `Tessa blocks a push to the default branch (${name}). Push the fix branch and open a draft pull request instead.`;
}

export const EVERY_BRANCH_REASON =
  "Tessa blocks a push of every branch, which includes the default branch. Push only the fix branch.";

export function splitCommand(command) {
  const segments = [];
  let tokens = [];
  let word = "";
  let inWord = false;
  let quote = null;
  const endWord = () => {
    if (inWord) {
      tokens.push(word);
      word = "";
      inWord = false;
    }
  };
  const endSegment = () => {
    endWord();
    if (tokens.length > 0) {
      segments.push(tokens);
      tokens = [];
    }
  };
  for (let index = 0; index < command.length; index += 1) {
    const char = command[index];
    const next = command[index + 1];
    if (quote !== null) {
      if (char === quote) {
        quote = null;
      } else if (char === "\\" && quote === '"' && next !== undefined && ESCAPABLE.test(next)) {
        index += 1;
        word += next;
      } else {
        word += char;
      }
      continue;
    }
    if (char === "'" || char === '"') {
      quote = char;
      inWord = true;
    } else if (char === "\\" && next !== undefined && ESCAPABLE.test(next)) {
      index += 1;
      word += next;
      inWord = true;
    } else if (char === "\n") {
      endSegment();
    } else if (/\s/.test(char)) {
      endWord();
    } else if (";&|(){}`".includes(char)) {
      endSegment();
    } else {
      word += char;
      inWord = true;
    }
  }
  endSegment();
  return segments;
}

function programName(token) {
  const name = String(token).split(/[\\/]/).pop() ?? "";
  return name.toLowerCase().replace(/\.exe$/, "");
}

function firstProgram(tokens) {
  let index = 0;
  while (index < tokens.length) {
    const token = tokens[index];
    if (ASSIGNMENT.test(token) || WRAPPERS.has(programName(token)) || token.startsWith("-")) {
      index += 1;
    } else {
      break;
    }
  }
  return index;
}

function gitPush(tokens) {
  let index = firstProgram(tokens);
  if (programName(tokens[index] ?? "") !== "git") {
    return null;
  }
  index += 1;
  let directory = null;
  while (index < tokens.length && tokens[index].startsWith("-")) {
    const option = tokens[index];
    if (GIT_OPTIONS_WITH_VALUE.has(option)) {
      if (option === "-C") {
        directory = tokens[index + 1] ?? directory;
      }
      index += 2;
    } else {
      index += 1;
    }
  }
  return tokens[index] === "push" ? { directory, args: tokens.slice(index + 1) } : null;
}

function isProtected(name, facts) {
  return PROTECTED_BRANCHES.has(name) || (facts.defaultBranch !== null && name === facts.defaultBranch);
}

function destinationOf(refspec, facts) {
  const colon = refspec.lastIndexOf(":");
  const raw = colon >= 0 ? refspec.slice(colon + 1) : refspec;
  const name = raw === "HEAD" ? (facts.currentBranch ?? "HEAD") : raw;
  return name.replace(/^refs\/heads\//, "");
}

export function judgePush(args, facts) {
  const positional = [];
  for (let index = 0; index < args.length; index += 1) {
    const token = args[index];
    if (token === "--") {
      positional.push(...args.slice(index + 1));
      break;
    }
    if (FORCE_OPTION.test(token) || (SHORT_OPTIONS.test(token) && token.includes("f"))) {
      return FORCE_REASON;
    }
    if (token === "--all" || token === "--mirror") {
      return EVERY_BRANCH_REASON;
    }
    if (PUSH_OPTIONS_WITH_VALUE.has(token)) {
      index += 1;
    } else if (!token.startsWith("-")) {
      positional.push(token);
    }
  }
  const refspecs = positional.slice(1);
  if (refspecs.some((refspec) => refspec.startsWith("+"))) {
    return FORCE_REASON;
  }
  if (refspecs.length === 0) {
    return facts.currentBranch !== null && isProtected(facts.currentBranch, facts)
      ? defaultBranchReason(facts.currentBranch)
      : null;
  }
  for (const refspec of refspecs) {
    const destination = destinationOf(refspec, facts);
    if (destination.includes("*")) {
      return EVERY_BRANCH_REASON;
    }
    if (isProtected(destination, facts)) {
      return defaultBranchReason(destination);
    }
  }
  return null;
}

export function checkCommand(command, readFacts, depth = 0) {
  if (depth > MAX_DEPTH) {
    return null;
  }
  for (const tokens of splitCommand(command)) {
    const push = gitPush(tokens);
    if (push !== null) {
      const reason = judgePush(push.args, readFacts(push.directory));
      if (reason !== null) {
        return reason;
      }
      continue;
    }
    const start = firstProgram(tokens);
    const program = programName(tokens[start] ?? "");
    const commandFlag = SHELLS.has(program) ? tokens.findIndex((token) => SHELL_COMMAND_FLAG.test(token)) : -1;
    const script = commandFlag >= 0 ? tokens[commandFlag + 1] : undefined;
    const nested = program === "eval" ? tokens.slice(start + 1).join(" ") : script;
    if (typeof nested === "string" && nested.length > 0) {
      const reason = checkCommand(nested, readFacts, depth + 1);
      if (reason !== null) {
        return reason;
      }
    }
  }
  return null;
}

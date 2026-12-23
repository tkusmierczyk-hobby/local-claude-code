# How Claude Code is set up for a local model

## In short

A local session is plain Claude Code. The launcher changes nothing inside it:
it only starts it with environment variables and a `--settings` document,
and anything you set yourself wins over the launcher's defaults. What those
defaults change:

- **Permissions:** sessions start in manual mode, where Claude Code asks before
  edits and commands. Its auto mode needs a safety check on Anthropic's servers,
  so it cannot work here.
- **Instructions:** the model gets seven operating rules for a smaller model,
  your `~/.local-claude/CLAUDE.md` if you wrote one, and the project's
  `CLAUDE.md`. Your global `~/.claude/CLAUDE.md`, written for the cloud model,
  is left out.
- **Tools:** all of Claude Code's tools except its own web tools, which cannot
  work locally, plus `web_search` and `web_fetch` from the local search server.
  Other MCP servers you set up are left out, to save context.
- **Room:** Claude Code is told the server's real context size, so it
  summarises the conversation before the server runs out, and gets room for
  long replies.
- **Version:** local sessions run the Claude Code you pinned with
  `local-claude pin`, if you did, so that an update cannot break them.
- **Checks on the model's work**, in projects set up with `local-claude init`:
  syntax errors are fed back after every edit, and a test of yours must pass
  before the model may finish.

| Option | Default | Other choices | When |
|---|---|---|---|
| Permission mode | manual: Claude Code asks before edits and commands | Shift+Tab during a session; `--permission-mode acceptEdits` or `plan` | each session |
| `LOCAL_RULES` | seven built-in operating rules | `""`: none; any other text replaces them | each session |
| `LOCAL_CLAUDE_MD` | `~/.local-claude/CLAUDE.md`, if it exists | another file of instructions for every local session | each session |
| `LOCAL_GLOBAL_CLAUDE_MD` | `0`: `~/.claude/CLAUDE.md` skipped | `1`: loaded too | each session |
| `LOCAL_MCP` | `0`: only the search server | `1`: your other MCP servers too | each session |
| `local-claude pin` | not pinned: sessions run whatever `claude` runs | `pin` keeps the installed version, `pin off` follows updates again | until changed |

The rest of this page explains how your settings combine with the launcher's,
each of the points above, and every option.

## How your settings combine with the launcher's

The launcher sets Claude Code's variables and settings only as defaults:
- a Claude Code variable you set yourself, even to an empty value, is left
  alone. For example, `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0 LOCAL_STORAGE=none local-claude`
  keeps auto-memory on in a session that otherwise keeps nothing;
- a key you set in a `settings.json` the session reads is left to that file;
- a `--settings` you pass is merged with the launcher's, key by key, yours
  winning.

The safeguards (`permissions`, `hooks`, `sandbox`) are merged a level deeper. A
value you set wins over theirs, and lists are joined, so a `settings.json` with
hooks or permissions of its own does not drop the egress guard or the deny
rules. Only your user settings file and `--settings` can loosen them, not a
project's `.claude/settings.json`, which may arrive with a cloned repository.

Local sessions read these settings files:

| File | Read |
|---|---|
| `~/.local-claude/claude/settings.json` | as user settings, under `LOCAL_STORAGE=separate` or `none` |
| `~/.claude/settings.json` | only under `LOCAL_STORAGE=shared` |
| `<project>/.claude/settings.json`, `settings.local.json` | always, as in any Claude Code session |

## Permission mode

Claude Code (2.1.337 and later) starts interactive sessions in auto mode, where
a safety check on Anthropic's server decides which actions may run. In a local
session that check reaches llama-server instead and fails, so every action
stops at "Auto mode can't check actions in this session". The launcher
therefore sets `permissions.defaultMode` to `default`, "manual mode": Claude
Code asks you before anything it is not allowed to do on its own.

Shift+Tab switches the mode during a session, and `--permission-mode acceptEdits`
(or `plan`, …) picks one for a session. `defaultMode` in your user settings or a
`--settings` replaces the default; a project's own settings file cannot.

## What the model is told

The model's instructions are Claude Code's own, plus what the launcher appends.
First come seven operating rules that make up for a smaller model's weak spots:
restate the task as a plan, make the smallest change, verify every change
before claiming it works, ask when the task is unclear, read only what is
needed, stop after the same error twice, and write long files in pieces. When
search is on, an eighth rule tells the model it has `web_search` and `web_fetch`
and should use them rather than say it cannot reach the internet.
`LOCAL_RULES=""` drops the rules; any other text replaces them.

After the rules comes your `~/.local-claude/CLAUDE.md`, your standing
instructions for local sessions in every project: the local counterpart of
`~/.claude/CLAUDE.md`. It is sent with every request, so keep it short. The
project's own `CLAUDE.md` loads as in any Claude Code session. Your global
`~/.claude/CLAUDE.md` is excluded, because it is written for the cloud model and
can run to thousands of tokens (about 8k on the reference machine);
`LOCAL_GLOBAL_CLAUDE_MD=1` loads it.

## Tools and room

Claude Code's own WebSearch and WebFetch are switched off: the first runs on
Anthropic's servers, the second asks Anthropic about every domain
([WEB-SEARCH.md](WEB-SEARCH.md) has the local replacements). Only the search
server is offered as an MCP server (`--strict-mcp-config`), since every tool
description takes up context; `LOCAL_MCP=1` adds the servers you set up. Claude
Code's tool search is turned off as well (`ENABLE_TOOL_SEARCH=false`). It hides
rarely used tools behind a lookup tool whose answer only Anthropic's API
understands, so with it on, a session failed with error 500 ("Unexpected
content part type tool_reference") as soon as the model looked a tool up.
Describing every tool in full costs about 7k prompt tokens, read once per
session.

Claude Code does not know local models, and for an unknown model it assumes a
far larger window than the server holds (1M tokens in 2.1.346). So the launcher
asks the running server for its real context size and tells Claude Code that
minus 8,192 tokens (`CLAUDE_CODE_MAX_CONTEXT_TOKENS`). With the default
131,072-token server, Claude Code plans with 122,880 tokens, keeps 20,000 of
them for its reply, and summarises the conversation when it reaches about
100,000 tokens (measured with Claude Code 2.1.346).

A reply may be up to 32,768 tokens long (`CLAUDE_CODE_MAX_OUTPUT_TOKENS`;
Claude Code's own default is far lower). The model's reasoning comes out of the
same budget, and a file the model writes is one reply, so a lower limit cuts a
long file write into invalid JSON
([TROUBLESHOOTING.md](TROUBLESHOOTING.md#error-writing-file--inputvalidationerror-could-not-be-parsed-as-json)).
Each request may take 30 minutes (`API_TIMEOUT_MS`), since 32k tokens at about
30 tokens per second take about 18.

## Claude Code versions

Claude Code updates itself every few days, and local sessions run whatever
version your other Claude Code sessions installed last. A new version can break
what local sessions rely on: 2.1.337 started them in auto mode, whose safety
check cannot work against a local model, and the tool search of recent versions
sends a message part the model's chat template rejects. To keep a version you
have checked:

```bash
local-claude pin                      # local sessions keep the installed version
LOCAL_CLAUDE_BIN=claude local-claude  # later: try the newest one in a session
local-claude pin                      # and move to it once it works
local-claude pin off                  # follow updates again
```

The kept copy is in `~/.local/share/local-claude/claude-code`. It is a hard
link, which takes no space while Claude Code's own copy exists, and ~300 MB once
its updater has deleted that. Only one version is kept: pinning another removes
the previous copy. If the copy is gone anyway, sessions refuse to start and say
how to fix it, rather than quietly running another version. `local-claude status`
shows the pinned version and any newer one installed. Without `pin`, local
sessions follow updates.

`local-claude pin <binary>` pins a particular Claude Code instead of the one
`claude` runs. To go back to an older version, pin it from the folder where
Claude Code's native installer keeps recent versions, while it is still there:

```bash
ls ~/.local/share/claude/versions/
local-claude pin ~/.local/share/claude/versions/2.1.346
```

What to check on a new version before pinning it is in
[CONTRIBUTING.md](../CONTRIBUTING.md#after-a-claude-code-update).

## Checks on the model's work

A local model claims success more readily than a frontier model, so projects
can make it prove its work. Run `local-claude init` in a project to set this up.
It writes two hooks into `.claude/settings.json`, together with a starter
`CLAUDE.md` and an example `.claude/verify.sh`, and leaves alone any of these
files that already exists:

- `hooks/syntax_check.sh` checks every Python, shell or JSON file the model
  writes or edits, and feeds a syntax error straight back, so the model fixes
  it before going on.
- `hooks/verify_on_stop.sh` runs `.claude/verify.sh`, an acceptance test you
  write (for example `python3 -m pytest -q`), whenever the model wants to stop.
  While it fails, the model is sent back to work with its output, up to twice.
  Rename the example to `verify.sh` and make it executable to turn this on.

Both hooks act only in local sessions, so a cloud session in the same project is
unaffected.

`local-claude attempts N "task"` builds on the same `verify.sh`. It runs the task
up to N times without asking you anything, and keeps the first attempt whose
`verify.sh` passes; after a failed attempt it resets the project to the last
commit and removes new files. It needs a git repository with a clean working
tree and at least one commit. Because nobody approves its commands, it runs them
only inside the sandbox, which then reaches only the hosts in
`LOCAL_ATTEMPTS_DOMAINS` ([SECURITY.md](SECURITY.md)).

## Options

Every option here applies to each session.

| Option | Default | Other values |
|---|---|---|
| `LOCAL_RULES` | seven operating rules, plus an eighth about the web tools when search is on | `""`: no rules. Any other text replaces them |
| `LOCAL_CLAUDE_MD` | `~/.local-claude/CLAUDE.md`, if it exists | another file |
| `LOCAL_GLOBAL_CLAUDE_MD` | `0`: your global `~/.claude/CLAUDE.md` is skipped | `1`: loaded as well |
| `LOCAL_MCP` | `0`: the search server is the only MCP server | `1`: the MCP servers you set up for Claude Code load too; their tool descriptions take up context |
| `ENABLE_TOOL_SEARCH` | `false`: every tool is described to the model in full | `true`: Claude Code's tool lookup, which fails here with error 500 when the model looks a tool up |
| `CLAUDE_CODE_MAX_OUTPUT_TOKENS` | `32768` | room for one reply, reasoning included |
| `CLAUDE_CODE_MAX_CONTEXT_TOKENS` | the running server's context minus 8,192 | the window Claude Code plans with |
| `API_TIMEOUT_MS` | `1800000` (30 minutes) | must exceed the longest reply |
| `LOCAL_CLAUDE_BIN` | the pinned copy, else `claude` | a path or command for this session, e.g. `claude` to try the newest version before pinning it |
| `ATTEMPT_TIMEOUT` | `900` | seconds each attempt of `local-claude attempts` may run |

The permission mode is set with Shift+Tab, `--permission-mode`, or
`permissions.defaultMode` in your user settings or a `--settings`.
`local-claude pin`, `pin <binary>` and `pin off` choose the version until you
change it again.

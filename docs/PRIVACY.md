# Privacy: what is kept, and what leaves your machine

## In short

The model runs on your machine, so the conversation is not sent anywhere, and
nothing goes to Anthropic while a session runs: the launcher switches off all
of Claude Code's own traffic. Local sessions keep their history (transcripts,
the prompts you typed, the model's memory notes, copies of files it changed) in
a folder of their own, `~/.local-claude/claude`. Your cloud Claude Code sessions
never read that folder, and the launcher's own logs never hold your prompts.

What does leave the machine is the web search you allow: queries go to search
engines and page requests to the sites themselves. Downloads you start leave
too, as do the network requests of commands you approve.

| Option | Default | Other choices | When |
|---|---|---|---|
| `LOCAL_STORAGE` | `separate`: history in `~/.local-claude/claude` | `none`: nothing of the conversation is kept. `shared`: history in `~/.claude`, where cloud sessions read it | each session |
| `LOCAL_SEARCH` | on: queries go to search engines, page requests to sites | `0`: no web tools, so neither leaves | each session |
| `LOCAL_SERVER_LOG` | `1`: the server logs timings and token counts, never prompts; `0` under `LOCAL_STORAGE=none` | `0`: no server log | server start |
| `LOCAL_BACKGROUND_TRAFFIC`, `LOCAL_FEEDBACK`, `LOCAL_REMOTE` | off: nothing goes to Anthropic | `1` turns one part of Claude Code's traffic back on ([below](#options)) | each session |

The README has commands to try each choice
([Try the main options](../README.md#try-the-main-options)) and the strictest
combination, which keeps nothing and sends nothing
([Privacy](../README.md#privacy)). The rest of this page gives the details: what plain Claude Code keeps, every file a
local session writes, every connection it makes, and what keeping nothing
costs.

## What plain Claude Code keeps, for comparison

This is plain Claude Code, the `claude` command working with Anthropic's
models; local sessions do not write here. It stores its sessions in plain text
under `~/.claude`
([Anthropic's description](https://code.claude.com/docs/en/claude-directory#application-data)):

- **Transcripts** of every session, in `~/.claude/projects/<project>/`: your
  messages and the model's, every tool call and its result (the contents of
  files the model read, command output, pasted text), and the instructions
  sent with them. A secret the model happens to read, a `.env` file say, ends
  up there too. Kept 30 days by default (`cleanupPeriodDays`), for `/resume`
  and `--continue`.
- **Prompt history**, `~/.claude/history.jsonl`: everything you typed, with the
  project folder, for the up arrow. Kept until you delete it.
- **File snapshots**, `~/.claude/file-history/`: files as they were before the
  model changed them, for `/rewind`. Kept 30 days.
- **Auto-memory**, `~/.claude/projects/<project>/memory/`: notes the model
  writes to itself for later sessions. Kept until you delete them.
- Smaller things: plans, large pastes, task lists, usage totals, and
  `~/.claude.json`, with your account details and, per project, whether you
  trusted it and which MCP servers it uses.

None of it is encrypted; file permissions are the only protection. And the
conversation itself, everything in those transcripts, is sent to Anthropic (or
your cloud provider), because that is where the model runs
([how Anthropic handles it](https://code.claude.com/docs/en/data-usage)).

## What a local session keeps on your machine

Local sessions write the same kinds of files to their own folder,
`~/.local-claude/claude`, where Claude Code's 30-day cleanup applies too. Only
`LOCAL_STORAGE=shared` puts them in `~/.claude`.

| What | Where | What it holds | To keep none |
|---|---|---|---|
| Session history: transcripts (`/resume`), prompt history (up arrow), auto-memory, file snapshots (`/rewind`) | `~/.local-claude/claude` | your conversations, in full, images the model saw included | `LOCAL_STORAGE=none` |
| Claude Code's housekeeping | the same folder: `.claude.json` and its backups | install IDs, start times, plugin counters and, from interactive sessions, which project folders you trusted | Can't be turned off: Claude Code writes it whenever it starts. Nothing of the conversation is in it |
| Claude Code's log of its connection to the search server | `~/.cache/claude-cli-nodejs/<project>/mcp-logs-search/` (Linux path) | connection events, the search server's start-up and error lines; never queries | `LOCAL_SEARCH=0`: Claude Code has no switch for this log |
| Server log | `~/.local-claude/llama-server.log` | timings and token counts of each request; no prompts | `LOCAL_SERVER_LOG=0`, when the server starts; the default under `LOCAL_STORAGE=none` |
| Search log | `~/.local-claude/search-mcp.log` | the time and tool of each call; queries and URLs too with `LOCAL_SEARCH_LOG_QUERIES=1` | `LOCAL_STORAGE=none` |
| The egress guard's log and approvals | `~/.local-claude/guard.log`, `~/.local-claude/guard-approved/` | per refused or questioned call: time, decision, tool, host, reason, never the command; the hosts you approved, per session | `LOCAL_STORAGE=none`: no log, and approvals in memory until logout ([SECURITY.md](SECURITY.md#options)) |
| DuckDuckGo pacing | `~/.local-claude/ddg-pacing.json` | times of the last search and of any pause | Not written with `LOCAL_SEARCH=0`, or when `SEARCH_BACKENDS` leaves DuckDuckGo out. Otherwise kept: every session reads it to space out its searches |
| The search browser's profile, used only when `SEARCH_BACKENDS` names `google` or `bing` | `~/snap/chromium/common/local-claude-search` for the snap Chromium, else `~/.local-claude/chromium-search` | its cookies: Google's consent, a solved CAPTCHA. Everything else, history and cache included, is deleted after each search | Leave `google` and `bing` out |
| Last server crash | `~/.local-claude/llama.crash` | one line: when the server crashed, and why | Kept, for the status line and `local-claude status` |
| Prompt cache | the server's memory | recent conversations, so the next turn starts faster | gone when the server stops |
| Settings, tuning and downloads | `~/.local-claude/`, `~/models/*.log` | configuration, measurements, download progress | Kept: the launcher needs them to run. Download logs can be deleted once a download has finished |

Two cautions. `LOCAL_LLAMA_ARGS=--verbose` makes the server write every prompt
and reply to its log in full; it is for debugging, on a test port
([TROUBLESHOOTING.md](TROUBLESHOOTING.md#seeing-what-the-model-reads-and-writes)).
And `LOCAL_STORAGE=shared` puts session history in `~/.claude`, where your cloud
sessions read it. By default it stays apart, and local sessions also skip your
global `~/.claude/CLAUDE.md` (`LOCAL_GLOBAL_CLAUDE_MD=1` loads it).

## What leaves your machine

| To | When | What | To turn off |
|---|---|---|---|
| Anthropic | never, at runtime | nothing. Switched off: telemetry, error reports, update and installation checks, the plugin marketplace Claude Code fetches on a first run, feedback reports (they would send the transcript), session mirroring to claude.ai, remote control, messages from other sessions, and Claude Code's own web tools (its WebFetch asks Anthropic about every domain; its WebSearch runs on Anthropic's servers) | already off. To allow them again: `LOCAL_BACKGROUND_TRAFFIC=1`, `LOCAL_FEEDBACK=1`, `LOCAL_REMOTE=1`, `LOCAL_BUILTIN_WEBFETCH=1` (its domain check stays skipped), `LOCAL_BUILTIN_WEBSEARCH=1` |
| A search engine: DuckDuckGo, your SearXNG (which passes it on to its engines), Brave, or Google and Bing if you named them | when the model searches | the query, from your IP address; Brave also gets your API key, so it knows the account | `LOCAL_SEARCH=0`; `SEARCH_BACKENDS` chooses engines ([WEB-SEARCH.md](WEB-SEARCH.md)) |
| Websites | when the model uses `web_fetch` | a request for the page, from your IP address | `LOCAL_SEARCH=0`. Local and private addresses are refused unless `WEB_FETCH_ALLOW_PRIVATE=1` |
| Whatever host a command reaches | when you approve the command | what the command sends | The egress guard asks before hosts outside a short list, and before uploads ([SECURITY.md](SECURITY.md)) |
| Hugging Face | `local-claude pull` | which file you download | Only when you run it |
| GitHub | `./install.sh`, `./bin/build-cuda.sh` | requests for llama.cpp's releases (and conda-forge with `--install-nvcc`) | Only when you run them; re-running `./install.sh` reuses the installed build without contacting GitHub |

The model server itself listens on this machine only (`127.0.0.1`).
`LOCAL_HOST` opens it to the network; set `LOCAL_API_KEY` then
([TUNING.md](TUNING.md#from-another-computer)).

## Keeping nothing

```bash
local-claude stop        # a running server keeps the log setting it started with
LOCAL_STORAGE=none LOCAL_SEARCH=0 local-claude
```

No transcript, history, memory or log is kept, and the model has no web tools;
the only file of the session is Claude Code's housekeeping. Stop the server
first only if no other session is using it. The README's
[Privacy](../README.md#privacy) section has a stricter version, which also
has the guard ask before every host.

### What keeping nothing costs

The session itself works as usual: the model reads and writes files and runs
commands (`test/storage_test.sh` runs real sessions this way). What goes is
everything that relies on something being kept:

- `/resume` and `local-claude --continue` find nothing to resume;
- the up arrow does not bring back prompts from earlier sessions;
- `/rewind` cannot put back files the model changed, so keep your work in git;
- auto-memory is off, so nothing the model learned carries over to the next
  session (your `CLAUDE.md` files still load);
- a server that dies mid-session leaves no log to tell why; start it with
  `LOCAL_SERVER_LOG=1` to investigate (a failed start still shows its reason).

`LOCAL_SEARCH=0` also takes away web access: the model answers from what it
knows and from your files.

To delete what earlier sessions kept: `rm -rf ~/.local-claude/claude` (all local
session history), `rm -f ~/.local-claude/*.log`, and the local projects' folders
in `~/.cache/claude-cli-nodejs/`, which also holds those of cloud sessions.

## How this is checked

- **Your own settings win.** A Claude Code variable or settings key you set
  yourself overrides these defaults ([CLAUDE-CODE.md](CLAUDE-CODE.md#how-your-settings-combine-with-the-launchers)).
- **What a session leaves on disk:** `test/storage_test.sh` runs real sessions
  and checks that under `LOCAL_STORAGE=none` nothing from the conversation is left
  anywhere. Last run with Claude Code 2.1.311; it does not cover the up-arrow
  history of interactive sessions.
- **What a session connects to:** a network trace, described in
  [CONTRIBUTING.md](../CONTRIBUTING.md#after-a-claude-code-update).
- Claude Code is updated separately and can change either, so re-run both after
  an update. Only Linux is tested.

## Options

| Option | Default | Other values | When |
|---|---|---|---|
| `LOCAL_STORAGE` | `separate`: transcripts, prompt history, auto-memory and file snapshots in `~/.local-claude/claude`, where cloud sessions never look | `none`: none of these are kept, and neither are the search log, the guard's log and the log of a server the session starts. `shared`: `~/.claude`, like a cloud session, so cloud sessions can read them | each session |
| `LOCAL_CLAUDE_CONFIG_DIR` | `~/.local-claude/claude` | another folder for `separate` and `none` | each session |
| `LOCAL_SERVER_LOG` | `1`, but `0` under `LOCAL_STORAGE=none` | `0`: the server writes to a temporary file, which the launcher reads while the server starts (to report why a start failed) and then deletes | server start |
| `LOCAL_SEARCH_LOG_QUERIES` | `0`: the search log records only which tool ran, and there is none under `LOCAL_STORAGE=none` | `1`: queries and URLs too, also under `none` | each session |
| `LOCAL_BACKGROUND_TRAFFIC` | `0` | `1`: usage statistics, error reports, update and installation checks, and the plugin marketplace Claude Code installs on its first run in a new folder | each session |
| `LOCAL_FEEDBACK` | `0` | `1`: `/bug`, `/feedback` and feedback surveys, which send the session's transcript to Anthropic | each session |
| `LOCAL_REMOTE` | `0` | `1`: mirroring sessions to claude.ai, Remote Control, and messages from your other Claude sessions | each session |
| `LOCAL_BUILTIN_WEBFETCH` | `0` | `1`: Claude Code's own WebFetch. It fetches on this machine and summarises with the local model; the launcher still skips its check, which would ask Anthropic about every domain | each session |
| `LOCAL_BUILTIN_WEBSEARCH` | `0` | `1`: Claude Code's own WebSearch. It cannot work here: Anthropic's servers run its searches, so it returns nothing and the model answers from memory | each session |

The web search options, which decide what queries go where, are in
[WEB-SEARCH.md](WEB-SEARCH.md#options); the guard's log and approvals in
[SECURITY.md](SECURITY.md#options).

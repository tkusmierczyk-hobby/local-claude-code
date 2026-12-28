# How local-claude is put together

## In short

local-claude is a launcher, not a modified Claude Code. It starts llama.cpp's
server with the model split between the graphics card and RAM, then starts
Claude Code pointed at that server, with privacy defaults, safeguards, and
instructions suited to a smaller model. Inside the session, two helpers of
local-claude's own are at work: a search server that gives the model web access,
and an egress guard that checks the model's commands. Everything else
(installing, downloading models, tuning) is done by scripts in `bin/`.

```
you
 │  local-claude [args]
 ▼
local-claude  (the launcher) ──── starts or reuses ────▶ llama-server  (llama.cpp)
 │  sets the environment and settings,                     GPU: attention, KV cache, shared experts
 │  then replaces itself with Claude Code                  RAM: the routed experts (--n-cpu-moe)
 ▼                                                              ▲
claude  (Claude Code) ── Anthropic's API, on 127.0.0.1:8080 ────┘
 ├─ search server   (MCP, Python)        web_search and web_fetch ──▶ search engines, web pages
 ├─ egress guard    (hook)               checks every command and web fetch before it runs
 ├─ sandbox         (bubblewrap)         walls in shell commands, if it can run here
 └─ project hooks   (local-claude init)  syntax check after edits, verify before "done"
```

| Part | File | What it does | Details and options |
|---|---|---|---|
| Launcher | `local-claude` | Starts the server if needed, then starts Claude Code with the environment and settings described below. Also the commands `status`, `stop`, `start`, `bench`, `pull`, `models`, `init`, `attempts` and `pin` | this page |
| Inference server | llama.cpp's `llama-server`, installed by `install.sh` | Runs the model and answers Claude Code's requests in Anthropic's API format | [MODELS.md](MODELS.md), [TUNING.md](TUNING.md) |
| Claude Code | `claude`, installed separately; the pinned copy if you ran `local-claude pin` | The agent itself: tools, permissions, hooks, subagents, transcripts | [CLAUDE-CODE.md](CLAUDE-CODE.md), [PRIVACY.md](PRIVACY.md) |
| Search server | `mcp/search_server.py` or `mcp/search_server_lynx.py`, sharing `mcp/search_common.py`; `mcp/search_chromium.py` for Google and Bing | Gives the model `web_search` and `web_fetch` | [WEB-SEARCH.md](WEB-SEARCH.md) |
| Egress guard | `hooks/egress_guard.py`, its rules about domains in `~/.local-claude/guard-domains.conf` | Refuses or asks about network access in commands and web fetches | [SECURITY.md](SECURITY.md) |
| Safeguard settings | `bin/security-settings.py` | Writes the deny rules, the guard and the sandbox into a session's settings, and the PDF check | [SECURITY.md](SECURITY.md) |
| PDF check | `hooks/pdf_pages.py` | Refuses a whole-PDF read, which the server would drop, with a hint to read pages or use `pdftotext` | [IMAGES.md](IMAGES.md#pdfs) |
| Project hooks | `hooks/syntax_check.sh`, `hooks/verify_on_stop.sh` | Feed syntax errors and failing checks back to the model, in projects set up with `local-claude init` | [CLAUDE-CODE.md](CLAUDE-CODE.md#checks-on-the-models-work) |
| Installer and helpers | `install.sh`, `bin/` | Install llama.cpp, download and tune models, patch chat templates | [below](#the-installer-and-the-helper-scripts), [INSTALL.md](INSTALL.md) |

The rest of this page follows the launcher through a session start, then
describes each part briefly; the linked pages have the details.

## What happens when you run `local-claude`

The launcher does all its work before the session starts and then replaces
itself with Claude Code. So a local session is plain Claude Code, started with a
particular environment and settings. Here is the order in which the launcher
prepares them.

**First it checks what you asked for.** A command such as `status` or `stop`
runs and exits. For a session, the launcher checks that every search engine you
named is set up, and finds which Claude Code to run: `LOCAL_CLAUDE_BIN` if you
set it, else the pinned copy, else `claude` on your `PATH`. A mistake therefore
fails at once, not after a minute of loading the model.

**Then it makes sure a server is running.** It picks the model
(`LOCAL_MODEL_FILE`, or the best one in `~/models`). If a server already answers
on the port with that model, it is reused as it is. This is why server settings
take effect only when a server starts: to change one, close the sessions that
use the server and run `local-claude stop` first. Asking for a different model
is the exception: the launcher stops the running server and starts one with the
new model. A new server gets the expert split that `bench --tune` measured, the
context size, two slots, a chat template patched for Claude Code, and a watcher.
The watcher restarts the server after a crash (`LOCAL_RESTART`) and leaves a
note that the sessions show on their status line (`LOCAL_NOTIFY`).

**Next it points Claude Code at the server.** It asks the server how much
context it really allocated and tells Claude Code that amount minus 8,192 tokens
(`CLAUDE_CODE_MAX_CONTEXT_TOKENS`). Claude Code does not know local models, and
without this it would assume a far larger window and send more than the server
can hold before it summarises the conversation. The launcher also sets the
model's name, room for long replies and a 30-minute timeout per request.

**After that come the privacy defaults.** Claude Code's own traffic to
Anthropic is switched off: usage statistics, error and feedback reports, update
checks, and mirroring to claude.ai. Its storage folder is chosen by
`LOCAL_STORAGE`: a folder apart from your cloud sessions, nothing at all, or
`~/.claude`.

**Then the safeguards.** Deny rules keep credential files out of reach, the
egress guard is added as a hook, the sandbox is turned on if it can run on this
system, and variables that hold keys or lead to your SSH agent are removed from
the environment.

**Finally it decides what the model is told, and starts Claude Code.** The
model's instructions get the operating rules for a smaller model and your
`~/.local-claude/CLAUDE.md`, if you wrote one. Your global `~/.claude/CLAUDE.md`,
written for the cloud model, is left out. The search server is the only MCP
server offered. The launcher's settings are merged with any of your own, yours
winning, and Claude Code starts with them. From then on Claude Code talks to the
server directly; the launcher is no longer running.

## The parts one by one

### The inference server

llama.cpp's `llama-server` loads the model file and answers on
`127.0.0.1:8080` in the format of Anthropic's Messages API, which is what Claude
Code speaks. What makes it fast enough is how the model is split. The
recommended models are Mixture-of-Experts models: each token passes through
only a few of the many expert networks in each layer. So the launcher keeps on
the graphics card what every token reads (attention, the KV cache, the router,
the shared experts) and leaves the routed experts in RAM, where the CPU computes
them during generation (`--n-cpu-moe`). [MOE-OFFLOAD.md](MOE-OFFLOAD.md) explains
why this is the right split; [TUNING.md](TUNING.md) how to tune it.

Around that core, the server is started with what Claude Code needs. It has
**two slots sharing one memory pool** for the conversation context: Claude
Code's small background requests, such as session titles, get a slot of their
own, so they do not push the conversation's cached prompt out, while one
conversation can still use the whole pool. Subagents that run next to the
conversation use the same pool, though, and can run it out
([TROUBLESHOOTING.md](TROUBLESHOOTING.md#context-size-has-been-exceeded)). It
keeps **a prompt cache in RAM**, so the next turn does not read the whole
conversation again. It uses **a patched chat template**: Claude Code sends a
second system message after the first user message, which Qwen's own template
rejects, so `bin/make-template.sh` writes a copy of the model's template that
merges the system messages, once per model. And it loads **a vision projector**
if one is in `~/models`, so images work ([IMAGES.md](IMAGES.md)).

### Claude Code

Claude Code is not part of this repository. You install it, and its updater
replaces it every few days; local sessions run the version you pinned with
`local-claude pin`, if you did. The launcher changes nothing inside Claude Code:
it only passes environment variables and a `--settings` document, and anything
you set yourself wins over its defaults. What those defaults are, and why, is in
[CLAUDE-CODE.md](CLAUDE-CODE.md).

### The search server

Claude Code's own web tools cannot work locally, so the model gets `web_search`
and `web_fetch` from a small MCP server that Claude Code starts on your machine.
It comes in two versions with the same tools and messages, one reaching sites
through Python's `requests`, the other through the lynx text browser. Both try
search engines in a configurable order, space out searches so as not to be
blocked, and refuse to fetch local and private network addresses. The lynx
version can also read Google's and Bing's result pages through a headless
Chromium (`mcp/search_chromium.py`), only when you name them.
[WEB-SEARCH.md](WEB-SEARCH.md) has the engines and options.

### The safeguards

The model's shell commands run with your rights, so each session gets deny
rules on credential files, the egress guard (a hook that reads every command and
web fetch before it runs), Claude Code's sandbox when it can run here, and an
environment without keys. `bin/security-settings.py` writes the first three
into the session's settings. [SECURITY.md](SECURITY.md) explains each, and what
they miss.

### Project hooks and `attempts`

`local-claude init` adds two hooks to a project: one feeds syntax errors in the
files the model writes straight back to it, the other runs your
`.claude/verify.sh` when the model wants to stop and sends it back to work while
that fails. `local-claude attempts N "task"` runs a task up to N times, without
asking you, until `verify.sh` passes, resetting the project after each failed
attempt. Both are described in
[CLAUDE-CODE.md](CLAUDE-CODE.md#checks-on-the-models-work).

### The installer and the helper scripts

`install.sh` detects the hardware and installs a prebuilt llama.cpp in your home
folder. It records this machine's defaults (context size, micro-batch, threads)
in `~/.local-claude/hardware.env`, writes the search server's MCP configuration,
links the launcher onto your `PATH`, and runs `test/preflight.sh`. The values in
`hardware.env` are defaults only: a variable you set, or a value `bench --tune`
measured, wins over them.

The scripts in `bin/` each do one job:

| Script | Job |
|---|---|
| `detect-hardware.sh` | One view of the machine (GPU, VRAM, RAM, CPU), for the installer and the launcher |
| `pick-cpus.sh` | Which CPUs llama.cpp's threads are pinned to: one per performance core |
| `fetch-model.sh` | Resumable, checksum-verified downloads from Hugging Face, behind `local-claude pull` |
| `pull-after.sh` | Queues a download behind another, since a slow link fits one at a time |
| `auto-tune.sh` | Waits for a download to finish, then runs `bench --tune` and the API tests |
| `make-template.sh` | Writes the patched chat template described above |
| `patch-gguf.py` | Reads and rewrites a model file's metadata |
| `build-cuda.sh` | Builds llama.cpp with CUDA from source, next to the installed build |
| `security-settings.py` | Writes the safeguards part of a session's settings, and the PDF check |
| `probe-endpoint.sh` | Finds which API a remote model endpoint speaks; prints no token or host |

### Where things are kept

Programs live in `~/.local/share/local-claude`, models in `~/models`, and the
launcher's state in `~/.local-claude`: tuned values, the detected graphics card,
chat templates, logs, and `claude/`, the folder where local sessions keep their
history. The full list is in [INSTALL.md](INSTALL.md#what-goes-where); what each
file holds, and how to keep none of it, is in [PRIVACY.md](PRIVACY.md).

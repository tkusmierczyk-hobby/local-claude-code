# local-claude

Run Claude Code against a model on your own machine. Same CLI, same tools,
permissions, hooks and subagents — but inference happens locally, and nothing
contacts Anthropic at runtime. The only outside traffic is web search when the
model uses it, and you can turn that off.

The interesting part is what makes it usable: a 35-billion-parameter model on an
8 GB graphics card, at a speed you can actually work with. That is not
compression, it is placement — see [Model and speed](#model-and-speed).

```
claude  (Claude Code CLI)
  │  ANTHROPIC_BASE_URL=http://127.0.0.1:8080
  ▼
llama-server  (llama.cpp — user-space, no root)
  ├─ GPU   attention · KV cache · router · shared experts
  └─ RAM   routed expert weights            --n-cpu-moe N
```

This page gives the overview: how to start, the working modes, and what
local-claude does in each area, with the settings you are most likely to change.
Each area links to its own page with the details and every option.

## Try the main options

Once it is installed ([Quickstart](#quickstart)), each line below starts a
session with one thing changed. A setting in front of the command lasts for that
session; `export` it to make it your default.

```bash
# Privacy: what a session keeps on disk
local-claude                                # history kept apart from your cloud sessions
LOCAL_STORAGE=none local-claude             # keep nothing of the conversation
LOCAL_STORAGE=shared local-claude           # history in ~/.claude, shared with your cloud sessions

# Web search
LOCAL_SEARCH=0 local-claude                 # no web access at all
SEARCH_BACKENDS=ddg local-claude            # DuckDuckGo only, no other engine
LOCAL_SEARCH_BACKEND=lynx local-claude      # search through the lynx text browser (needs lynx)
LOCAL_SEARCH_BACKEND=lynx SEARCH_BACKENDS=bing,ddg local-claude    # Bing first (lynx + Chromium)
LOCAL_SEARCH_BACKEND=lynx SEARCH_BACKENDS=google,ddg local-claude  # Google first (lynx + Chromium)

# Safety of the model's commands
local-claude status                         # which safeguards are on, and why the sandbox is not
LOCAL_GUARD_ALLOW=none local-claude         # ask before a command reaches any host at all
local-claude --permission-mode acceptEdits  # edit files without asking; commands still ask

# All of it: nothing kept, no web, ask before any host ("stealth", see Working modes)
LOCAL_STORAGE=none LOCAL_SEARCH=0 LOCAL_GUARD_ALLOW=none local-claude

# Never ask: everything runs, but suspicious hosts, uploads and credential files are refused
LOCAL_GUARD_ALLOW='*' local-claude --dangerously-skip-permissions

# Model and speed: these apply when the server starts, so run `local-claude stop` first
LOCAL_THINKING=0 local-claude               # no reasoning step: much faster turns, weaker answers
local-claude bench --tune                   # measure the fastest split for your machine

# Working in a project
local-claude -p "summarise this repository" </dev/null   # one answer, then exit
local-claude init                           # syntax check after edits, your test before "done"
```

Google and Bing are read through a headless Chromium, against their terms.
Each gets at most one search per 15 seconds, and a CAPTCHA pauses it for half
an hour, while DuckDuckGo, next in the list, answers instead. In tests here
Bing answered and Google showed a CAPTCHA
([details](docs/WEB-SEARCH.md#search-engines)).
"Never ask" leaves the egress guard as the only check, and it reads just the
text of a command. It refuses cloud metadata addresses, denied domains (Chinese,
Russian, Iranian and Israeli; change them in `~/.local-claude/guard-domains.conf`),
file-sharing and paste sites, uploads, `git push` and access to credential
files, but a script the model writes and runs can
still connect anywhere; only the [sandbox](docs/SECURITY.md#setting-up-the-sandbox) stops
that. Nothing asks before files are deleted or overwritten either, so keep work
in git, and push yourself.

[Working modes](#working-modes) explains the privacy choices, and the sections
under [What it does, area by area](#what-it-does-area-by-area) list the other
settings and their alternatives.

## Requirements

- **Claude Code** already installed and on your `PATH`
- **Linux x64** (tested). The installer also has a macOS/arm64 path, but it has
  never been run on a Mac
- **A GPU helps but is not required.** NVIDIA via Vulkan needs no CUDA toolkit
- **bubblewrap and socat**, and on Ubuntu 24.04+ an AppArmor profile, for the
  sandbox around the model's shell commands; see
  [docs/SECURITY.md](docs/SECURITY.md#setting-up-the-sandbox). Without them
  sessions still run, unsandboxed, and say why
- **RAM decides which model you can run**: 31 GB or more for the default,
  Qwen4-35B-A3B; smaller choices down to about 21 GB are in
  [docs/MODELS.md](docs/MODELS.md). `./install.sh` works this out for you and
  prints the right download command

## Quickstart

```bash
git clone <this-repo> local-claude && cd local-claude
./install.sh                      # detects hardware, installs llama.cpp, verifies

# fetch a model, both parts one after the other (slow and resumable — run it detached)
setsid nohup sh -c 'local-claude pull unsloth/Qwen4-35B-A3B-GGUF \
    UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf \
    c70ce391c1a6bb464837e52c5c5648292cb48b7ab38fb01b2238ed0676b97cb8 &&
  local-claude pull unsloth/Qwen4-35B-A3B-GGUF \
    UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf \
    419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4' \
  </dev/null >/dev/null 2>&1 &
local-claude models               # watch progress

local-claude bench --tune         # measure the best expert split for your GPU
local-claude                      # start coding
```

Installs go to `~/.local/share/local-claude`, `~/.local-claude` and `~/models`.
Nothing needs root, and [uninstalling](docs/INSTALL.md#uninstalling) is three
`rm -rf`s.

## Commands

```bash
local-claude                      # interactive REPL on the local model
local-claude -p "prompt"          # print mode
local-claude status               # what is loaded, how it is split, what is on
local-claude models               # local models + download progress
local-claude start / stop         # manage the server without launching Claude
local-claude bench --tune         # sweep --n-cpu-moe and --ubatch-size, store both
local-claude pull <repo> <file> [sha256]
local-claude init                 # scaffold hooks + CLAUDE.md into another project
local-claude attempts N "task"    # best-of-N, gated on .claude/verify.sh
local-claude pin [off|<binary>]   # keep the Claude Code version you checked
```

## Working modes

Two choices decide how private a session is: what it keeps on your disk
(`LOCAL_STORAGE`) and whether the model can reach the web (`LOCAL_SEARCH`).
Everything else is the same in every mode: inference is local, nothing goes to
Anthropic, and the safeguards are on.

| What a session keeps | Web search on (default) | No web access (`LOCAL_SEARCH=0`) |
|---|---|---|
| **History, apart from your cloud sessions** (default) | **Default:** `local-claude`. Transcripts, prompt history and memory in `~/.local-claude/claude`; queries go to search engines | **Offline:** `LOCAL_SEARCH=0 local-claude`. History is kept; the model knows only your files and what it learned in training |
| **Nothing** (`LOCAL_STORAGE=none`) | **Nothing kept:** `LOCAL_STORAGE=none local-claude`. No transcript, prompt history or memory, and no server log for a server it starts; searches still go out | **Stealth:** nothing kept and nothing sent, see below |
| **History, shared with your cloud sessions** (`LOCAL_STORAGE=shared`) | `LOCAL_STORAGE=shared local-claude`. History in `~/.claude`, where cloud sessions can resume it and read its memory | `LOCAL_STORAGE=shared LOCAL_SEARCH=0 local-claude` |

**Stealth: nothing kept, nothing sent.** For a session that leaves no trace and
reaches nothing outside the machine without asking you:

```bash
local-claude stop        # only if no other session uses the server: a running server keeps its log setting
LOCAL_STORAGE=none LOCAL_SEARCH=0 LOCAL_GUARD_ALLOW=none local-claude
```

`LOCAL_STORAGE=none` keeps no transcript, prompt history, memory or file
snapshots, and a server the session starts keeps no log. `LOCAL_SEARCH=0` takes
away the web tools, so no query or page request leaves, and Claude Code keeps no
log of a search server. `LOCAL_GUARD_ALLOW=none` makes the egress guard ask
before any command reaches any host, package indexes and GitHub included. What
remains on disk is Claude Code's housekeeping file, which holds nothing of the
conversation. Two limits remain: a command you approve can still use the
network, and tools such as `pip` reach their own servers without naming them,
so the guard does not see them; Claude Code asks before running any command it
has not been allowed. What keeping nothing costs (no `/resume`, no `/rewind`,
no memory between sessions) is in
[docs/PRIVACY.md](docs/PRIVACY.md#what-keeping-nothing-costs).

**Making a mode your default.** Settings are environment variables, so an alias
or an `export` in `~/.bashrc` keeps a mode for good:

```bash
alias lc-private='LOCAL_STORAGE=none local-claude'
alias lc-stealth='LOCAL_STORAGE=none LOCAL_SEARCH=0 LOCAL_GUARD_ALLOW=none local-claude'
export LOCAL_STORAGE=none     # or keep nothing in every session
```

Each mode combines with every other setting below, such as the search engines,
the safeguards or the model.

## Changing a setting

Every setting is an environment variable: put it in front of the command for
one run, or export it to make it your default. Each takes effect at one of two
moments. **Session** settings are read every time you run `local-claude`.
**Server** settings are read only when the model server starts, and a running
server is reused unchanged, so close the sessions using it and run
`local-claude stop` first. Anything you set yourself (a Claude Code variable, a
key in a `settings.json`, a `--settings`) wins over the launcher's default
([how they combine](docs/CLAUDE-CODE.md#how-your-settings-combine-with-the-launchers)).
`local-claude status` shows what the next session gets.

## What it does, area by area

Each area below says what local-claude does by default, lists the settings you
are most likely to change and their alternatives, and links to the page with
the details and every option. How the programs fit together is in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

### Privacy

The conversation stays on the machine, and nothing goes to Anthropic at
runtime: the launcher switches off Claude Code's usage statistics, error and
feedback reports, update checks and mirroring to claude.ai. Local sessions keep
their history in `~/.local-claude/claude`, which your cloud sessions never read,
and the launcher's own logs hold no prompts. What leaves the machine is web
search, downloads you start, and what commands you approve reach.

| Setting | Default | Other choices | When |
|---|---|---|---|
| `LOCAL_STORAGE` | `separate`: history kept apart | `none`: nothing of the conversation kept. `shared`: `~/.claude`, visible to cloud sessions | session |
| `LOCAL_SERVER_LOG` | kept, with timings only | `0`: no server log (the default under `LOCAL_STORAGE=none`) | server |
| `LOCAL_BACKGROUND_TRAFFIC`, `LOCAL_FEEDBACK`, `LOCAL_REMOTE` | off | `1` turns that part of Claude Code's traffic to Anthropic back on | session |

Every file a session writes, every connection it makes, and what keeping
nothing costs: [docs/PRIVACY.md](docs/PRIVACY.md).

### Web search

The model searches and reads pages with two tools, `web_search` and
`web_fetch`, from a small server on your machine; Claude Code's own web tools,
which need Anthropic's servers, are off. Searches go to DuckDuckGo, which needs
no setup but pauses after a burst of searches, then to SearXNG or Brave if you
set one up. Google and Bing can be read through a headless browser, only when
you name them, and against their terms.

| Setting | Default | Other choices | When |
|---|---|---|---|
| `LOCAL_SEARCH` | on | `0`: no web access | session |
| `SEARCH_BACKENDS` | `ddg,searxng,brave`, skipping those not set up | the engines to try, in order, e.g. `ddg` alone, or `google,ddg` with the lynx server | session |
| `LOCAL_SEARCH_BACKEND` | `requests`: through Python | `lynx`: through the lynx text browser | session |

Engines, costs, the two search servers and known issues:
[docs/WEB-SEARCH.md](docs/WEB-SEARCH.md).

### Safety of the model's commands

The model's commands run with your rights, and some open models, Qwen among
them, have been caught reaching for cloud metadata addresses and API keys. So
besides Claude Code asking before commands, every session has deny rules on
credential files, an egress guard that refuses denied hosts and asks before
uploads and unfamiliar hosts, Claude Code's sandbox where the system allows it,
and no keys or SSH agent in its environment.

| Setting | Default | Other choices | When |
|---|---|---|---|
| Permission mode | manual: Claude Code asks before edits and commands | Shift+Tab, or `--permission-mode acceptEdits` | session |
| `LOCAL_SANDBOX` | `auto`: on if it can run here | `1`: required. `0`: off | session |
| `LOCAL_GUARD` | on | `0`: off. Its rules, which domains to refuse, always ask about, or reach without asking, are all in `~/.local-claude/guard-domains.conf`; without that file every command is refused. For one session: `LOCAL_GUARD_ALLOW` (`none`, `*`) | session |
| `LOCAL_DENY_SECRETS` | on | `0`: the model may read credential files | session |
| `LOCAL_SECRET_ENV` | off: no SSH agent or tokens for commands | `1`: kept | session |

On Ubuntu 24.04 and later the sandbox needs a one-time step with sudo. Each
safeguard, its gaps, and how to set up the sandbox:
[docs/SECURITY.md](docs/SECURITY.md).

### Model and speed

A Mixture-of-Experts model stores far more than it reads: Qwen4-35B-A3B holds
35B parameters but routes each token through only 8 of 256 experts per layer,
about 3B parameters per token. So the launcher keeps on the graphics card what
every token reads (attention, the KV cache, the shared experts) and streams the
experts from RAM (`--n-cpu-moe`), and `local-claude bench --tune` measures the
best split for your machine. On the reference machine (RTX 4060 Laptop with
8 GB, 31 GB RAM) Qwen4 reads prompts at about 870 tokens per second and writes
about 32, on a CUDA build of llama.cpp.

| Setting | Default | Other choices | When |
|---|---|---|---|
| `LOCAL_MODEL_FILE` | the best model in `~/models` | a file name or path | session; another model restarts the server |
| `LOCAL_THINKING` | on: the model reasons before answering | `0`: faster turns, weaker answers | server |
| `LOCAL_NCMOE`, `LOCAL_UBATCH` | measured by `bench --tune` | values of your own | server |
| `LOCAL_CTX` | 131072 tokens on an 8 GB card | more costs VRAM; keep it above 100k | server |
| `LOCAL_HOST` | `127.0.0.1`: this machine only | `0.0.0.0` with `LOCAL_API_KEY`, or an SSH tunnel | server |

Models, vision and switching: [docs/MODELS.md](docs/MODELS.md). Tuning and every
server option: [docs/TUNING.md](docs/TUNING.md). Why the split works, with the
arithmetic: [docs/MOE-OFFLOAD.md](docs/MOE-OFFLOAD.md).

### Claude Code's setup

A local session is plain Claude Code started with the launcher's defaults: the
manual permission mode, since auto mode needs Anthropic's servers; operating
rules for a smaller model in its instructions; your `~/.local-claude/CLAUDE.md`
instead of the global `~/.claude/CLAUDE.md`; only the search server as an MCP
server; and the server's real context size, so it summarises the conversation
in time. `local-claude init` adds a syntax check and a "verify before done" hook
to a project, and `local-claude attempts` runs a task several times until your
test passes. Claude Code updates itself every few days, and a new version can
break local sessions, so `local-claude pin` keeps a version you have checked.

| Setting | Default | Other choices | When |
|---|---|---|---|
| `LOCAL_RULES` | built-in operating rules | `""`: none; or your own text | session |
| `LOCAL_CLAUDE_MD` | `~/.local-claude/CLAUDE.md`, if it exists | another file | session |
| `LOCAL_GLOBAL_CLAUDE_MD` | `0`: `~/.claude/CLAUDE.md` skipped | `1`: loaded | session |
| `LOCAL_MCP` | `0`: the search server only | `1`: your other MCP servers too | session |
| `local-claude pin` | not pinned: sessions follow updates | `pin`: keep the installed version; `pin off`: follow updates again | until changed |

How your settings combine with the launcher's, what the model is told, its
context budget, versions, and the project checks:
[docs/CLAUDE-CODE.md](docs/CLAUDE-CODE.md).

## Documentation

| Page | What it covers |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | the parts, and what happens when you run `local-claude` |
| [docs/PRIVACY.md](docs/PRIVACY.md) | what a session keeps, what leaves the machine, keeping nothing |
| [docs/WEB-SEARCH.md](docs/WEB-SEARCH.md) | search engines, the two search servers, known issues |
| [docs/SECURITY.md](docs/SECURITY.md) | what the model's commands can reach, and the safeguards |
| [docs/MODELS.md](docs/MODELS.md) | which model fits, quantisation, vision, switching |
| [docs/TUNING.md](docs/TUNING.md) | speed and memory, and every server option |
| [docs/CLAUDE-CODE.md](docs/CLAUDE-CODE.md) | how Claude Code is set up: settings, instructions, versions, project checks |
| [docs/INSTALL.md](docs/INSTALL.md) | platforms, installer options, updating, uninstalling |
| [docs/MOE-OFFLOAD.md](docs/MOE-OFFLOAD.md) | why the expert split works, with the arithmetic |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | when something does not work |
| [docs/DESIGN-NOTES.md](docs/DESIGN-NOTES.md) | what was tried and rejected |
| [CONTRIBUTING.md](CONTRIBUTING.md) | the tests, and what to check after a Claude Code update |

## Limitations

- First request after a server start loads the model — expect up to a minute.
- Features that require Anthropic's cloud (claude.ai connectors, account
  features) are inactive. The agentic loop — files, bash, permissions, subagents,
  hooks, search — is fully local.
- Claude Code prints `unrecognized_model` for any local model. Cosmetic.
- Web search is best effort without setup: DuckDuckGo, the one engine that
  needs none, pauses after a burst of searches. See
  [docs/WEB-SEARCH.md](docs/WEB-SEARCH.md).
- The default backend is Vulkan, because llama.cpp ships no Linux CUDA binary and
  Vulkan needs nothing installed. A source-built CUDA backend is ~20% faster on
  decode and ~50% on prefill — `./bin/build-cuda.sh --install-nvcc`, see
  [docs/TUNING.md](docs/TUNING.md#backend-cuda-vs-vulkan).
- Only the reference machine is tested: Linux x64 with an NVIDIA card.

## License

Copyright (C) 2026 tkusmierczyk.

Licensed under the GNU Affero General Public License, version 3 — see
[LICENSE](LICENSE). You may use, change and share it; if you distribute a
modified version, or let others use one over a network, you must publish its
source under the same license.

If those terms do not fit your use, for example in a closed-source or commercial
product, a separate commercial license is available: open an issue to ask.

This is an independent project, not affiliated with or endorsed by Anthropic.
Claude Code is not included; install it separately, under Anthropic's terms.

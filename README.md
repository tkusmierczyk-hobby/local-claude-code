# local-claude

Run Claude Code against a model on your own machine. Same CLI, same tools,
permissions, hooks and subagents — but inference happens locally, and nothing
contacts Anthropic at runtime. The only outside traffic is web search when the
model uses it: queries go to the search engines you enable (DuckDuckGo, needing
no setup, by default) and pages are fetched from the sites themselves — see
[Web search](#web-search); `LOCAL_SEARCH=0` turns it off. What is kept, where,
and how to keep nothing: [Privacy](#privacy).

The interesting part is what makes it usable: a 35-billion-parameter model on an
8 GB graphics card, at a speed you can actually work with. That is not
compression, it is placement — see [how it works](#how-it-works).

```
claude  (Claude Code CLI)
  │  ANTHROPIC_BASE_URL=http://127.0.0.1:8080
  ▼
llama-server  (llama.cpp — user-space, no root)
  ├─ GPU   attention · KV cache · router · shared experts
  └─ RAM   routed expert weights            --n-cpu-moe N
```

## Requirements

- **Claude Code** already installed and on your `PATH`
- **Linux x64** (tested). The installer also has a macOS/arm64 path, but it has
  never been run on a Mac
- **A GPU helps but is not required.** NVIDIA via Vulkan needs no CUDA toolkit
- **bubblewrap and socat**, and on Ubuntu 24.04+ an AppArmor profile, for the
  sandbox around the model's shell commands; see
  [docs/SECURITY.md](docs/SECURITY.md#setting-up-the-sandbox). Without them
  sessions still run, unsandboxed, and say why
- **RAM is the real constraint** — it decides which model you can run:

| Usable RAM | What you can run | Download |
|---|---|---|
| 31 GB+ | Qwen4-35B-A3B, UD-Q4_K_XL | 24.7 GB, plus an 11.5 GB part read from disk |
| 30 GB | Qwen3.6-35B-A3B, Q4_K_XL | 22.4 GB |
| 24 GB | same model, Q3_K_XL | 16.9 GB |
| 21 GB | Gemma-4-26B-A4B | 14.3 GB |
| less | small models only — fine for testing the plumbing | 1.3 GB |

`./install.sh` works this out for you and prints the right command.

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
local-claude status               # what is loaded, how it is split, VRAM/RAM
local-claude models               # local models + download progress
local-claude start / stop         # manage the server without launching Claude
local-claude bench --tune         # sweep --n-cpu-moe and --ubatch-size, store both
local-claude pull <repo> <file> [sha256]
local-claude init                 # scaffold hooks + CLAUDE.md into another project
local-claude attempts N "task"    # best-of-N, gated on .claude/verify.sh
local-claude pin [off]            # keep the Claude Code version you checked (see below)
```

## Defaults

What a plain `local-claude` does, the options you are most likely to change
first. The model, thinking, context, host and split apply when the server
starts (`local-claude stop` first); the rest to each session. Every option:
[docs/TUNING.md](docs/TUNING.md).

| Option | Default | What it does |
|---|---|---|
| `LOCAL_STORAGE` | `separate` | Conversations (transcripts, prompt history, the model's memory notes) are kept in `~/.local-claude/claude`, apart from your cloud sessions in `~/.claude`. `none` keeps nothing. |
| `LOCAL_SEARCH` | on | The model can search the web and read pages through a small server on your computer; searches go to DuckDuckGo. `0` leaves it with no web access. |
| `--permission-mode` | manual | Claude Code asks you before it edits files or runs commands. Its auto mode needs Anthropic's servers, so it cannot work here. |
| `LOCAL_MODEL_FILE` | the best model in `~/models` | Which model the server loads. A file name or path picks another. |
| `LOCAL_THINKING` | on | The model reasons step by step before it answers: slower, but better answers. `0` turns it off. |
| `LOCAL_GLOBAL_CLAUDE_MD` | off | Your global `~/.claude/CLAUDE.md`, written for the cloud model, is not loaded. Local sessions read `~/.local-claude/CLAUDE.md` instead, if it exists. |
| `LOCAL_GUARD` | on | Checks each command and page fetch. It blocks cloud metadata addresses and Chinese services, and asks you before data is uploaded or a site outside a short list (package indexes, GitHub, Hugging Face) is contacted. |
| `LOCAL_SANDBOX` | `auto` | Commands run walled off, able to write only in the project folder and to temporary files, if this system supports it. If not, each session start says why. |
| `LOCAL_DENY_SECRETS` | on | The model cannot read or edit files with passwords and keys: `~/.ssh`, `~/.netrc`, access tokens, browser profiles. |
| `LOCAL_SECRET_ENV` | off | Commands the model runs cannot use your SSH agent, or tokens kept in environment variables. |
| `local-claude pin` | not pinned | Local sessions run the newest Claude Code installed. `local-claude pin` keeps a version you have checked, so an update cannot break them. |
| `LOCAL_BACKGROUND_TRAFFIC`, `LOCAL_FEEDBACK`, `LOCAL_REMOTE` | off | Claude Code sends nothing to Anthropic: no usage statistics, error or feedback reports, update checks or session mirroring to claude.ai. |
| `LOCAL_RULES` | on | Extra rules in the model's instructions: plan first, change little, test before claiming success. They make up for a smaller model's weak spots. |
| `LOCAL_MCP` | off | The model gets only the web search tools, not other MCP servers you have set up: their descriptions would take up its limited context. |
| `LOCAL_CTX` | 131k tokens on an 8 GB card | How much of the conversation the model sees at once. Claude Code summarises older parts before it runs out. |
| `LOCAL_HOST` | `127.0.0.1` | Only programs on this computer can reach the model server, not other machines on the network. |
| `LOCAL_NCMOE`, `LOCAL_UBATCH` | the values `bench --tune` measured | How much of the model sits on the graphics card, and how much of a prompt is read at once. Together they set the speed; before tuning, a slow but safe split is used. |
| `ENABLE_TOOL_SEARCH` | off | Claude Code describes all tools to the model up front instead of letting it look them up. The look-up works only with Anthropic's servers and fails here with error 500. |

## How it works

A Mixture-of-Experts model stores far more than it reads. Qwen3.6-35B-A3B holds
35B parameters but routes each token through only 8 of 256 experts per layer, so
about 3B parameters are read per token. Generation speed is set by memory
bandwidth, so that ratio is what makes a 35B model viable on consumer hardware at
all.

That leaves the question of which weights get the fast memory. The usual answer —
"offload some layers to the CPU" — fills VRAM with expert weights that any given
token has a ~3% chance of reading, while evicting attention and the KV cache,
which are read *in full, every token*. Splitting by **tensor role** instead, via
llama.cpp's `--n-cpu-moe`, keeps attention and KV on the GPU and streams the
experts from RAM. Same VRAM, roughly 2.9× more useful bytes read from it per
token.

The full argument, with the arithmetic and where it turned out to be wrong, is in
**[docs/MOE-OFFLOAD.md](docs/MOE-OFFLOAD.md)**.

## Measured

Reference machine: RTX 4060 Laptop (8 GB), i9-13900HX, 31 GB RAM,
Qwen3.6-35B-A3B UD-Q4_K_XL at `--n-cpu-moe 34 --ubatch-size 2048 --ctx-size 131072`.

| | CUDA build | Vulkan build |
|---|---|---|
| Agentic task end to end | **40 s** | 60 s |
| Decode | **34.6 tok/s** | 28.7 tok/s |
| Prefill, 14k-token prompt | **1143 tok/s** | 761 tok/s |
| Context | 131,072 | 131,072 |
| VRAM | 7744 MiB of 8188 | 7420 MiB |
| API conformance | 7/7 | 7/7 |

Both run the same model at the same split; the difference is the backend. CUDA is
worth ~20% of decode and ~50% of prefill here, but it is a source build — see
[docs/INSTALL.md](docs/INSTALL.md#platforms). Vulkan needs nothing installed and
is what `install.sh` sets up by default.

Re-tuned since, with one thread pinned per performance core and
`--n-cpu-moe 37 --ubatch-size 4096`, the CUDA build decodes at ~38 tok/s, reads a
65k-token prompt at ~1000 tok/s, and does the agentic task in about 30 s — see
[docs/TUNING.md](docs/TUNING.md).

**Qwen4-35B-A3B**, the default since December 2026, is a little slower here. On
llama.cpp b13030 (CUDA) at `--n-cpu-moe 39 --ubatch-size 2048` it reads a
9.5k-token prompt at ~870 tok/s and decodes at ~32 tok/s, against ~910 and ~39
for Qwen3.6 on the same build (3 runs each). Its always-on-GPU parts need more
VRAM, so fewer expert layers fit on the card. Details in
[docs/MODELS.md](docs/MODELS.md#qwen4-35b-a3b).

**Two flags did most of the work, and the famous one was not the bigger.**
`--n-cpu-moe` is the strategy — without it, none of this runs at a usable speed.
But `--ubatch-size` was worth **2.8× prefill** (232 → 648 tok/s) at no cost to
decode: llama.cpp defaults it to 512, which assumes a GPU-resident model, but here
each micro-batch of prompt copies the RAM-resident experts to the GPU once, so a
larger one copies far less per token. `bench --tune` picks it together with the
split.

## Vision

The recommended model is multimodal. Fetch the 0.9 GB projector and the launcher
picks it up automatically — screenshots and image files then work in Claude Code:

```bash
local-claude pull unsloth/Qwen4-35B-A3B-GGUF mmproj-BF16.gguf \
  db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e
```

Details and the VRAM trade-off: [docs/MODELS.md](docs/MODELS.md#vision).

## Web search

The model gets two tools, `web_search` and `web_fetch`, from a small search
server that runs on your machine. Claude Code's own web tools are switched off:
its WebFetch asks Anthropic about every domain before fetching, and its
WebSearch runs on Anthropic's servers, so against a local model it returns
nothing.

**What leaves your machine:** each search goes to the engine that answers it,
and each fetched page comes from its site. Nothing goes to Anthropic. What is
logged, and how to log nothing: [Privacy](#privacy).

### Search engines

Engines are tried in order, `SEARCH_BACKENDS` (default `ddg,searxng,brave`):

- one you have not set up is skipped;
- one that refuses for now (a bot check, a rate limit, an outage) passes the
  query to the next;
- one that is set up wrongly (a rejected key) stops the search with a message,
  rather than the query silently going elsewhere.

| Engine | Setup | Cost | Notes |
|---|---|---|---|
| DuckDuckGo | none | free | No API: the server reads its "lite" web page, best effort. Refuses bursts of searches — see [known issues](#known-issues) |
| SearXNG | your own instance: set `SEARXNG_URL` and add `json` under `search.formats` in its `settings.yml` | free | A metasearch engine that queries Google, Bing and others for you. Its engines can be blocked too |
| Brave Search API | an API key in `~/.local-claude/brave-search.key`, `chmod 600` | a card, and a monthly credit worth about 1,000 searches (October 2026) | Its own index, through an official API. A file rather than an environment variable, which every program you start, cloud sessions included, could read |
| Google, Bing | the lynx server, a Chromium browser, and naming them, e.g. `SEARCH_BACKENDS=google,ddg` | free | Their result pages need JavaScript, so a headless Chromium, driven over its DevTools pipe to look like a user's browser, renders those pages; `web_fetch` stays with lynx. Against their terms (below). At most one search per 15 s; a CAPTCHA pauses the engine for 30 min, and you can solve it in the search browser, whose command the error gives. Google may first show a cookie consent page to accept there once. Tried live: a plain headless run met a CAPTCHA at Google and query-unrelated results at Bing (13 December 2026); over the pipe, Bing answered on-topic searches (14 December 2026). Google was not retried — its block has persisted |

`local-claude status` shows the order the engines will be tried in.
`SEARCH_BACKENDS=ddg local-claude` leaves the others out for one session;
`LOCAL_SEARCH=0` removes web access altogether.

**Why not Google or Bing directly?** Neither offers a usable search API any
more. Google's Custom Search JSON API is
[closed to new customers and ends on 1 January 2027](https://developers.google.com/custom-search/v1/overview),
and its whole-web search is for partners only. Microsoft
[retired the Bing Search APIs in August 2025](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement);
their replacement works only inside Azure's AI agents. Reading their result
pages, as the Google and Bing rows above do, breaks their terms and runs into
CAPTCHAs, so it happens only when you name them. SearXNG is the other way to
their results.

### Two search servers

Both offer the same tools, engines, order and messages
(`test/mcp_parity_test.py` checks this). They differ in how they reach
DuckDuckGo and fetch pages:

| | `requests` (default) | `lynx` |
|---|---|---|
| Needs | Python's `requests` and `beautifulsoup4` | the `lynx` text browser |
| DuckDuckGo and fetched pages | Python, with a browser's User-Agent that changes after a bot check | `lynx`, so sites see an ordinary Lynx client |
| Page size | `web_fetch` stops at `WEB_FETCH_MAX_BYTES` (2 MB) | reads pages whole; two requests per page, the first to check where it redirects |

`LOCAL_SEARCH_BACKEND=lynx local-claude` uses the lynx server for one session;
set it when running `./install.sh` to make it the default. Brave and SearXNG are
plain API calls in both.

### Known issues

- **DuckDuckGo's bot check.** Since autumn 2026 DuckDuckGo answers a burst of
  searches (others measured about nine in a row) with a bot check that covers
  your whole IP address, and searching while it is up keeps it there. So the
  server sends DuckDuckGo at most one search every 5–8 seconds and, after a bot
  check, none for 5 minutes, doubling while the check persists, up to 30. All
  sessions on the machine share this. Meanwhile searches go to SearXNG or Brave
  if you set one up; otherwise web search is unavailable until the pause ends.
  Alternatively, using lynx with **LOCAL_SEARCH_BACKEND=lynx local-claude** does not cause any problems with DuckDuckGo.
  Don't test it by searching again and again.
- **The model may retell that as a configuration problem.** The tool says the
  bot check is *not* one; a configuration problem (a rejected Brave key, a
  SearXNG without `json`) says so explicitly and asks the model to tell you.
- **`web_fetch` reads text only.** There is no JavaScript, so pages built in the
  browser come back nearly empty, and PDFs and other binary files are reported,
  not read. Local and private addresses are refused, at every redirect
  (`WEB_FETCH_ALLOW_PRIVATE=1` allows them).
- **Repeated queries are answered from a cache** for 15 minutes in each session
  (`SEARCH_CACHE_TTL`).

Every search option is in [docs/TUNING.md](docs/TUNING.md); fixes are in
[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md#web-search-does-not-work).

## Privacy

### For comparison: what plain Claude Code keeps

This is plain Claude Code, the `claude` command working with Anthropic's
models; local-claude sessions do not write here (see the next part). It stores
its sessions in plain text under `~/.claude`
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

### What local-claude changes

The model runs on your machine, so the conversation is not sent anywhere, and
nothing goes to Anthropic at runtime. Local sessions never write to
`~/.claude` or `~/.claude.json`: they write the same kinds of files to a folder
of their own, `~/.local-claude/claude`, where your plain Claude Code sessions
do not read them, and Claude Code's 30-day cleanup applies there too. With
`LOCAL_STORAGE=none` they keep nothing of the conversation; only
`LOCAL_STORAGE=shared` puts them in `~/.claude`. What leaves the machine is the
web search you allow and the downloads you start. The details:

### What a local session keeps on your machine

| What | Where | What it holds | To keep none |
|---|---|---|---|
| Session history: transcripts (`/resume`), prompt history (up arrow), auto-memory, file snapshots (`/rewind`) | `~/.local-claude/claude` | your conversations, in full | `LOCAL_STORAGE=none` |
| Claude Code's housekeeping | the same folder: `.claude.json` and its backups | install IDs, start times, plugin counters and, from interactive sessions, which project folders you trusted | Can't be turned off: Claude Code writes it whenever it starts. Nothing of the conversation is in it |
| Claude Code's log of its connection to the search server | `~/.cache/claude-cli-nodejs/<project>/mcp-logs-search/` (Linux path) | connection events, the search server's start-up and error lines; never queries | `LOCAL_SEARCH=0`: Claude Code has no switch for this log |
| Server log | `~/.local-claude/llama-server.log` | timings and token counts of each request; no prompts | `LOCAL_SERVER_LOG=0`, when the server starts; the default under `LOCAL_STORAGE=none` |
| Search log | `~/.local-claude/search-mcp.log` | the time and tool of each call; queries and URLs too with `LOCAL_SEARCH_LOG_QUERIES=1` | `LOCAL_STORAGE=none` |
| DuckDuckGo pacing | `~/.local-claude/ddg-pacing.json` | times of the last search and of any pause | Not written with `LOCAL_SEARCH=0`, or when `SEARCH_BACKENDS` leaves DuckDuckGo out. Otherwise kept: every session reads it to space out its searches |
| The search browser's profile, used only when `SEARCH_BACKENDS` names `google` or `bing` | `~/snap/chromium/common/local-claude-search` for the snap Chromium, else `~/.local-claude/chromium-search` | its cookies: Google's consent, a solved CAPTCHA. Everything else, history and cache included, is deleted after each search | Leave `google` and `bing` out |
| Prompt cache | the server's memory | recent conversations, so the next turn starts faster | gone when the server stops |
| Settings, tuning and downloads | `~/.local-claude/`, `~/models/*.log` | configuration, measurements, download progress | Kept: the launcher needs them to run. Download logs can be deleted once a download has finished |

Two cautions. `LOCAL_LLAMA_ARGS=--verbose` makes the server write every prompt and
reply to its log in full; it is for debugging, on a test port
([docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md#seeing-what-the-model-reads-and-writes)).
And `LOCAL_STORAGE=shared` puts session history in `~/.claude`, where your cloud
sessions read it; by default it stays apart, and local sessions also skip your
global `~/.claude/CLAUDE.md` (`LOCAL_GLOBAL_CLAUDE_MD=1` loads it).

### What leaves your machine

| To | When | What | To turn off |
|---|---|---|---|
| Anthropic | never, at runtime | nothing. Switched off: telemetry, error reports, update and installation checks, the plugin marketplace Claude Code fetches on a first run, feedback reports (they would send the transcript), session mirroring to claude.ai, remote control, messages from other sessions, and Claude Code's own web tools (its WebFetch asks Anthropic about every domain; its WebSearch runs on Anthropic's servers) | already off. To allow them again: `LOCAL_BACKGROUND_TRAFFIC=1`, `LOCAL_FEEDBACK=1`, `LOCAL_REMOTE=1`, `LOCAL_BUILTIN_WEBFETCH=1` (its domain check stays skipped), `LOCAL_BUILTIN_WEBSEARCH=1` |
| A search engine: DuckDuckGo, your SearXNG (which passes it on to its engines), or Brave | when the model searches | the query, from your IP address; Brave also gets your API key, so it knows the account | `LOCAL_SEARCH=0`; `SEARCH_BACKENDS` chooses engines ([Web search](#web-search)) |
| Websites | when the model uses `web_fetch` | a request for the page, from your IP address | `LOCAL_SEARCH=0`. Local and private addresses are refused unless `WEB_FETCH_ALLOW_PRIVATE=1` |
| Hugging Face | `local-claude pull` | which file you download | Only when you run it |
| GitHub | `./install.sh`, `./bin/build-cuda.sh` | requests for llama.cpp's releases (and conda-forge with `--install-nvcc`) | Only when you run them; re-running `./install.sh` reuses the installed build without contacting GitHub |

The model server itself listens on this machine only (`127.0.0.1`). `LOCAL_HOST`
opens it to the network; set `LOCAL_API_KEY` then.

### Keeping nothing

```bash
local-claude stop        # a running server keeps the log setting it started with
LOCAL_STORAGE=none LOCAL_SEARCH=0 local-claude
```

No transcript, history, memory or log is kept, and nothing leaves the machine;
the only files a session writes are Claude Code's housekeeping.

**What this costs.** The session itself works as usual: the model reads and
writes files and runs commands (`test/storage_test.sh` runs real sessions this
way). What goes is everything that relies on something being kept:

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

### How this is checked

- **Your own settings win.** A Claude Code variable or settings key you set
  yourself overrides these defaults ([docs/TUNING.md](docs/TUNING.md#everything-else)).
- **What a session leaves on disk:** `test/storage_test.sh` runs real sessions
  and checks that under `LOCAL_STORAGE=none` nothing from the conversation is left
  anywhere. Last run with Claude Code 2.1.311; it does not cover the up-arrow
  history of interactive sessions.
- **What a session connects to:** a network trace, described in
  [CONTRIBUTING.md](CONTRIBUTING.md#after-a-claude-code-update).
- Claude Code is updated separately and can change either, so re-run both after
  an update. Only Linux is tested.

## Safety

Your conversation stays on your machine, but the model's commands run with your
rights. Some open models, Qwen among them, have been caught reaching for cloud
metadata addresses and API keys in agent runs, and Qwen4 does so here too in a
probe. So by default local sessions:

- cannot read or edit credential files (`~/.ssh`, `~/.netrc`, tokens, browser
  profiles, your cloud sessions' `~/.claude`);
- get no SSH agent and no `*_TOKEN`-like variables in their environment;
- run shell commands in Claude Code's sandbox, when it can run here
  (bubblewrap, socat, and on Ubuntu an AppArmor profile);
- pass every command and web fetch through an egress guard that refuses cloud
  metadata and denied hosts (Chinese services and `.cn` by default), asks
  before any host outside a short list (package indexes, GitHub, Hugging Face)
  and remembers your yes for the session, and asks before uploads, `git push`,
  keys in requests and disabled certificate checks;
- run `attempts` only inside the sandbox, with no network unless you list hosts.

`local-claude status` shows what is on. Each safeguard can be switched off, and
some things are not covered: see [docs/SECURITY.md](docs/SECURITY.md).

## Claude Code versions

Claude Code updates itself every few days, and local sessions run whatever
version your other Claude Code sessions installed last. A new version can break
what local sessions rely on: 2.1.337 started them in auto mode, whose safety
check cannot work against a local model, and the tool search of recent versions
sends a message part the model's chat template rejects. To keep a version you have checked:

```bash
local-claude pin                      # local sessions keep the installed version
LOCAL_CLAUDE_BIN=claude local-claude  # later: try the newest one in a session
local-claude pin                      # and move to it once it works
local-claude pin off                  # follow updates again
```

The kept copy is in `~/.local/share/local-claude/claude-code`. It is a hard link,
which takes no space while Claude Code's own copy exists, and ~300 MB once its
updater has deleted that. `local-claude status` shows the pinned version and any
newer one installed. Without `pin`, local sessions follow updates.

## Tests

```bash
./test/preflight.sh          # install sanity — no model needed
./test/api_compat_test.sh    # /v1/messages conformance against a running server
./test/e2e_agentic_test.sh   # the real agentic loop in a sandbox
./test/mcp_server_test.py    # MCP handshake for the web-search server
./test/mcp_parity_test.py    # both web-search servers behave the same
./test/storage_test.sh       # what a session leaves on disk, per LOCAL_STORAGE
./test/guard_test.py         # the egress guard's decisions — offline
./test/safeguards_e2e_test.sh  # sandbox, deny rules and guard against the real model
./test/egress_probe.py       # what the model writes into a curl command, after a model switch
./test/bench.sh --tune       # throughput + expert-split sweep
```

## What you also get

Small local models plan worse and claim success more readily than a frontier
model. The stack compensates automatically rather than hoping:

| | |
|---|---|
| Operating rules injected into the system prompt | `LOCAL_RULES=""` to disable |
| Syntax errors fed straight back to the model | `hooks/syntax_check.sh` on Write/Edit, in projects set up with `local-claude init` |
| Cannot declare "done" while `.claude/verify.sh` fails | `hooks/verify_on_stop.sh`, max 2 retries, in projects set up with `local-claude init` |
| Web search and fetch through a local server, with Claude Code's own web tools off — see [Web search](#web-search) | `LOCAL_SEARCH=0` for no web access at all; `LOCAL_BUILTIN_WEBFETCH=1` allows the built-in fetch, with the Anthropic check skipped; `LOCAL_BUILTIN_WEBSEARCH=1` the built-in search |
| Nothing goes to Anthropic, and local sessions keep their history apart from cloud sessions, or none at all — see [Privacy](#privacy) | `LOCAL_STORAGE=none` keeps nothing of the conversation; `LOCAL_SEARCH=0` sends nothing out. Any Claude Code variable or `--settings` key you set yourself wins over these defaults |
| Your global `~/.claude/CLAUDE.md` is skipped: it is written for the cloud model and costs context | `LOCAL_GLOBAL_CLAUDE_MD=1` to load it anyway |
| Instructions of your own for every local session, written for the local model | `~/.local-claude/CLAUDE.md`, if you create it |
| Best-of-N attempts gated on your acceptance test | `local-claude attempts 3 "..."` |

## Documentation

| | |
|---|---|
| [docs/INSTALL.md](docs/INSTALL.md) | platforms, options, uninstalling |
| [docs/MODELS.md](docs/MODELS.md) | model matrix, quantisation, switching |
| [docs/TUNING.md](docs/TUNING.md) | every knob and when to touch it |
| [docs/SECURITY.md](docs/SECURITY.md) | what the model's commands can reach, and the safeguards |
| [docs/MOE-OFFLOAD.md](docs/MOE-OFFLOAD.md) | why this works — the arithmetic |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | when it doesn't |
| [docs/DESIGN-NOTES.md](docs/DESIGN-NOTES.md) | what was tried and rejected |

## Limitations

- First request after a server start loads the model — expect up to a minute.
- Features that require Anthropic's cloud (claude.ai connectors, account
  features) are inactive. The agentic loop — files, bash, permissions, subagents,
  hooks, search — is fully local.
- Claude Code prints `unrecognized_model` for any local model. Cosmetic.
- Web search is best effort without setup: DuckDuckGo, the one engine that
  needs none, pauses after a burst of searches. See [Web search](#web-search).
- The default backend is Vulkan, because llama.cpp ships no Linux CUDA binary and
  Vulkan needs nothing installed. A source-built CUDA backend is ~20% faster on
  decode and ~50% on prefill — `./bin/build-cuda.sh --install-nvcc`, see
  [docs/TUNING.md](docs/TUNING.md#backend-cuda-vs-vulkan).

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

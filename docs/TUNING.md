# Tuning

Two flags do almost all of the work. One is famous, the other is not.

## Run the sweep first

```bash
local-claude bench --tune
```

This starts the real server at each candidate split, times a long-prompt request,
stops at the first value that will not allocate, then tries a doubled micro-batch
(below), and writes the winners to `~/.local-claude/ncmoe.<build>` and
`ubatch.<build>`, where the launcher reads them. It measures the actual server — same context, slots and
KV type you run — because all three consume the VRAM the expert layers compete
for, and `llama-bench` would size its KV cache from its own arguments instead.

Re-run it after changing model, quantisation, context size, KV type, or llama.cpp
build.

## `--n-cpu-moe` — the strategy

Keeps the routed experts of the first N layers in system RAM; everything else
goes to the GPU. Lower N means more expert weights in VRAM and a faster token,
until the allocation fails outright.

Reference machine, 8 GB VRAM, 40-layer model:

| `--n-cpu-moe` | prefill tok/s | decode tok/s | VRAM |
|---|---|---|---|
| 40 (all experts in RAM) | 159.0 | 26.8 | 4115 MiB |
| 38 | 189.2 | 27.7 | 5111 MiB |
| 36 | 198.6 | 28.4 | 6039 MiB |
| **34** | 210.5 | **29.5** | 6967 MiB |
| 32 | — | — | did not start |

Each pair of layers costs ~930 MiB. Tuning from 40 to 34 was worth 10% of decode:
the flag's *existence* is the win, its exact value is polish.

## `--ubatch-size` — the one nobody looks at

Same split, varying the micro-batch:

| `--ubatch-size` | prefill tok/s | decode tok/s |
|---|---|---|
| 512 — llama.cpp's default | 231.9 | 30.5 |
| 1024 | 391.8 | 31.6 |
| **2048** | **648.1** | 31.0 |
| 3072 / 4096 | — | compute buffer no longer fits at this split |

**2.8× prefill, decode untouched.** The 512 default is sized for a model that
lives on the GPU. Here, prompt processing copies the RAM-resident experts to the
GPU once per micro-batch (llama.cpp does this for any batch of 32+ tokens; see
[MOE-OFFLOAD.md](MOE-OFFLOAD.md#the-flag-that-mattered-more-than-the-tuning)), so
a larger micro-batch pays that copy fewer times per token.

4096 fits once more expert layers move to RAM, and that trade pays: on the CUDA
build with pinned threads, `--n-cpu-moe 37 --ubatch-size 4096` reads a 9.5k-token
prompt at 1056 tok/s against 854 at 34 / 2048, and decodes at 38.8 against 39.5.
On a 65k-token prompt it is 1005 against 791 tok/s. So `bench --tune` tunes the
pair: after the split sweep it tries a doubled micro-batch at the smallest split
that qualifies, and keeps it if it gains ≥ 10% prefill for ≤ 5% decode. Until you
tune, the micro-batch comes from `install.sh` (by VRAM).

**Starting is not enough: the tuner keeps VRAM in reserve.** The server allocates
GPU memory after start too — the CUDA backend records a graph for each new batch
shape. `--n-cpu-moe 36 --ubatch-size 4096` started, benchmarked fine and passed
the agentic test with 395 MiB free, then crashed on a later request with
`CUDA error: out of memory`. One more layer in RAM left 855 MiB and survived the
same requests. So `bench --tune` rejects any split that leaves less than
`LOCAL_VRAM_MARGIN` (768 MiB) free after its test request. On the reference
machine the old 34 / 2048 left only 447 MiB and is rejected too.

If something else holds VRAM when the server starts, the launcher says
`retrying at 2048` and starts with the smaller micro-batch; an explicit
`LOCAL_UBATCH` is not second-guessed and fails.

## Threads — one per performance core, pinned

Decode multiplies the RAM-resident experts on the CPU with all threads in
lockstep, so the slowest thread sets the pace. The launcher therefore starts one
thread per performance core and pins each to its own core
(`--cpu-mask … --cpu-strict 1`, chosen by `bin/pick-cpus.sh` from `/sys`). Prefill
is unaffected: it runs on the GPU.

Reference machine (i9-13900HX: 8 P-cores with hyperthreading, 16 E-cores), CUDA
build, decode tok/s on a 9.5k-token prompt, with N busy-loop processes competing
for the CPU:

| Threads | idle | 4 busy | 8 busy | 16 busy |
|---|---|---|---|---|
| 16, unpinned (the old default) | 35.4 | 25–34 | 32.6 | 31.0 |
| 8, pinned one per P-core | **39.2** | **37.2** | **36.5** | **35.1** |
| 8, allowed on P-cores but free to move | 39.9 | 29.3 | 14.4 | 31–35 |

Strict pinning is both faster and steadier. Letting the 8 threads move among the
P-cores is not a compromise: under load they pile onto the same cores. The
busy-loop load is CPU-only; a memory-bandwidth-heavy neighbour is untested.

## Everything else

Every default the launcher sets can be changed. Besides the options below, a Claude
Code variable you set yourself, even to an empty value, is left alone (e.g.
`CLAUDE_CODE_DISABLE_AUTO_MEMORY=0 LOCAL_STORAGE=none local-claude`), a key you set
in a `settings.json` the session reads is left to that file, and a `--settings` you
pass is merged with the launcher's, key by key, yours winning. The safeguards
(`permissions`, `hooks`, `sandbox`) are merged a level deeper: a value you set
wins over theirs, and lists are joined, so a `settings.json` with hooks or
permissions of its own does not drop the egress guard or the deny rules. Only
your user settings file and `--settings` can loosen them, not a project's
`.claude/settings.json`, which may come with a cloned repository.

Local sessions read these settings files:

| File | Read |
|---|---|
| `~/.local-claude/claude/settings.json` | as user settings (`LOCAL_STORAGE=separate` or `none`) |
| `~/.claude/settings.json` | only with `LOCAL_STORAGE=shared` |
| `<project>/.claude/settings.json`, `settings.local.json` | always, as in any Claude Code session |

**Permission mode.** Claude Code (2.1.337 and later) starts interactive sessions
in auto mode, where a safety check on Anthropic's server decides which actions
may run. In a local session that check reaches llama-server instead and fails,
so every action stops at "Auto mode can't check actions in this session". The
launcher therefore sets `permissions.defaultMode` to `default` ("manual mode"):
Claude Code asks you before anything it is not allowed to do on its own.
Shift+Tab switches the mode during a session, `--permission-mode acceptEdits`
(or `plan`, …) picks one for a session, and `defaultMode` in your user settings
or a `--settings` replaces the default. A project's own settings file cannot.

Session options (storage, instructions, web tools, the switches above) apply to the
next `local-claude`. Server options (split, micro-batch, threads, context, KV type,
load mode, thinking) apply when the server starts: run `local-claude stop` first,
or a running server is reused unchanged.

| Env | Default | When to touch it |
|---|---|---|
| `LOCAL_CTX` | from VRAM (131072 on 8 GB) | Must exceed 100k, or Claude Code overruns the server before it auto-compacts |
| `LOCAL_NCMOE` | tuned value | Override the sweep |
| `LOCAL_UBATCH` | tuned (4096 here), else from VRAM | See above — the single biggest prefill lever |
| `LOCAL_KV_TYPE` | `q8_0` | `f16` doubles KV memory for little quality gain |
| `LOCAL_LOAD_MODE` | unset (memory-mapped) | `none` puts the RAM-resident experts in pinned memory: prefill 1155 vs 1070 tok/s here, decode unchanged. But ~17 GB is then locked while the server runs, so other programs run out of memory instead of the model slowing down. Use it on a machine that does nothing else |
| `LOCAL_SLOTS` | 2 | Slots share one KV pool; the second stops background calls evicting your conversation's prefix |
| `LOCAL_THREADS` | one per performance core | Setting it also turns pinning off — see Threads above |
| `LOCAL_PIN` | 1 | `0` leaves threads unpinned |
| `LOCAL_THINKING` | 1 | `0` disables chain-of-thought — much faster turns, worse reasoning |
| `LOCAL_MODEL_FILE` | best in `~/models` | Pick a model explicitly |
| `LOCAL_MMPROJ` | the one `mmproj*.gguf` in `~/models` | Vision projector: a path, or a file name in `~/models`. Without one, images fail, and a start says so; `0` means text only, without that warning. When the server starts; see MODELS.md |
| `LOCAL_MMPROJ_DEVICE` | `cpu` | `gpu` offloads the vision tower, costing ~1 GB of VRAM the experts want |
| image tokens | 1024 per image | Fewer misread text, more crashed the server; see MODELS.md, Vision. `LOCAL_LLAMA_ARGS="--image-min-tokens N --image-max-tokens N"` overrides. When the server starts |
| `LOCAL_DEVICE` | autodetected | Force a GPU; never the integrated one |
| `LOCAL_TEMPLATE` | auto-patched | `0` uses the model's stock chat template; a path uses that file as it is, never regenerated — see DESIGN-NOTES |
| `LOCAL_SEARCH` | 1 | `0` drops the web-search MCP server, leaving no web access at all: Claude Code's own web tools are off by default |
| `SEARCH_BACKENDS` | `ddg,searxng,brave` | Search engines to try, in order. DuckDuckGo needs no key, but refuses for a while after a burst of searches; SearXNG needs `SEARXNG_URL`; Brave's Search API needs a key in `~/.local-claude/brave-search.key` and is paid per search beyond a monthly credit. An engine that is not set up is skipped, unless you name it here; one that refuses for now hands over to the next; a rejected key stops the search with a message instead. The key lives in a file rather than a variable so that other programs started from your shell cannot read it. `google` and `bing` (lynx server only) read those engines' result pages through a headless Chromium driven over its DevTools pipe, falling back to a plain `--dump-dom` run when the pipe fails, only when named here. Per session |
| `DDG_MIN_INTERVAL` | 5 | Seconds between searches sent to DuckDuckGo, counted across every session on the machine (they share the IP address it limits). Per session |
| `DDG_COOLDOWN` / `DDG_MAX_COOLDOWN` | 300 / 1800 | Seconds DuckDuckGo is left alone after a bot check, doubling while the check persists, up to the maximum; searching during a block prolongs it. Per session |
| `SEARCH_CACHE_TTL` | 900 | Seconds a session reuses the results of a repeated query; `0` turns this off. Per session |
| `WEB_FETCH_ALLOW_PRIVATE` | 0 | `1` lets web_fetch reach localhost and private networks. Off because the model follows links from pages it has read, and a page can point it at local services. Per session |
| `WEB_FETCH_MAX_BYTES` | 2000000 | Most of a page web_fetch downloads. Per session. The `requests` search server only: `lynx` reads a page whole, and the tool's `max_chars` limits what reaches the model |
| `LOCAL_STORAGE` | `separate` | Where local sessions keep transcripts (`/resume`), prompt history, auto-memory and file snapshots (`/rewind`). `separate`: `~/.local-claude/claude`, never seen by cloud sessions. `none`: no transcript, prompt history, auto-memory or file snapshots; the search server keeps no log, and a server the session starts keeps none either (`LOCAL_SERVER_LOG`). Still written under `none`, with nothing of the conversation in it: Claude Code's housekeeping files in that folder (install IDs, start times, plugin counters), and its log of the connection to the search server, in `~/.cache/claude-cli-nodejs/<project>/`, which no switch turns off (`LOCAL_SEARCH=0` avoids it); and the launcher's one-line note on the latest server crash, `~/.local-claude/llama.crash`, for the status line and `local-claude status`. It costs `/resume`, `/rewind` of the model's file changes, and memory across sessions; the session itself works as usual. `test/storage_test.sh` checks all this; interactive prompt history is untested. `shared`: `~/.claude`, like any Claude Code session, so cloud sessions can see it. Per session |
| `LOCAL_SERVER_LOG` | `1`, but `0` under `LOCAL_STORAGE=none` | Whether llama-server's log, `~/.local-claude/llama-server.log` (timings and token counts, no prompts), is kept. With `0` the server writes to a temporary file instead, which startup reads (why a start failed; the retry at a smaller micro-batch) and deletes once the server is up. A server already running keeps what it was started with: restart it to change this. When the server starts |
| `LOCAL_RESTART` | 3 | How many times in 10 minutes a server that crashed after it was up is started again. A crash is a death by a signal the server did not ask for: SIGKILL when the kernel runs out of RAM, SIGABRT on a CUDA error, a segfault. A server stopped on purpose (`local-claude stop`, Ctrl+C, `kill`) stays stopped. A restart after the GPU ran out of memory uses `--ubatch-size 2048`, unless `LOCAL_UBATCH` is set. `0` never restarts. When the server starts |
| `LOCAL_NOTIFY` | 1 | Sessions show a crash of the server, when and why, on their status line for 10 minutes, unless the server was started again since, or your settings set a status line of their own. `0` leaves the status line out. The reason still goes to the `last crash:` line of `local-claude status`, and to the server log, if kept. Per session |
| `LOCAL_BUILTIN_WEBSEARCH` | 0 | `1` allows Claude Code's own WebSearch. It cannot work against a local model: Anthropic's servers run its searches, so it returns nothing and the model answers from memory |
| `LOCAL_BACKGROUND_TRAFFIC` | 0 | `1` allows Claude Code's background traffic to Anthropic: telemetry, error reports, update and installation checks, and the plugin marketplace it installs on a first run |
| `LOCAL_FEEDBACK` | 0 | `1` allows `/bug`, `/feedback` and feedback surveys, which send the session's transcript to Anthropic |
| `LOCAL_REMOTE` | 0 | `1` allows mirroring sessions to claude.ai, Remote Control, and messages from your other Claude sessions |
| `LOCAL_BUILTIN_WEBFETCH` | 0 | `1` allows Claude Code's own WebFetch. It fetches on this machine and summarises with the local model; the launcher skips its domain check, which would otherwise ask Anthropic about every domain. Its WebSearch stays off: Anthropic's servers run those searches, so locally it returns nothing and the model answers from memory |
| `LOCAL_CLAUDE_MD` | `~/.local-claude/CLAUDE.md` | Your standing instructions for local sessions, in every project: the local counterpart of `~/.claude/CLAUDE.md`. Loaded only if the file exists; keep it short, it is sent with every session |
| `LOCAL_GLOBAL_CLAUDE_MD` | 0 | `1` also loads your global `~/.claude/CLAUDE.md`, which local sessions skip by default (~8k tokens on the reference machine) |
| `LOCAL_RULES` | built-in | `""` disables the injected operating rules |
| `LOCAL_CLAUDE_BIN` | the pinned Claude Code, else `claude` | Run this Claude Code instead, a path or a command: `LOCAL_CLAUDE_BIN=claude` runs the newest one installed, to check it before `local-claude pin` keeps it (README, Claude Code versions). `local-claude pin <binary>` pins a given one. Per session |
| `ENABLE_TOOL_SEARCH` | `false` | Claude Code's own variable. On, Claude Code hides MCP tools (the web search) and rarely used ones behind a lookup tool, whose answer only Anthropic's API understands: the chat template rejects it, and the session fails with error 500 "Unexpected content part type tool_reference" as soon as the model looks a tool up. Off, every tool is sent in full: about 7k more prompt tokens, processed once per session. Per session |
| `LOCAL_BACKEND` | `llamacpp` | `ollama` if you have one running |

### Safeguards

What the model's commands can reach; the reasons are in [SECURITY.md](SECURITY.md).
All are per session.

| Env | Default | What it does |
|---|---|---|
| `LOCAL_SANDBOX` | `auto` | Shell commands run in Claude Code's sandbox: writes only inside the project and `$TMPDIR`, credential files and agent sockets hidden, denied hosts refused, other hosts asked about. `auto`: on when it can run here (bubblewrap, socat, and on Ubuntu an AppArmor profile; see [SECURITY.md](SECURITY.md#setting-up-the-sandbox)), otherwise off with a notice at each start saying why; `1`: a session will not start without it; `0`: off. A sandbox that is on but fails to start stops the session rather than running commands without it |
| `LOCAL_GUARD` | 1 | `0` turns off the egress guard, the hook that refuses cloud metadata addresses and denied hosts, and asks before uploads, `git push`, `ssh`, keys in requests, disabled certificate checks and namespaces |
| `LOCAL_GUARD_DENY` | `default` | Comma-separated domains, with their subdomains, that the guard and the sandbox refuse outright. `default` is the list in `hooks/egress_guard.py`: Chinese clouds, drives, code hosting, mirrors and model APIs, and `.cn`. `default,example.com` adds to it; a list without `default` replaces it |
| `LOCAL_GUARD_ALLOW` | `default` | Comma-separated domains, with their subdomains, the guard lets commands and web fetches reach without asking: `default` is PyPI, PyTorch, conda, npm, GitHub and Hugging Face. Any other host is asked about, and once you approve it, it stays approved for the session. `default,example.com` adds to the list, `none` empties it (only this machine without asking), `*` lets every host through. The sandbox reaches the same hosts without a prompt |
| `LOCAL_GUARD_APPROVED` | `~/.local-claude/guard-approved` | Where the guard notes the hosts you approved, a file per session with host names only. Under `LOCAL_STORAGE=none`, `$XDG_RUNTIME_DIR/local-claude/guard-approved` (memory, cleared at logout). Empty: nothing noted, so it asks every time |
| `LOCAL_GUARD_LOG` | `~/.local-claude/guard.log` | One line per refused or questioned call: time, decision, tool, host, reason. Never the command. Empty: no log; none under `LOCAL_STORAGE=none` |
| `LOCAL_DENY_SECRETS` | 1 | `0` lets the model read and edit credential files: `~/.ssh`, `~/.netrc`, cloud and Hugging Face tokens, `~/.gnupg`, browser profiles, `~/.claude` (only its login under `LOCAL_STORAGE=shared`), the Brave key, `~/.local-claude/endpoints/` |
| `LOCAL_SECRET_ENV` | 0 | `1` keeps `SSH_AUTH_SOCK`, other agent variables and variables named like a key (`*_TOKEN`, `*_API_KEY`, `*_SECRET*`, `*PASSWORD*`, `*_KEY`, …) in the session. By default they are removed, so commands cannot use your SSH agent or tokens. `ANTHROPIC_*` and `LOCAL_*` stay |
| `LOCAL_ATTEMPTS_DOMAINS` | none | Hosts commands may reach in `attempts`, comma-separated, e.g. `pypi.org,files.pythonhosted.org`. Nobody approves commands there, so they run only in the sandbox, with this as the whole allowlist; `LOCAL_SANDBOX=0` runs `attempts` without it, by explicit choice |

To loosen one part of the sandbox rather than turn it off, set it in a
`settings.json` or a `--settings` of your own: for example
`{"sandbox": {"allowUnsandboxedCommands": true}}` lets the model ask you to run
a command outside it, and `{"sandbox": {"filesystem": {"allowWrite": ["/home/you/.cache/uv"]}}}`
lets commands write to that folder, which must already exist (untested here).

### Rarely touched

| Env | Default | What it does |
|---|---|---|
| `LOCAL_HOST` / `LOCAL_PORT` | `127.0.0.1` / `8080` | Where the server listens. `127.0.0.1` means this machine only; see "From another computer" below. Change the port if something else owns 8080 |
| `LOCAL_WEBUI` | 0 | `1` serves llama.cpp's own chat page at the server's address — a plain chat with the model, without Claude Code's tools. Server option |
| `LOCAL_API_KEY` | none | Require this key on the server. Claude Code and the launcher's own requests send it; the server gets it through its environment, so `ps` does not show it. A session without the right key stops with a message. Server option |
| `LOCAL_BATCH` | the larger of 2048 and the micro-batch | Logical batch size. llama.cpp caps `--ubatch-size` to it, so it must not be smaller |
| `CLAUDE_CODE_MAX_OUTPUT_TOKENS` | 32768 | Room for one reply. Too low truncates a long `Write` into invalid JSON — see [TROUBLESHOOTING](TROUBLESHOOTING.md) |
| `API_TIMEOUT_MS` | 1800000 | 30 minutes. Must exceed the worst-case generation: 32k tokens at ~30 tok/s is ~18 minutes |
| `LOCAL_START_TIMEOUT` | 600 | Seconds to wait for the server to come up; a 22 GB model reads from disk on first load. A server not ready by then is stopped |
| `LOCAL_STOP_TIMEOUT` | 60 | Half-seconds to wait for it to exit before `SIGKILL`. It must release its VRAM before the next one starts |
| `LOCAL_NCMOE_FALLBACK` | model's layer count | Expert split used before `bench --tune` has measured anything |
| `LOCAL_VRAM_MARGIN` | 768 | MiB of VRAM `bench --tune` requires free after its test request; raise it if the server still dies mid-session |
| `LOCAL_SEARCH_LOG_QUERIES` | 0 | `1` makes the search server write queries and URLs to `~/.local-claude/search-mcp.log`; by default it records only which tool ran, and under `LOCAL_STORAGE=none` there is no log unless this is `1` |
| `LOCAL_SEARCH_BACKEND` | what `install.sh` set up | Per session: `lynx` searches and fetches through the `lynx` text browser (`mcp/search_server_lynx.py`), `requests` through Python (`mcp/search_server.py`). Set when running `install.sh`, it also chooses the default |
| `CHROMIUM_BIN` / `CHROMIUM_PROFILE` | `chromium` on `PATH` / a profile of its own: `~/snap/chromium/common/local-claude-search` for the snap, else `~/.local-claude/chromium-search` | The browser the lynx server's `google` and `bing` use, and its profile, never your own browser's: Google's consent and CAPTCHA cookies are kept there, and only they — the rest, history and cache included, is deleted after each search, as it would hold the queries. A folder you name is emptied that way only if it was new or empty when first used. A `CHROMIUM_BIN` that is set is the only browser tried |
| `GOOGLE_MIN_INTERVAL` / `BING_MIN_INTERVAL` | 15 | Seconds between requests sent to that engine, across all sessions. For Google these are searches and opened results alike: logged out, Google gives each result only as its own `/goto` link, which `web_fetch` opens in the search browser, one click at a time, before reading the page with lynx. `GOOGLE_COOLDOWN` / `GOOGLE_MAX_COOLDOWN` (1800 / 7200) and the `BING_` ones: the pause after a bot check (a CAPTCHA, or Google's "checking your request" page), doubling while it persists. Guesses, not measured |
| `LOCAL_SEARCH_CONFIG` | `~/.local-claude/search-mcp.json` | Path to the MCP config `install.sh` generates |
| `LOCAL_LLAMA_ARGS` | — | Extra flags passed straight to `llama-server` |
| `LOCAL_CLAUDE_CONFIG_DIR` | `~/.local-claude/claude` | The separate folder `LOCAL_STORAGE=separate` and `none` use |
| `LOCAL_CLAUDE_PREFIX` / `LOCAL_CLAUDE_STATE` / `MODELS_DIR` | see [INSTALL](INSTALL.md#what-goes-where) | Relocate the install, state or models |

## From another computer

The server listens on `127.0.0.1`, so only this machine can reach it. To use it
from elsewhere — e.g. the chat page — prefer an SSH tunnel: the server stays
local-only, and the connection is encrypted and needs your SSH login.

```bash
LOCAL_WEBUI=1 local-claude start                  # on this machine (stop first if a server runs)
ssh -N -L 8080:127.0.0.1:8080 you@this-machine    # on the other computer; keep it open
# then browse to http://127.0.0.1:8080 on the other computer
```

Listening on the network directly (`LOCAL_HOST=0.0.0.0`) also works, but the
traffic is unencrypted, so set `LOCAL_API_KEY` and enter the key in the chat
page's settings.

## Sizing context

Context competes with expert layers for VRAM, but on a hybrid model it is cheap.
Qwen3.5/3.6-35B-A3B has real attention on only every fourth layer, with 2 KV
heads — about **11 KB per token** at `q8_0`, so a 131k window costs ~1.4 GB. A
conventional model of the same size wants roughly 16× that.

Do not shrink the window to buy expert layers without checking: Claude Code will
not auto-compact below 100k tokens, so a smaller pool means the server rejects a
long session rather than the client shrinking it.

## Backend: CUDA vs Vulkan

`install.sh` picks Vulkan for NVIDIA because llama.cpp ships no Linux CUDA binary
and Vulkan needs nothing installed. A source-built CUDA backend is faster, though.
Measured on the reference machine, same model, same split, same micro-batch, same
9537-token prompt:

| | Vulkan | CUDA |
|---|---|---|
| prefill | 590.7 tok/s | **690.3** |
| decode | 28.5 tok/s | **35.0** |
| VRAM at `--n-cpu-moe 34` | 7420 MiB | 7744 MiB |
| agentic end-to-end | 60 s | **40 s** |

On longer prompts the gap widens: 1143 tok/s prefill on a 14k-token prompt against
761 for Vulkan. CUDA also needs slightly more VRAM for the same split, so re-tune
after switching — and note that the tuned value and the device name are both
cached **per build**, because the same card is `Vulkan1` under one backend and
`CUDA0` under the other.

```bash
./bin/build-cuda.sh --install-nvcc   # add --install-nvcc if you have no compiler
LLAMA_DIR=~/.local/share/local-claude/<build>-cuda local-claude bench --tune
ln -sfn ~/.local/share/local-claude/<build>-cuda ~/.local/share/local-claude/current
```

Getting `nvcc` is the only hard part, and "CUDA is installed" usually does not
mean you have it — see [INSTALL.md](INSTALL.md#platforms).

# Tuning: speed, memory and the server

## In short

The model is split between the graphics card and RAM: attention, the KV cache
and the shared experts on the card, the routed experts in RAM
([MOE-OFFLOAD.md](MOE-OFFLOAD.md) explains why). Two settings decide how fast
that runs, and `local-claude bench --tune` measures both for your machine: how
many expert layers stay in RAM (`--n-cpu-moe`), and how many prompt tokens are
processed at once (`--ubatch-size`). Run it once after installing, and again
after changing the model, its quantisation, the context size, the KV type or
the llama.cpp build. The launcher also pins one thread to each performance core.

On the reference machine (RTX 4060 Laptop with 8 GB, i9-13900HX, 31 GB RAM),
Qwen4-35B-A3B reads prompts at about 870 tokens per second and writes about 32
on a CUDA build of llama.cpp, against about 580 and 27 on the Vulkan build that
`install.sh` sets up ([MODELS.md](MODELS.md#qwen4-35b-a3b)).

| Option | Default | Other choices |
|---|---|---|
| `LOCAL_NCMOE` | the value `bench --tune` measured | a number of expert layers kept in RAM: lower is faster, until VRAM runs out |
| `LOCAL_UBATCH` | the value `bench --tune` measured | prompt tokens processed at once: more reads prompts faster, but needs VRAM |
| `LOCAL_CTX` | 131072 tokens on an 8 GB card | the conversation the server can hold; keep it above 100k |
| `LOCAL_SLOTS` | `2`: background requests run next to the conversation | `1`: one request at a time |
| `LOCAL_HOST` | `127.0.0.1`: only this machine can reach the server | `0.0.0.0` with `LOCAL_API_KEY`, or better an [SSH tunnel](#from-another-computer) |

All of these are server options: they take effect when the server starts, so
run `local-claude stop` first (when no session is using it). The rest of this
page shows the measurements behind each setting, then lists every server option.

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

## Sizing context

Context competes with expert layers for VRAM, but on a hybrid model it is cheap.
Qwen3.5, Qwen3.6 and Qwen4-35B-A3B have real attention on only every fourth
layer, with 2 KV heads — about **11 KB per token** at `q8_0`, so a 131k window costs ~1.4 GB. A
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

## Options

**Speed and memory.** All are server options, except `LOCAL_VRAM_MARGIN`, which
only `bench` reads.

| Option | Default | Other values |
|---|---|---|
| `LOCAL_NCMOE` | the value `bench --tune` stored for this llama.cpp build; before tuning, the model's layer count, which keeps every expert in RAM | a number of expert layers kept in RAM. Lower is faster, until the graphics card runs out of memory |
| `LOCAL_UBATCH` | the tuned value, else one chosen from VRAM by `install.sh` | prompt tokens processed at once. A tuned value that does not fit falls back to 2048; one you set fails instead |
| `LOCAL_BATCH` | the larger of 2048 and the micro-batch | the logical batch size. llama.cpp caps the micro-batch to it, so it must not be smaller |
| `LOCAL_CTX` | from VRAM: 131072 on 8 GB | tokens of conversation the server can hold, shared by the slots. Keep it above 100k: Claude Code does not summarise below that, so a smaller pool means the server rejects a long session ([Sizing context](#sizing-context)) |
| `LOCAL_SLOTS` | `2`: Claude Code's background requests (titles, summaries) get a slot of their own, so they do not push the conversation's cached prompt out; the slots share one pool | `1`: one request at a time. The pool can then never be overrun by a subagent running next to the conversation ([TROUBLESHOOTING.md](TROUBLESHOOTING.md#context-size-has-been-exceeded)), but background requests and subagents wait their turn. Untested with the real model |
| `LOCAL_CACHE_RAM` | `2048` | MiB of RAM for conversations pushed out of the pool, so returning to them is fast. llama.cpp's own default, 8192, would compete with the experts for RAM; `0` turns it off |
| `LOCAL_KV_TYPE` | `q8_0` | `f16`: twice the memory per token for little gain |
| `LOCAL_LOAD_MODE` | unset: the experts are memory-mapped, so the kernel can reclaim that memory | `none`: experts in pinned RAM. Prefill 1155 vs 1070 tok/s here, decode unchanged, but ~17 GB locked while the server runs, so other programs run out of memory instead. Only on a machine that does nothing else |
| `LOCAL_THREADS` | one per performance core | a number. Setting it also turns pinning off ([Threads](#threads--one-per-performance-core-pinned)) |
| `LOCAL_PIN` | `1`: each thread pinned to its own core | `0`: unpinned, slower and less steady under load |
| `LOCAL_DEVICE` | detected, and cached per build; never the integrated graphics | a device name, such as `CUDA0` or `Vulkan1` |
| `LOCAL_NCMOE_FALLBACK` | `99`, meaning every layer | the split used when nothing is tuned and the model's layer count cannot be read |
| `LOCAL_VRAM_MARGIN` | `768` | MiB of VRAM `bench --tune` requires to stay free after its test request; raise it if the server still dies mid-session |
| `LOCAL_LLAMA_ARGS` | none | extra flags passed straight to `llama-server` |
| `LLAMA_DIR` | `~/.local/share/local-claude/current` | the llama.cpp build to run, e.g. a build of your own ([INSTALL.md](INSTALL.md)) |

**Running the server and reaching it.** All are server options, except
`LOCAL_NOTIFY`, which applies to each session.

| Option | Default | Other values |
|---|---|---|
| `LOCAL_HOST` | `127.0.0.1`: only this machine | `0.0.0.0` opens the server to the network, unencrypted; set `LOCAL_API_KEY` then, or better use an SSH tunnel (below) |
| `LOCAL_PORT` | `8080` | another port if something else uses 8080. A server on another port has its own PID, model and log files, so `local-claude stop` with that port stops only it |
| `LOCAL_API_KEY` | none | the server requires this key. Sessions and the launcher send it; the server gets it through its environment, so `ps` does not show it. A session without the right key stops with a message |
| `LOCAL_WEBUI` | `0` | `1`: llama.cpp's own chat page at the server's address, a plain chat without Claude Code's tools |
| `LOCAL_RESTART` | `3` | how many times in 10 minutes a server that crashed after it was up is started again; `0`: never. A crash is a death by a signal the server did not ask for: SIGKILL when the kernel runs out of RAM, SIGABRT on a CUDA error, a segfault. A server stopped on purpose (`local-claude stop`, Ctrl+C, `kill`) stays stopped. After running out of VRAM it restarts with a 2048 micro-batch, unless `LOCAL_UBATCH` is set |
| `LOCAL_NOTIFY` | `1`: sessions show a server crash, when and why, on their status line for 10 minutes, unless the server was started again since or your settings set a status line of their own | `0`: no status line; `local-claude status` still shows the last crash |
| `LOCAL_START_TIMEOUT` | `600` | seconds to wait for the server to come up; a 22 GB model is read from disk on its first load. A server not ready by then is stopped |
| `LOCAL_STOP_TIMEOUT` | `60` | half-seconds to wait for the server to exit before it is killed; it must release its VRAM before the next one starts |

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

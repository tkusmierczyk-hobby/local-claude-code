# Choosing and installing models

## In short

The model must be a Mixture-of-Experts model with few active parameters. Only
the parts every token reads fit on an 8 GB graphics card; the experts stay in
RAM and are read from there, so RAM decides which model you can run:

| Usable RAM | What you can run | Download |
|---|---|---|
| 31 GB+ | Qwen4-35B-A3B, UD-Q4_K_XL (the default) | 24.7 GB, plus an 11.5 GB part read from disk |
| 30 GB | Qwen3.6-35B-A3B, UD-Q4_K_XL | 22.4 GB |
| 24 GB | the same model, UD-Q3_K_XL | 16.9 GB |
| 21 GB | Gemma-4-26B-A4B | 14.3 GB |
| less | small models only, fine for testing the plumbing | 1.3 GB |

`./install.sh` works this out and prints the download command. The launcher
then picks the best model in `~/models` by itself. An optional 0.9 GB vision
projector lets the model read screenshots and images. The model reasons before
it answers ("thinking"), which is slower but gives better answers.

| Option | Default | Other choices | When |
|---|---|---|---|
| `LOCAL_MODEL_FILE` | the best model in `~/models` | a file name or path. A model other than the running one restarts the server | each session |
| `LOCAL_MMPROJ` | the vision projector in `~/models`, if there is one | `0`: text only | server start |
| `LOCAL_THINKING` | `1`: reasoning on | `0`: much faster turns, weaker answers | server start |

The rest of this page covers the survey behind the choice, Qwen4 and its
measurements, quantisation, downloading, vision, switching models, and every
option.

## The budget

| Resource | Reference machine | What lives there |
|---|---|---|
| VRAM | 8 GB (RTX 4060 Laptop) | attention, KV cache, router, shared experts, some expert layers |
| RAM | 31 GB total, ~25 GB usable | routed expert weights (mmapped from the GGUF) |
| Disk | 480 GB free | model files in `~/models` |

Practical ceiling: **about 22–25 GB of weights read from RAM**, and it must be a
**MoE with a small active parameter set**. A dense model of the same file size reads every
weight for every token, so the part that does not fit in VRAM becomes a hard
CPU-memory-bandwidth wall. See [MOE-OFFLOAD.md](MOE-OFFLOAD.md).

Two model properties matter beyond size:

1. **Active parameters** — 3 B active is the sweet spot; it is what makes CPU-side
   expert streaming fast enough.
2. **KV cache shape** — few KV heads, or a hybrid architecture where most layers
   have no KV cache at all. This decides how much context you can afford.

## Survey (September 2026)

| Model | Arch | Active | GGUF (Q4-class) | Verdict |
|---|---|---|---|---|
| **Qwen3.6-35B-A3B** | MoE + Gated DeltaNet hybrid, 40 layers, 256 experts / 8 + 1 shared | 3 B | 22.4 GB (UD-Q4_K_XL) | **chosen** until Qwen4 (below); still the pick below ~31 GB of RAM — SWE-bench Verified 73.4, LiveCodeBench v6 80.4, Terminal-Bench 2.0 51.5; 262k context; only 10 of 40 layers hold KV |
| Qwen3.5-35B-A3B | same family, previous generation | 3 B | 22–24 GB | what the old stack ran; SWE-bench Verified 70.0, Multilingual 60.3 vs 67.2 |
| GLM-4.7-Flash | MoE, 47 layers, 64 experts / 4 + 1 shared | ~3 B | 18.3 GB (Q4_K_M) | rejected: 20 KV heads with no GQA makes the KV cache ~6× costlier per token, which eats the VRAM the expert offload needs |
| Gemma-4-26B-A4B (QAT) | MoE | 4 B | 14.3 GB | viable lighter fallback if 22 GB is too much RAM pressure |
| Qwen3.8-27B | dense | 27 B | ~17 GB | wrong family for this box — dense means no sparse part to evict |
| Qwen3.5-122B-A10B | MoE | 10 B | ~70 GB+ | exceeds RAM |
| Qwen3.8-Flash-Next | MoE | — | 72 GB at IQ1_S | far beyond RAM |
| Ling-3.0-flash | MoE, 512 experts | ~6 B | — | too large, and 32 KV heads |
| Qwen3.5-2B | dense hybrid | 2 B | 1.3 GB | plumbing-test model only |

## Qwen4-35B-A3B

The default since 2026-12-07 (released at the start of December 2026, Apache-2.0). Same shape as
Qwen3.6 where it matters here: 35B parameters, 3B active, 40 layers, 256 experts
with 8 routed + 1 shared. New: sparse attention in the 10 KV layers, 1M context,
a 10M-entry n-gram embedding table (~20B parameters, at layer 2), and a
multi-token-prediction (MTP) layer. The model card publishes no benchmark scores
yet ("being finalized"); its quality has not been measured here either.

It needs llama.cpp **b12969 or newer**. Unsloth's GGUFs come in two parts:

| Part | UD-Q4_K_XL | Where it lives |
|---|---|---|
| `-00001-of-00002` | 24.7 GB | the model; experts read from RAM as with Qwen3.6 |
| `-00002-of-00002` | 11.5 GB | the n-gram table; llama.cpp's default `--lazy-mode auto` reads its rows from disk as needed: ~27 MB of it was in the page cache after a dozen benchmark runs |

The second part is the same file for every quant from Q2 to Q4 (Q5: 15.4 GB, Q6
and up: 21.8 GB), so switching between those quants needs only a new first part.
Other first parts: UD-Q4_K_M 23.7 GB, UD-Q4_K_S 22.7 GB, UD-IQ4_XS 20.5 GB,
UD-Q3_K_XL 19.4 GB, UD-Q5_K_M 27.0 GB (too large here). Only UD-Q4_K_XL was run.

Measured on the reference machine, 2026-12-07: a 9.5k-token prompt, 3 runs per
setup after a discarded warm-up, run to run within ±2%. Higher is better.

| Model, llama.cpp build | Split (`--n-cpu-moe` / `--ubatch-size`) | Prefill tok/s | Decode tok/s |
|---|---|---|---|
| Qwen3.6, b10988 CUDA | 36 / 2048 | 808 | 37.8 |
| Qwen3.6, b13030 CUDA | 36 / 2048 | 914 | 39.3 |
| **Qwen4, b13030 CUDA** | 39 / 2048 | **868** | **32.1** |
| Qwen4, b13030 Vulkan | 39 / 2048 | 577 | 27.4 |

- **Decode is ~18% slower than Qwen3.6 on the same build.** The parts that always
  stay on the GPU take ~1.3 GB more VRAM (6119 vs 4797 MiB with every expert
  layer in RAM), so only one expert layer fits on the card instead of four. At 37
  the server ran out of VRAM mid-request; a 4096 micro-batch would read prompts
  ~30–40% faster but leaves under 400 MiB free.
- **The MTP layer (layer 40) is not loaded**: llama.cpp skips its 566 MiB, so
  `--n-cpu-moe 39` of the 41 layers the file reports leaves one real layer on the
  GPU. Using it for speculative decoding (`--spec-type draft-mtp`) has not been
  tried.
- **Measure one model at a time.** The page cache holds only one of the two
  models, so the first run after a switch reads experts from disk: 213 instead
  of ~650 tok/s. An earlier interleaved comparison overstated the new build's
  gain on Qwen3.6 as +35% for that reason.
- Thinking works as with Qwen3.6: on by default, `LOCAL_THINKING=0` turns it off.
  The template also takes a `reasoning_effort` (off, low, high, xhigh; default
  high), which the launcher does not set.

## Quantisation choice for Qwen3.6-35B-A3B

| Quant | Size | Fit |
|---|---|---|
| UD-Q5_K_M | 26.5 GB | too tight — experts alone would crowd out the page cache |
| **UD-Q4_K_XL** | **22.4 GB** | **chosen** — unsloth "dynamic" quant keeps sensitive tensors at higher precision |
| UD-Q4_K_S | 20.9 GB | a little more headroom, slightly worse |
| UD-IQ4_XS | 17.7 GB | good if you also want a large context and lots of free RAM |
| UD-Q3_K_XL | 16.9 GB | noticeably weaker at code; only if RAM is contested |
| UD-IQ2/IQ1 | 10–12 GB | not worth it for agentic coding |

## Installing a model

```bash
./local-claude pull unsloth/Qwen4-35B-A3B-GGUF \
  UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf \
  c70ce391c1a6bb464837e52c5c5648292cb48b7ab38fb01b2238ed0676b97cb8
./local-claude pull unsloth/Qwen4-35B-A3B-GGUF \
  UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf \
  419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4
```

A file inside a folder of the repo (`UD-Q4_K_XL/...`) is saved directly in
`~/models` under its own name; llama.cpp finds the second part next to the
first. Qwen3.6, for RAM below ~31 GB:

```bash
./local-claude pull unsloth/Qwen3.6-35B-A3B-GGUF Qwen3.6-35B-A3B-UD-Q4_K_XL.gguf \
  707a55a8a4397ecde44de0c499d3e68c1ad1d240d1da65826b4949d1043f4450
```

`bin/fetch-model.sh` (what `pull` runs) is built for a slow link: it restarts curl
with `-C -` until the file is complete, so a suspend, a dropped connection or a
reboot only costs the current chunk. It verifies sha256 before moving the file into
place, and writes progress to `~/models/<file>.log`. Run it detached:

```bash
setsid nohup ./local-claude pull <repo> <file> <sha256> </dev/null >/dev/null 2>&1 &
./local-claude models          # progress of in-flight downloads
```

Downloads are queued, never run in parallel — two concurrent pulls each ran at
half speed and both finished later than they would have back to back:

```bash
setsid nohup bin/pull-after.sh ~/models/small.gguf <repo> <big-file.gguf> <sha256> \
  </dev/null >/dev/null 2>&1 &          # starts when small.gguf lands
setsid nohup bin/auto-tune.sh </dev/null >/dev/null 2>&1 &   # tunes when it finishes
```

A download that is running but averaging far below its instantaneous rate is the
signature of wasted re-transfers — check the log for repeated timeouts quoting the
same `out of <N> bytes` remaining total. `bin/fetch-model.sh` avoids the cause by
never passing curl `--retry`; the comment there says why.

`local-claude models` marks a `.part` file **STALLED** when no fetcher process is
running for it, and prints the command to resume — expect to need that at least
once across a 20 h transfer. Re-running the pull is always safe: a complete `.part`
is verified and renamed, an incomplete one resumes. (One way to earn a STALLED: edit
`bin/fetch-model.sh` while it runs. bash reads scripts by byte offset, so the
running copy dies on the shifted content.)

A 22 GB model is a long download on a slow link — it took ~20 h at 0.3–0.5 MB/s on
the reference machine (Qwen4's two parts, 36 GB, took about 20 minutes on a
better day). Two things are worth checking before you wait it out: a VPN
often halves throughput (that was the limiter here), and a smaller quantisation
from the table above may be the better trade. The transfer is resumable either
way, so starting it and deciding later costs nothing.

## Vision

Qwen4-35B-A3B and Qwen3.6-35B-A3B are multimodal, but the vision tower ships as
a separate **mmproj** file — without it the model is text-only. Claude Code sends
images when you paste a screenshot or `Read` an image file, so it is worth having.

```bash
local-claude pull unsloth/Qwen4-35B-A3B-GGUF mmproj-BF16.gguf \
  db3ccef727493272bd338ca87a3e186caaf5fe442118de1c561f7e07ac15a70e
# Qwen3.6's:
local-claude pull unsloth/Qwen3.6-35B-A3B-GGUF mmproj-F16.gguf \
  8971ee4f331ff0a4c609374f32984b3d4e6dc086c0aa35f1d637fad1829e887f
```

0.90 GB. Once it is in `~/models`, the launcher finds it automatically — there is
nothing to configure, but a server that is already running needs a restart
(`local-claude stop` when no session is open). The startup line ends in
`+vision(mmproj-BF16.gguf)` when it is loaded, and `local-claude status` has a
`vision:` line. Without it, the server rejects every request that holds an
image, so a start without one warns. With several mmproj files present, the
launcher loads the one whose metadata names the model (`general.basename`, else
`general.name`) and never one made for another model; `LOCAL_MMPROJ` overrides
the choice.

Three things worth knowing:

- **The projector runs on the CPU by default here.** It wants ~1 GB of VRAM,
  which is exactly what the expert layers are competing for, and an image is
  encoded once per message rather than per token — so the GPU is the wrong place
  for it on a card this size. `LOCAL_MMPROJ_DEVICE=gpu` overrides that if you
  have headroom.
- **Every image becomes 1024 tokens** of context, and takes ~20–25 s to encode
  on the CPU here. With fewer, the model misread large text in a small image
  (llama.cpp warns about this for Qwen's vision models); with more, a 1080p
  screenshot (~2040 tokens) crashed llama.cpp b10988 with a CUDA illegal memory
  access at `--ubatch-size 2048`, while 1536 still worked. To change it, pass
  `--image-min-tokens` / `--image-max-tokens` in `LOCAL_LLAMA_ARGS`.
- **F16 or BF16, not F32.** They are the same size; F32 doubles the file for
  precision the vision tower does not need. For Qwen4 take BF16: Unsloth names
  both models' F16 projector `mmproj-F16.gguf`, so Qwen4's would land on top of
  Qwen3.6's, and the downloader, seeing a complete file of the same size, could
  skip it.

If you would rather stay text-only, do not download it, and set `LOCAL_MMPROJ=0`
to drop the warning.

## Switching models

The launcher picks the best model in `~/models` automatically, preferring
`Qwen4-35B-A3B*`, then `Qwen3.6-35B-A3B*`, then any `*35B-A3B*`, then any
`*A3B*`, then the newest GGUF. Half-downloaded `.part` files and the later parts
of a model in parts are ignored. To override:

```bash
LOCAL_MODEL_FILE=~/models/Qwen3.5-2B-Q4_K_M.gguf ./local-claude
```

If the server is already running with a different model, the launcher stops and
restarts it. After switching, re-tune the expert split:

```bash
./local-claude bench --tune
```

## Gotcha: ollama blobs are not reusable

An obvious-looking shortcut is to point llama.cpp at the 24 GB GGUF ollama already
downloaded (`~/.ollama/models/blobs/sha256-*`). It does not work, and it is worth
knowing why before you try:

1. **Metadata** — ollama writes `qwen35moe.rope.dimension_sections` with 3 elements;
   llama.cpp reads it into a 4-element array and hard-fails. This part is fixable:
   `bin/patch-gguf.py IN OUT --fix-ollama` rewrites the key (upstream GGUFs carry
   `[11, 11, 10, 0]`) while streaming the tensor data through unchanged.
2. **Tensor layout** — after that fix it still fails on
   `tensor 'blk.0.ssm_dt.bias' not found`. ollama's converter emits a different
   dialect: fused `attn_qkv` where llama.cpp wants separate projections, `ssm_dt`
   without the `.bias` suffix, and a `ssm.v_head_reordered = true` flag meaning the
   V heads are physically permuted. That is a data-layout difference, not a naming
   one, so renaming tensors would silently produce garbage.

Download the GGUF built for llama.cpp (unsloth, bartowski, ggml-org) instead.
`bin/patch-gguf.py` is still useful for inspecting any GGUF: `--show` dumps the
full metadata block.

## Options

| Option | Default | Other values | When |
|---|---|---|---|
| `LOCAL_MODEL_FILE` | the best model in `~/models` ([Switching models](#switching-models)) | a file name in `~/models`, or a path. A model other than the running one restarts the server, which interrupts other sessions using it | each session |
| `LOCAL_MMPROJ` | the one `mmproj*.gguf` in `~/models` whose metadata names the model | a path or a file name in `~/models`. `0`: text only, without the warning that images will fail | server start |
| `LOCAL_MMPROJ_DEVICE` | `cpu` | `gpu`: images are encoded on the graphics card, which costs ~1 GB of the VRAM the experts need | server start |
| Image tokens | 1024 per image | `LOCAL_LLAMA_ARGS="--image-min-tokens N --image-max-tokens N"`. Fewer misread text; more crashed the server ([Vision](#vision)) | server start |
| `LOCAL_THINKING` | `1`: the model reasons before it answers | `0`: passes `enable_thinking: false` to the chat template: much faster turns, weaker answers | server start |
| `LOCAL_TEMPLATE` | a copy of the model's chat template, patched to accept Claude Code's requests, regenerated when the model or the patch changes | `0`: the model's own template, with which Qwen models reject Claude Code's requests. A path: that file, used as it is | server start |
| `LOCAL_BACKEND` | `llamacpp` | `ollama`: the old backend, if you run ollama; `LOCAL_MODEL` then names its model (default `qwen3.5:35b`) | each session |
| `MODELS_DIR` | `~/models` | where models are looked for and downloaded to | each session |

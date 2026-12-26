# Installing

```bash
./install.sh
```

That is the whole thing. It detects your hardware, picks a matching llama.cpp
build, installs it in user space, generates the per-machine configuration, links
the launcher onto your `PATH`, and runs a preflight check. It needs no root and
touches nothing outside your home directory.

## What goes where

| Path | Contents |
|---|---|
| `~/.local/share/local-claude/` | llama.cpp builds, with `current` symlinked to the active one; `claude-code/`, the Claude Code version you pinned ([CLAUDE-CODE.md](CLAUDE-CODE.md#claude-code-versions)); `socatenv/`, if you install socat there for the sandbox ([SECURITY.md](SECURITY.md#setting-up-the-sandbox)) |
| `~/.local-claude/` | state: tuned split, detected device, chat templates, logs, MCP config, `guard-domains.conf` (the egress guard's rules about domains) — `claude/`, where local sessions keep their history and memory, and `CLAUDE.md`, your instructions for local sessions, if you write one |
| `~/models/` | GGUF model files |
| `~/.local/bin/local-claude` | symlink to the launcher in this repo |

The repo itself stays wherever you cloned it; the symlink resolves back to it, so
`git pull` updates the running stack.

## Options

```bash
./install.sh --backend cpu      # force a backend: vulkan | cpu | metal
./install.sh --build b10988     # pin a llama.cpp build instead of the newest
./install.sh --update           # move to the newest llama.cpp release
./install.sh --update --no-switch   # install it beside the build in use, to try first
./install.sh --no-symlink       # don't touch ~/.local/bin
```

To install elsewhere, set these the same way for `install.sh` and the launcher:

| Option | Default | What lives there |
|---|---|---|
| `LOCAL_CLAUDE_PREFIX` | `~/.local/share/local-claude` | llama.cpp builds, `current` pointing at the one in use, the pinned Claude Code |
| `LOCAL_CLAUDE_STATE` | `~/.local-claude` | tuned values, chat templates, logs, the search configuration, the local sessions' folder |
| `MODELS_DIR` | `~/models` | model files |

## Platforms

| Platform | Backend | Status |
|---|---|---|
| Linux x64 + NVIDIA | Vulkan | tested — the reference machine |
| Linux x64, no GPU | CPU | supported; only small models are practical |
| Linux arm64 | CPU | supported, untested |
| macOS arm64 | Metal | installer path exists, never run — unified memory means VRAM sizing differs |

**NVIDIA users:** the installer chooses Vulkan deliberately, because llama.cpp
publishes no Linux CUDA binaries and Vulkan reaches the same matrix cores with
nothing installed. A CUDA build may still be faster — `bin/build-cuda.sh` does it:

```bash
./bin/build-cuda.sh          # builds and installs alongside; switches nothing
```

It needs `nvcc`, and this is the part that surprises people: **having "CUDA
installed" usually is not enough.** The NVIDIA driver gives you `libcuda` and
makes `nvidia-smi` report a CUDA version; PyTorch's pip wheels give you `cudart`
and `cuBLAS` with headers. Neither provides the offline compiler. Check with
`command -v nvcc` — if it is missing, install just the compiler rather than a
whole toolkit:

```bash
./bin/build-cuda.sh --install-nvcc     # fetches a compiler, then builds
```

That installs `cuda-nvcc`, `cuda-cudart-dev`, `cuda-cccl` and `cuda-nvml-dev`
from conda-forge (~185 MB) into an isolated prefix — your base environment is untouched, and
removing `~/.local/share/local-claude/cudaenv` undoes it. It needs `conda` on
your `PATH`; if you have a toolkit elsewhere, pass `--nvcc /path/to/nvcc`.

A compiler fetched by an older version of the script lacks `cuda-nvml-dev`.
Newer llama.cpp needs its `nvml.h` (b13030 does, b10988 did not); the script
says so and gives the command that adds it.

nvcc accepts only host compilers up to a certain version (nvcc 12.8: gcc 14), and
newer distributions ship newer ones (Ubuntu 26.04: gcc 15). The script tries the
system compiler first; if nvcc refuses it, it looks for `g++-14`, `g++-13` or
`~/.local/share/local-claude/gccenv` and uses that for the CUDA code only. To get
one without root:

```bash
conda create -y -p ~/.local/share/local-claude/gccenv -c conda-forge gcc=14 gxx=14
```

or with root, `sudo apt install g++-14`. `CUDAHOSTCXX=/path/to/g++` overrides the
choice. Building *everything* with conda's gcc does not work: it does not find the
system's OpenSSL and `libcuda`, and the link fails.

(The PyPI `nvidia-cuda-nvcc-cu12` wheel is *not* sufficient — it ships `ptxas`
and `libnvvm` for runtime JIT, but not the `nvcc` driver binary.)

The script installs to `<prefix>/<build>-cuda` next to the Vulkan build and tells
you how to benchmark both. Adopt it only if it wins on your hardware:

```bash
ln -sfn ~/.local/share/local-claude/<build>-cuda ~/.local/share/local-claude/current
```

Already have a llama.cpp build of your own? Just point at it:

```bash
LLAMA_DIR=/path/to/llama.cpp/build/bin local-claude
```

## Picking a llama.cpp build

llama.cpp publishes two kinds of release: version tags (`v0.4.1`) that carry no
binaries, and build tags (`b10988`) that do. `releases/latest` returns the former,
so the installer walks recent releases and takes the newest that actually has a
binary for your platform. If you need to pin one, pass `--build`: it is fetched by
its tag however old it is, and needs no network at all if it is already installed.

The stack requires a build new enough to have **`--n-cpu-moe`**; preflight checks
this explicitly and fails loudly if it is missing.

## Verifying

```bash
./test/preflight.sh
```

Checks the binary runs, `--n-cpu-moe` exists, a discrete GPU is visible, RAM and
disk are sufficient, the MCP config was generated, the `claude` CLI is present,
and the port is free. Run it any time something looks wrong.

## Updating

```bash
git pull
./install.sh --update # picks up a newer llama.cpp; keeps your models
```

`--no-switch` installs the new release next to the one in use and leaves
`current` alone; the installer prints how to try it (`LLAMA_DIR=... LOCAL_PORT=8081`)
and how to switch later.

Without `--update` (or `--build`/`--backend`), re-running the installer keeps the
build in use, so a source-built CUDA backend is never swapped for a newer Vulkan
release behind your back.

Old builds are left in place, so rolling back is repointing the symlink:

```bash
ln -sfn ~/.local/share/local-claude/b10941 ~/.local/share/local-claude/current
```

After changing builds, re-run `local-claude bench --tune` — kernels change, and
so does the best expert split.

## Uninstalling

```bash
rm -rf ~/.local/share/local-claude ~/.local-claude ~/.local/bin/local-claude
rm -rf ~/models        # only if you want the model files gone too
```

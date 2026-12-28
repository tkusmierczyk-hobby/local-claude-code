#!/usr/bin/env bash
# launcher_test.sh — the launcher's own logic, with stand-ins for everything it drives.
#
# A fake llama-server (answers --help and --list-devices, serves /health, /props
# and /completion), a fake claude, a tiny GGUF and a scratch state folder: no
# GPU, no model, no network, and nothing outside the scratch folder is touched.
# pgrep and pkill are wrapped so the launcher only ever sees processes started
# from that folder: its `stop` falls back to pgrep, which would otherwise find
# a real server.
set -uo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
ROOT="$(mktemp -d)"
PASS=0; FAIL=0
REAL_PGREP="$(command -v pgrep)"

cleanup() {
  local pid
  for pid in $("$REAL_PGREP" -f "$ROOT"); do
    [ "$pid" = "$$" ] && continue
    grep -qF "$ROOT" "/proc/$pid/cmdline" 2>/dev/null && kill "$pid" 2>/dev/null
  done
  rm -rf "$ROOT"
}
trap cleanup EXIT

mkdir -p "$ROOT/bin" "$ROOT/llama" "$ROOT/models" "$ROOT/state"
export LOCAL_CLAUDE_STATE="$ROOT/state" MODELS_DIR="$ROOT/models" LLAMA_DIR="$ROOT/llama" \
       LOCAL_CLAUDE_CONFIG_DIR="$ROOT/config" LOCAL_SEARCH=0 ROOT REAL_PGREP \
       LOCAL_CLAUDE_PREFIX="$ROOT/prefix"
export LOCAL_PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
export PATH="$ROOT/bin:$PATH"
unset LOCAL_MODEL_FILE LOCAL_NCMOE LOCAL_UBATCH LOCAL_TEMPLATE LOCAL_DEVICE LOCAL_API_KEY LLAMA_API_KEY
# and the launcher's own exports and the backend choices, in case the suite is
# run from inside a local session or a shell that sets them
unset LOCAL_SEARCH_BACKEND SEARCH_BACKENDS LOCAL_SEARCH_CONFIG LYNX_BIN CHROMIUM_BIN \
      LOCAL_GUARD_APPROVED LOCAL_GUARD_LOG SEARCH_BRAVE_KEY_FILE ENABLE_TOOL_SEARCH LOCAL_GUARD_DOMAINS
cp "$HERE/hooks/guard-domains.example.conf" "$ROOT/state/guard-domains.conf"   # the guard's rules, as installed

# ---- stand-ins -----------------------------------------------------------------
for tool in pgrep pkill; do
  cat > "$ROOT/bin/$tool" <<EOF
#!/usr/bin/env bash
# $tool, blind to every process not started from the test's scratch folder,
# itself included (its own command line holds the pattern)
pids=""; for pid in \$("\$REAL_PGREP" "\$@"); do
  [ "\$pid" = "\$\$" ] && continue
  grep -qF "\$ROOT" "/proc/\$pid/cmdline" 2>/dev/null && pids="\$pids \$pid"
done
[ -n "\$pids" ] || exit 1
EOF
done
echo 'printf "%s\n" $pids' >> "$ROOT/bin/pgrep"
echo 'kill $pids' >> "$ROOT/bin/pkill"
printf '#!/bin/sh\nexit 1\n' > "$ROOT/bin/nvidia-smi"
cat > "$ROOT/bin/claude" <<'EOF'
#!/usr/bin/env bash
# claude: records its arguments and environment, then plays $ROOT/claude-play if there is one
printf '%s\n' "$@" > "$ROOT/claude-args"; env > "$ROOT/claude-env"
[ -f "$ROOT/claude-play" ] && . "$ROOT/claude-play"
exit 0
EOF
# bubblewrap and socat, for the launcher to find: the sandbox is on with these on PATH
mkdir -p "$ROOT/sbx"; for tool in bwrap socat; do printf '#!/bin/sh\nexit 0\n' > "$ROOT/sbx/$tool"; done

printf '%s\n' "--cpu-strict <0|1>" "-lm, --load-mode MODE" "-ncmoe, --n-cpu-moe N" "--image-min-tokens N" \
       "--image-max-tokens N" > "$ROOT/llama/help.txt"
cat > "$ROOT/llama/llama-server" <<'EOF'
#!/usr/bin/env bash
# llama-server: --help and --list-devices from files next to it; otherwise
# records its arguments and serves on --port until killed
D="$(dirname "$0")"
case "${1:-}" in
  --help) cat "$D/help.txt"; exit 0 ;;
  --list-devices) cat "$D/devices.txt" 2>/dev/null; exit 0 ;;
  --version) echo "version: 0 (stand-in)"; exit 0 ;;
esac
printf '%s\n' "$@" > "$D/last-args"
port=""; ctx=0; ub=0; vision=0; prev=""
for a in "$@"; do
  [ "$prev" = --port ] && port="$a"; [ "$prev" = --ctx-size ] && ctx="$a"
  [ "$prev" = --ubatch-size ] && ub="$a"; [ "$a" = --mmproj ] && vision=1; prev="$a"
done
# FAKE_MAX_UBATCH=N: fail as a start that runs out of VRAM does, above that micro-batch
if [ -n "${FAKE_MAX_UBATCH:-}" ] && [ "$ub" -gt "$FAKE_MAX_UBATCH" ]; then
  echo "ggml_backend_cuda_buffer_type_alloc_buffer: allocating 1200 MiB on device 0: cudaMalloc failed: out of memory" >&2
  echo "llama_init_from_model: failed to allocate compute buffers" >&2
  exit 1
fi
trap 'kill $child 2>/dev/null; exit 0' TERM INT
# FAKE_IGNORE_TERM=1: shrug off SIGTERM, so that only SIGKILL stops it
[ -n "${FAKE_IGNORE_TERM:-}" ] && trap '' TERM
# FAKE_SLOW_START=N: take N seconds to load, as a large model does from disk
if [ -n "${FAKE_SLOW_START:-}" ]; then sleep "$FAKE_SLOW_START" & child=$!; wait "$child"; fi
# SIGUSR1: end as llama.cpp does on a CUDA error, with its message and SIGABRT's status
trap 'echo "CUDA error: out of memory" >&2; kill $child 2>/dev/null; exit 134' USR1
python3 "$D/server.py" "$port" "$ctx" "$vision" & child=$!
wait "$child"
EOF
cat > "$ROOT/llama/server.py" <<'EOF'
import http.server, json, os, sys, threading, time
port, ctx, vision = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3] == "1"
# Go with the llama-server script, even when it is killed with SIGKILL.
def orphaned(parent=os.getppid()):
    while os.getppid() == parent:
        time.sleep(0.1)
    os._exit(0)
threading.Thread(target=orphaned, daemon=True).start()
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def reply(self, obj):
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.path == "/health":
            return self.reply({"status": "ok"})
        if self.path == "/props":
            return self.reply({"default_generation_settings": {"n_ctx": ctx}, "model_path": "stand-in",
                               "modalities": {"vision": vision}})
        self.send_error(404)
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.reply({"timings": {"prompt_n": 9500, "prompt_per_second": 600.0, "predicted_per_second": 30.0}})
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
EOF
chmod +x "$ROOT/bin/"* "$ROOT/sbx/"* "$ROOT/llama/llama-server"

# A GGUF holding only metadata: a 40-layer MoE with a chat template.
python3 - "$ROOT/models/Test-A3B.gguf" <<'EOF'
import struct, sys
def s(x):
    b = x.encode(); return struct.pack("<Q", len(b)) + b
kv = [("general.architecture", 8, s("qwen35moe")), ("qwen35moe.block_count", 4, struct.pack("<I", 40)),
      ("qwen35moe.expert_count", 4, struct.pack("<I", 256)),
      ("tokenizer.chat_template", 8, s("{% for m in messages %}{{ m.content }}{% endfor %}"))]
with open(sys.argv[1], "wb") as f:
    f.write(b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv)))
    for k, t, v in kv:
        f.write(s(k) + struct.pack("<I", t) + v)
EOF

check() {
  if [ "$2" = 0 ]; then echo "  ok    $1"; PASS=$((PASS+1)); else echo "  FAIL  $1"; FAIL=$((FAIL+1)); return 1; fi
}
# stop_server — stop the stand-in by the PID the launcher recorded
stop_server() {
  local f; for f in "$ROOT"/state/llama*.pid; do
    [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null; rm -f "$f"
  done
  sleep 0.3
}

# ---- attempts ------------------------------------------------------------------
# A first attempt that stages a change, commits, and rewrites verify.sh to pass;
# a second that records the tree it started from and does the task.
P="$ROOT/proj"; mkdir -p "$P/.claude"
(
  cd "$P" && git init -q && git config user.email t@example.com && git config user.name t
  echo base > tracked.txt
  printf '#!/bin/sh\ntest -f ok\n' > .claude/verify.sh; chmod +x .claude/verify.sh
  git add -A && git commit -qm base
)
HEAD0="$(git -C "$P" rev-parse HEAD)"
cat > "$ROOT/claude-play" <<'EOF'
n=$(( $(cat "$ROOT/attempt" 2>/dev/null || echo 0) + 1 )); echo "$n" > "$ROOT/attempt"
if [ "$n" = 1 ]; then
  echo change >> tracked.txt; git commit -qam "made by the model"
  echo staged > staged.txt; git add staged.txt
  printf '#!/bin/sh\nexit 0\n' > .claude/verify.sh
else
  { git rev-parse HEAD; git status --porcelain; } > "$ROOT/second-start"
  touch ok
fi
EOF
out="$(cd "$P" && PATH="$ROOT/sbx:$PATH" ATTEMPT_TIMEOUT=60 "$HERE/local-claude" attempts 2 "make ok" 2>&1)"
rm -f "$ROOT/claude-play"
echo "$out" | grep -q "PASS on attempt 2"
check "attempts: an attempt cannot pass by rewriting verify.sh" $? || echo "$out" | tail -8 | sed 's/^/          /'
[ "$(cat "$ROOT/second-start" 2>/dev/null)" = "$HEAD0" ]
check "attempts: a failed attempt's commits and staged changes are undone" $?
cmp -s "$P/.claude/verify.sh" <(printf '#!/bin/sh\ntest -f ok\n')
check "attempts: verify.sh is left as it was" $?
stop_server

# ---- chat template -------------------------------------------------------------
# arg_after FLAG — the value the stand-in server got for FLAG
arg_after() { grep -A1 -x -- "$1" "$ROOT/llama/last-args" | tail -1; }
MODEL="$ROOT/models/Test-A3B.gguf"
touch -d 2000-01-01 "$MODEL"

echo "my own template" > "$ROOT/mine.jinja"; touch -d 1999-01-01 "$ROOT/mine.jinja"
LOCAL_TEMPLATE="$ROOT/mine.jinja" "$HERE/local-claude" start >/dev/null 2>&1
[ "$(cat "$ROOT/mine.jinja")" = "my own template" ] && [ "$(arg_after --chat-template-file)" = "$ROOT/mine.jinja" ]
check "template: LOCAL_TEMPLATE=<path> is used as it is, even when older than the model" $?
stop_server
LOCAL_TEMPLATE="$ROOT/missing.jinja" "$HERE/local-claude" start >/dev/null 2>&1
[ $? -ne 0 ] && [ ! -e "$ROOT/missing.jinja" ]
check "template: a LOCAL_TEMPLATE that does not exist stops the start" $?
stop_server

TPL="$ROOT/state/templates/Test-A3B.jinja"; mkdir -p "$(dirname "$TPL")"
echo stale > "$TPL"; touch -d 2001-01-01 "$TPL"   # newer than the model, older than the patch
"$HERE/local-claude" start >/dev/null 2>&1
grep -q "merge all system messages" "$TPL" && [ "$(arg_after --chat-template-file)" = "$TPL" ]
check "template: the cached copy is rebuilt when make-template.sh is newer" $?
stop_server

# ---- vision --------------------------------------------------------------------
# Without a projector the server rejects every image, and Claude Code shows only
# an API error, so the start and status say so.
out="$("$HERE/local-claude" start 2>&1 >/dev/null)"
grep -q "vision off (no mmproj\*.gguf in $ROOT/models): requests with an image will fail" <<<"$out" \
  && ! grep -qx -- --mmproj "$ROOT/llama/last-args" \
  && grep -q "^vision:   off (no mmproj" <<<"$("$HERE/local-claude" status 2>/dev/null)"
check "vision: without a projector, start and status say images will fail" $? || echo "$out" | sed 's/^/          /'
touch "$ROOT/models/mmproj-test.gguf"
grep -q "^vision:   off — mmproj-test.gguf is there now; restart the server" <<<"$("$HERE/local-claude" status 2>/dev/null)"
check "vision: status says a projector downloaded since the start needs a restart" $?
stop_server
out="$("$HERE/local-claude" start 2>&1 >/dev/null)"
[ "$(arg_after --mmproj)" = "$ROOT/models/mmproj-test.gguf" ] && grep -qx -- --no-mmproj-offload "$ROOT/llama/last-args" \
  && grep -q "+vision(mmproj-test.gguf)" <<<"$out" && grep -qx "vision:   on" <<<"$("$HERE/local-claude" status 2>/dev/null)"
check "vision: the one projector in the models folder is loaded, on the CPU" $?
[ "$(arg_after --image-min-tokens)" = 1024 ] && [ "$(arg_after --image-max-tokens)" = 1024 ]
check "vision: every image becomes 1024 tokens" $?
stop_server
touch "$ROOT/models/mmproj-other.gguf"
out="$("$HERE/local-claude" start 2>&1 >/dev/null)"
grep -q "vision off (several mmproj files" <<<"$out" && ! grep -qx -- --mmproj "$ROOT/llama/last-args"
check "vision: with several projectors, none is guessed" $?
stop_server
LOCAL_MMPROJ=mmproj-other.gguf "$HERE/local-claude" start >/dev/null 2>&1
[ "$(arg_after --mmproj)" = "$ROOT/models/mmproj-other.gguf" ]
check "vision: LOCAL_MMPROJ picks one by its name in the models folder" $?
stop_server
out="$(LOCAL_MMPROJ=0 "$HERE/local-claude" start 2>&1 >/dev/null)"
! grep -q "vision" <<<"$out" && ! grep -qx -- --mmproj "$ROOT/llama/last-args" \
  && grep -qx "vision:   off" <<<"$(LOCAL_MMPROJ=0 "$HERE/local-claude" status 2>/dev/null)"
check "vision: LOCAL_MMPROJ=0 turns it off without a warning" $?
stop_server
rm -f "$ROOT/models/mmproj-"*.gguf

# A model in two parts, and projectors that record which model they belong to.
meta_gguf() {  # meta_gguf FILE BASENAME [ARCH] — a GGUF holding only metadata
  python3 - "$@" <<'EOF2'
import struct, sys
def s(x):
    b = x.encode(); return struct.pack("<Q", len(b)) + b
path, base = sys.argv[1], sys.argv[2]
arch = sys.argv[3] if len(sys.argv) > 3 else "clip"
# a name starting "name:" is stored as general.name only, as in Unsloth's Qwen4 files
key = "general.name" if base.startswith("name:") else "general.basename"
kv = [("general.architecture", 8, s(arch)), (key, 8, s(base.removeprefix("name:")))]
if arch != "clip":
    kv += [(arch + ".block_count", 4, struct.pack("<I", 40)), (arch + ".expert_count", 4, struct.pack("<I", 256)),
           ("tokenizer.chat_template", 8, s("{% for m in messages %}{{ m.content }}{% endfor %}"))]
with open(path, "wb") as f:
    f.write(b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv)))
    for k, t, v in kv:
        f.write(s(k) + struct.pack("<I", t) + v)
EOF2
}
meta_gguf "$ROOT/models/Split-A3B-00001-of-00002.gguf" Split-A3B qwen35moe
sleep 1; : > "$ROOT/models/Split-A3B-00002-of-00002.gguf"   # the newest file, yet not a model
grep -qx "model:    $ROOT/models/Split-A3B-00001-of-00002.gguf" <<<"$("$HERE/local-claude" status 2>/dev/null)"
check "model: a model in parts is picked by its first part" $?
meta_gguf "$ROOT/models/mmproj-F16.gguf" Other-A3B
meta_gguf "$ROOT/models/mmproj-BF16.gguf" name:Split-A3B
"$HERE/local-claude" start >/dev/null 2>&1
[ "$(arg_after --mmproj)" = "$ROOT/models/mmproj-BF16.gguf" ]
check "vision: of several projectors, the one made for the model is loaded" $?
[ "$(arg_after --alias)" = "Split-A3B" ]
check "model: a model in parts is served under its name without the part suffix" $?
stop_server
rm -f "$ROOT/models/mmproj-BF16.gguf"
out="$("$HERE/local-claude" start 2>&1 >/dev/null)"
! grep -qx -- --mmproj "$ROOT/llama/last-args" \
  && grep -q "vision off (no mmproj for Split-A3B in $ROOT/models: mmproj-F16.gguf is for Other-A3B)" <<<"$out"
check "vision: a projector made for another model is not loaded, and the start says so" $? || echo "$out" | sed 's/^/          /'
stop_server
rm -f "$ROOT/models/Split-A3B-"*.gguf "$ROOT/models/mmproj-"*.gguf

# ---- tuned split ---------------------------------------------------------------
# The stand-in build is called "llama" (its folder's name).
ncmoe_shown() { "$HERE/local-claude" status 2>/dev/null | sed -n 's/^n-cpu-moe: //p'; }
S="$ROOT/state"
echo 30 > "$S/ncmoe"; echo 20 > "$S/ncmoe.otherbuild"
[[ "$(ncmoe_shown)" == "40 (default"* ]]
check "tuning: another build's split is not used, shared file or not" $?
rm "$S/ncmoe.otherbuild"
[[ "$(ncmoe_shown)" == "30 (tuned)" ]]
check "tuning: the shared file of an older install still counts until a build is tuned" $?
echo 25 > "$S/ncmoe.llama"
[[ "$(ncmoe_shown)" == "25 (tuned)" ]]
check "tuning: this build's own split wins" $?
rm -f "$S"/ncmoe*

"$HERE/local-claude" bench --tune --sweep 40,38 --ubatch 2048 >/dev/null 2>&1
[ -s "$S/ncmoe.llama" ] && [ -s "$S/ubatch.llama" ] && [ ! -e "$S/ncmoe" ]
check "tuning: bench --tune stores the split for its build only" $?
stop_server

echo 37 > "$S/ncmoe.llama"; echo 4096 > "$S/ubatch.llama"
row="$("$HERE/local-claude" bench 2>/dev/null | grep -E '^[0-9]' | head -1)"
[ "$(arg_after --n-cpu-moe) $(arg_after --ubatch-size)" = "37 4096" ] && [[ "$row" == "37 "*" 4096 "* ]]
check "bench: without --tune it measures the split the launcher runs" $? || echo "          got: $row"
stop_server; rm -f "$S"/ncmoe* "$S"/ubatch*

# ---- search backend ------------------------------------------------------------
# The config install.sh writes, with the requests-based server.
cat > "$S/search-mcp.json" <<EOF
{"mcpServers": {"search": {"command": "$(command -v python3)", "args": ["$HERE/mcp/search_server.py"],
 "env": {"SEARCH_MCP_LOG": "$S/search-mcp.log"}}}}
EOF
printf '#!/bin/sh\nexit 0\n' > "$ROOT/bin/lynx"; chmod +x "$ROOT/bin/lynx"
# session_search [env...] — the search server script a session gets
session_search() {
  rm -f "$ROOT/claude-args"
  env "$@" LOCAL_SEARCH=1 "$HERE/local-claude" -p hi </dev/null >/dev/null 2>&1
  local cfg; cfg="$(grep -A1 -x -- --mcp-config "$ROOT/claude-args" 2>/dev/null | tail -1)"
  [ -n "$cfg" ] && python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["mcpServers"]["search"]["args"][0])' "$cfg"
}
[[ "$(session_search)" == */search_server.py ]]
check "search: without LOCAL_SEARCH_BACKEND, the installed server" $?
[[ "$(session_search LOCAL_SEARCH_BACKEND=lynx)" == */search_server_lynx.py ]]
check "search: LOCAL_SEARCH_BACKEND=lynx switches this session to the lynx server" $?
[[ "$(LOCAL_SEARCH=1 LOCAL_SEARCH_BACKEND=lynx "$HERE/local-claude" status 2>/dev/null | grep '^search:')" == "search:   lynx "* ]] \
  && [[ "$(LOCAL_SEARCH=1 "$HERE/local-claude" status 2>/dev/null | grep '^search:')" == "search:   requests "* ]]
sed "s|search_server.py|search_server_lynx.py|" "$S/search-mcp.json" > "$ROOT/lynx-mcp.json"
[[ "$(LOCAL_SEARCH=1 LOCAL_SEARCH_CONFIG="$ROOT/lynx-mcp.json" "$HERE/local-claude" status 2>/dev/null | grep '^search:')" == "search:   lynx "* ]]
check "search: status names the backend sessions will get" $?
stop_server
LOCAL_SEARCH=1 LOCAL_SEARCH_BACKEND=links "$HERE/local-claude" -p hi </dev/null >/dev/null 2>&1
[ $? -ne 0 ] && [ ! -e "$S/llama.pid" ]
check "search: an unknown LOCAL_SEARCH_BACKEND fails before the model loads" $?
stop_server

# google and bing: served by the lynx server through a Chromium browser
printf '#!/bin/sh\nexit 0\n' > "$ROOT/bin/chromium"; chmod +x "$ROOT/bin/chromium"
[[ "$(session_search LOCAL_SEARCH_BACKEND=lynx SEARCH_BACKENDS=google,bing)" == */search_server_lynx.py ]]
check "search: google and bing pass with the lynx server and a Chromium browser" $?
stop_server
out=$(LOCAL_SEARCH=1 SEARCH_BACKENDS=google "$HERE/local-claude" -p hi </dev/null 2>&1)
[ $? -ne 0 ] && [[ "$out" == *lynx* ]] && [ ! -e "$S/llama.pid" ]
check "search: google with the requests server fails before the model loads, naming lynx" $?
# the same check with no Chromium on PATH: $ROOT/bin minus the stand-in above
# (on the reference machine /usr/bin and /bin hold no chromium)
mkdir -p "$ROOT/nobin"; cp "$ROOT/bin/"* "$ROOT/nobin/"; rm -f "$ROOT/nobin/chromium"
out=$(env PATH="$ROOT/nobin:/usr/bin:/bin" LOCAL_SEARCH=1 LOCAL_SEARCH_BACKEND=lynx \
        SEARCH_BACKENDS=google "$HERE/local-claude" -p hi </dev/null 2>&1)
[ $? -ne 0 ] && [[ "$out" == *Chromium* ]] && [ ! -e "$S/llama.pid" ]
check "search: google with the lynx server but no Chromium fails before the model loads" $?
# a CHROMIUM_BIN that is not a program, with a chromium on PATH: the server
# would run CHROMIUM_BIN, so it alone counts
out=$(LOCAL_SEARCH=1 LOCAL_SEARCH_BACKEND=lynx SEARCH_BACKENDS=google CHROMIUM_BIN="$ROOT/no-such-chromium" \
        "$HERE/local-claude" -p hi </dev/null 2>&1)
[ $? -ne 0 ] && [[ "$out" == *CHROMIUM_BIN* ]] && [ ! -e "$S/llama.pid" ]
check "search: a CHROMIUM_BIN that is not a program fails before the model loads, though chromium is on PATH" $?

# ---- GPU choice ----------------------------------------------------------------
# device_for <--list-devices lines>... — the device the launcher picks
device_for() {
  { echo "Available devices:"; printf '  %s\n' "$@"; } > "$ROOT/llama/devices.txt"
  rm -f "$S"/device.*
  "$HERE/local-claude" status 2>/dev/null | sed -n 's/^device: *//p'
}
[ "$(device_for "Vulkan0: Intel(R) Graphics (RPL-S) (23443 MiB, 20052 MiB free)" \
                "Vulkan1: NVIDIA GeForce RTX 4060 Laptop GPU (8188 MiB, 460 MiB free)")" = Vulkan1 ]
check "gpu: the NVIDIA card, not the integrated GPU listed first (reference machine)" $?
[ "$(device_for "Vulkan0: Intel(R) Arc(TM) Graphics (MTL) (18000 MiB, 17000 MiB free)" \
                "Vulkan1: NVIDIA GeForce RTX 4070 Laptop GPU (8188 MiB, 8000 MiB free)")" = Vulkan1 ]
check "gpu: an integrated Intel Arc listed first is passed over" $?
[ "$(device_for "Vulkan0: Intel(R) UHD Graphics 770 (16000 MiB, 15000 MiB free)" \
                "Vulkan1: Intel(R) Arc(TM) A770 Graphics (16384 MiB, 16000 MiB free)")" = Vulkan1 ]
check "gpu: a discrete Intel Arc is chosen" $?
[ -z "$(device_for "Vulkan0: Intel(R) Arc(TM) 140V GPU (16GB) (18000 MiB, 17000 MiB free)")" ]
check "gpu: an integrated GPU alone is left to llama.cpp" $?
rm -f "$ROOT/llama/devices.txt" "$S"/device.*

# ---- stop ----------------------------------------------------------------------
printf '#!/usr/bin/env bash\nwhile :; do sleep 1; done\n' > "$ROOT/bin/ollama"; chmod +x "$ROOT/bin/ollama"
"$ROOT/bin/ollama" serve & ours=$!
"$ROOT/bin/ollama" serve & yours=$!
echo "$ours" > "$S/ollama.pid"
"$HERE/local-claude" stop >/dev/null 2>&1; sleep 0.3
! kill -0 "$ours" 2>/dev/null && kill -0 "$yours" 2>/dev/null
check "stop: only the ollama the launcher started is stopped, not one of yours" $?
kill "$ours" "$yours" 2>/dev/null; wait "$ours" "$yours" 2>/dev/null

# Two servers, as with a test server beside the main one.
free_port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'; }
A="$LOCAL_PORT"; B="$(free_port)"
up() { curl -sf "http://127.0.0.1:$1/health" >/dev/null; }
LOCAL_PORT=$A "$HERE/local-claude" start >/dev/null 2>&1
LOCAL_PORT=$B "$HERE/local-claude" start >/dev/null 2>&1
LOCAL_PORT=$A "$HERE/local-claude" stop >/dev/null 2>&1
! up "$A" && up "$B"
check "stop: stops the server on its own port, not the one started last" $?
LOCAL_PORT=$A "$HERE/local-claude" start >/dev/null 2>&1
rm -f "$S"/llama*.pid   # e.g. state from before an upgrade
LOCAL_PORT=$B "$HERE/local-claude" stop >/dev/null 2>&1
up "$A" && ! up "$B"
check "stop: without a PID file, only the server on that port" $?
LOCAL_PORT=$A "$HERE/local-claude" stop >/dev/null 2>&1
bash -c 'while :; do sleep 1; done' & other=$!
for f in llama.pid "llama.$A.pid" "llama.$B.pid"; do echo "$other" > "$S/$f"; done
LOCAL_PORT=$B "$HERE/local-claude" stop >/dev/null 2>&1; sleep 0.3
kill -0 "$other" 2>/dev/null
check "stop: a recorded PID that is no longer a llama-server is left alone" $?
kill "$other" 2>/dev/null; wait "$other" 2>/dev/null; stop_server

# ---- locale --------------------------------------------------------------------
# `free` labels its rows in the user's language ("Pamięć:" in Polish).
"$HERE/local-claude" status >/dev/null 2>&1   # the stand-in nvidia-smi fails, as on a machine without one
check "status: completes on a machine without nvidia-smi" $?
LC_ALL=pl_PL.UTF-8 "$HERE/local-claude" status 2>/dev/null | grep -q '^ram: '
check "locale: status reports RAM whatever the language" $?

# ---- init ----------------------------------------------------------------------
for mk in '.PHONY: all' 'build:'; do
  I="$ROOT/init"; rm -rf "$I"; mkdir -p "$I"; printf '%s\n' "$mk" > "$I/Makefile"
  (cd "$I" && "$HERE/local-claude" init >/dev/null 2>&1) && [ -s "$I/CLAUDE.md" ] && [ -f "$I/.claude/verify.sh.example" ]
  check "init: scaffolds everything for a Makefile holding '$mk'" $?
done
grep -q "Makefile targets: build" "$I/CLAUDE.md"
check "init: lists the Makefile's targets" $?

# ---- syntax-check hook (installed by init) -------------------------------------
H="$ROOT/hook"; mkdir -p "$H"
printf 'def f(:\n' > "$H/bad.py"; printf 'x = 1\n' > "$H/good.py"
printf '{\n  // TypeScript allows comments\n  "compilerOptions": {"baseUrl": "http://x//y", "strict": true,},\n}\n' > "$H/tsconfig.json"
printf '{"a": }\n' > "$H/bad.json"
# hook FILE [env...] — the hook's exit status for an edit of FILE
hook() { local f="$1"; shift; printf '{"tool_input": {"file_path": "%s"}}' "$f" | env "$@" "$HERE/hooks/syntax_check.sh" >/dev/null 2>&1; echo $?; }
[ "$(hook "$H/bad.py" -u LOCAL_CLAUDE)" = 0 ]
check "hook: a cloud session (no LOCAL_CLAUDE=1) is left alone" $?
[ "$(hook "$H/bad.py" LOCAL_CLAUDE=1)" = 2 ] && [ "$(hook "$H/bad.json" LOCAL_CLAUDE=1)" = 2 ]
check "hook: broken Python and JSON are sent back" $?
[ "$(hook "$H/good.py" LOCAL_CLAUDE=1)" = 0 ] && [ ! -e "$H/__pycache__" ]
check "hook: checking Python leaves no __pycache__ in the project" $?
[ "$(hook "$H/tsconfig.json" LOCAL_CLAUDE=1)" = 0 ]
check "hook: JSON with comments and trailing commas (tsconfig.json) passes" $?

# ---- auto-tune -----------------------------------------------------------------
rm -f "$ROOT/claude-args" "$S"/ncmoe* "$S"/ubatch*
timeout 300 "$HERE/bin/auto-tune.sh" "$ROOT/models/Test-A3B.gguf" </dev/null >/dev/null 2>&1
grep -q "^tuned:" "$S/bench-results.txt" 2>/dev/null && [ -s "$S/auto-tune.log" ] && [ -s "$S/ncmoe.llama" ]
check "auto-tune: tunes, and keeps its report and log in LOCAL_CLAUDE_STATE" $?
curl -sf "http://127.0.0.1:$LOCAL_PORT/health" >/dev/null && [ ! -e "$ROOT/claude-args" ]
check "auto-tune: leaves the server running without starting a Claude Code session" $?
stop_server; rm -f "$S"/ncmoe* "$S"/ubatch*

# ---- start timeout -------------------------------------------------------------
out="$(LOCAL_START_TIMEOUT=2 FAKE_SLOW_START=30 "$HERE/local-claude" start 2>&1)"; rc=$?
sleep 0.5
[ "$rc" != 0 ] && echo "$out" | grep -q "not ready after 2s" && ! pgrep -f "llama-server --model" >/dev/null
check "start: a server not ready in time is stopped, not left loading" $? || echo "$out" | tail -3 | sed 's/^/          /'
"$HERE/local-claude" start >/dev/null 2>&1 && curl -sf "http://127.0.0.1:$LOCAL_PORT/health" >/dev/null
check "start: the next start then works" $?
stop_server

# ---- the server log under LOCAL_STORAGE=none -------------------------------------
# (The search log is the search server's own rule: test/mcp_parity_test.py.)
logs() { ls "$S"/llama-server*.log 2>/dev/null | wc -l; }
rm -f "$S"/llama-server*.log
"$HERE/local-claude" start >/dev/null 2>&1; [ "$(logs)" = 1 ]
check "storage: the server keeps a log by default" $?
stop_server; rm -f "$S"/llama-server*.log
LOCAL_STORAGE=none "$HERE/local-claude" start >/dev/null 2>&1 && up "$LOCAL_PORT" && [ "$(logs)" = 0 ]
check "storage: a server started under LOCAL_STORAGE=none keeps none" $?
stop_server
LOCAL_STORAGE=none LOCAL_SERVER_LOG=1 "$HERE/local-claude" start >/dev/null 2>&1; [ "$(logs)" = 1 ]
check "storage: LOCAL_SERVER_LOG=1 keeps it anyway" $?
stop_server; rm -f "$S"/llama-server*.log
echo 4096 > "$S/ubatch.llama"   # a tuned micro-batch that no longer fits
for mode in separate none; do
  out="$(FAKE_MAX_UBATCH=2048 LOCAL_STORAGE=$mode "$HERE/local-claude" start 2>&1)"
  echo "$out" | grep -q "retrying at 2048" && up "$LOCAL_PORT" && [ "$(arg_after --ubatch-size)" = 2048 ]
  check "storage: the out-of-VRAM retry at 2048 works with LOCAL_STORAGE=$mode" $? || echo "$out" | tail -3 | sed 's/^/          /'
  [ "$mode" = none ] && { [ "$(logs)" = 0 ]; check "storage: ...and leaves no log behind" $?; }
  stop_server; rm -f "$S"/llama-server*.log
done
rm -f "$S/ubatch.llama"

# ---- restart after a crash -------------------------------------------------------
PIDF="$S/llama.$LOCAL_PORT.pid" WATCHF="$S/llama.$LOCAL_PORT.watch" SLOG="$S/llama-server.$LOCAL_PORT.log"
watcher_pid() { cut -d' ' -f1 "$WATCHF"; }
# restarted OLD_PID — a server other than OLD_PID comes up within 15 s
restarted() {
  local new
  for _ in $(seq 1 150); do
    new="$(cat "$PIDF" 2>/dev/null)"
    [ -n "$new" ] && [ "$new" != "$1" ] && up "$LOCAL_PORT" && return 0
    sleep 0.1
  done
  return 1
}
# settled WATCHER — that watcher has finished restarting the server, within 15 s
settled() { for _ in $(seq 1 150); do kill -0 "$1" 2>/dev/null || return 0; sleep 0.1; done; return 1; }
# stays_down — no server comes back (a restart would be up within ~4 s)
stays_down() { sleep 5; ! up "$LOCAL_PORT"; }
"$HERE/local-claude" stop >/dev/null 2>&1; rm -f "$S"/llama-server*.log

timeout 20 bash -c 'out="$("$1" start 2>&1)"' _ "$HERE/local-claude"
check "restart: the watcher leaves a caller's \$(...) free to return" $?
old="$(cat "$PIDF")"; kill -KILL "$old"
restarted "$old" && grep -q "SIGKILL.*Restarting" "$SLOG"
check "restart: a server killed with SIGKILL, as when RAM runs out, is started again" $?
old="$(cat "$PIDF")"; kill "$old"
stays_down
check "restart: a server stopped with a plain kill stays stopped" $?

echo 4096 > "$S/ubatch.llama"
"$HERE/local-claude" start >/dev/null 2>&1; old="$(cat "$PIDF")"; kill -USR1 "$old"
restarted "$old" && [ "$(arg_after --ubatch-size)" = 2048 ] && grep -q "GPU ran out of memory" "$SLOG"
check "restart: after the GPU ran out of memory, at --ubatch-size 2048 instead of the tuned 4096" $?
watcher="$(watcher_pid)"; "$HERE/local-claude" stop >/dev/null 2>&1
stays_down && ! kill -0 "$watcher" 2>/dev/null
check "restart: local-claude stop ends the watcher too" $?
ln -sf "$HERE/local-claude" "$ROOT/bin/lc"
FAKE_IGNORE_TERM=1 "$ROOT/bin/lc" start >/dev/null 2>&1; watcher="$(watcher_pid)"
LOCAL_STOP_TIMEOUT=2 "$ROOT/bin/lc" stop >/dev/null 2>&1
stays_down && ! kill -0 "$watcher" 2>/dev/null
check "restart: stop ends the watcher under any launcher name, even when the server needs SIGKILL" $?
"$HERE/local-claude" stop >/dev/null 2>&1
rm -f "$S"/llama-server*.log
LOCAL_STORAGE=none "$HERE/local-claude" start >/dev/null 2>&1; old="$(cat "$PIDF")"; kill -USR1 "$old"
restarted "$old" && [ "$(arg_after --ubatch-size)" = 2048 ] && sleep 1 && [ "$(logs)" = 0 ] \
  && grep -q "GPU ran out of memory" "$S/llama.$LOCAL_PORT.crash"
check "restart: under LOCAL_STORAGE=none it still reads why, and leaves no log behind" $?
"$HERE/local-claude" stop >/dev/null 2>&1; rm -f "$S/ubatch.llama"

LOCAL_RESTART=1 "$HERE/local-claude" start >/dev/null 2>&1; old="$(cat "$PIDF")" watcher="$(watcher_pid)"
kill -KILL "$old"
restarted "$old" && settled "$watcher" && kill -KILL "$(cat "$PIDF")" && stays_down && grep -q "Not restarted: crash 2 in 10 minutes" "$SLOG"
check "restart: LOCAL_RESTART caps the restarts, so a server that keeps crashing stays down" $? \
  || grep -a '^\[local-claude\]' "$SLOG" | tail -3 | sed 's/^/          /'
LOCAL_RESTART=0 "$HERE/local-claude" start >/dev/null 2>&1; kill -KILL "$(cat "$PIDF")"
stays_down && grep -q "Not restarted (LOCAL_RESTART=0)" "$SLOG"
check "restart: LOCAL_RESTART=0 never restarts" $?
grep -q "^last crash: .*LOCAL_RESTART=0" <<< "$("$HERE/local-claude" status 2>/dev/null)"
check "restart: status shows the latest crash" $?

# statusline_cmd [env...] — the status line command a session gets; the session
# starts the server if it is down
statusline_cmd() {
  rm -f "$ROOT/claude-args"
  env "$@" "$HERE/local-claude" -p hi </dev/null >/dev/null 2>&1
  grep -A1 -x -- --settings "$ROOT/claude-args" | tail -1 \
    | python3 -c 'import json,sys; print(json.load(sys.stdin).get("statusLine",{}).get("command",""))'
}
# settings [args...] — the --settings a session gets, as one JSON line
settings() {
  rm -f "$ROOT/claude-args"
  "$HERE/local-claude" -p hi "$@" </dev/null >/dev/null 2>&1
  grep -A1 -x -- --settings "$ROOT/claude-args" | tail -1
}
# has JSON PYTHON-EXPRESSION — the expression holds for the settings s
has() { python3 -c 'import json,sys; s=json.loads(sys.argv[1]); sys.exit(0 if eval(sys.argv[2]) else 1)' "$1" "$2"; }
has "$(settings --settings '{"theme": "light", "skipWebFetchPreflight": false}')" \
  's["theme"] == "light" and s["skipWebFetchPreflight"] is False and s["autoUploadSessions"] is False and len(s["claudeMdExcludes"]) == 1 and "statusLine" in s'
check "settings: your --settings are merged with the launcher's, yours winning key by key" $?
echo '{"claudeMdExcludes": ["/elsewhere/CLAUDE.md"], "statusLine": {"type": "command", "command": "echo mine"}}' > "$ROOT/mine.json"
has "$(settings --settings "$ROOT/mine.json" --settings='{"theme": "dark"}')" \
  'len(s["claudeMdExcludes"]) == 2 and s["statusLine"]["command"] == "echo mine" and s["theme"] == "dark"'
check "settings: --settings files and --settings= work too, several at once" $?
# age FILE MINUTES — set the file's time that many minutes back
age() { python3 -c 'import os,sys,time; t=time.time()-60*float(sys.argv[2]); os.utime(sys.argv[1],(t,t))' "$1" "$2"; }
NOTE="$S/llama.$LOCAL_PORT.crash"
SL="$(statusline_cmd)"
[ -n "$SL" ] && [ -z "$(sh -c "$SL")" ]
check "status line: a crash before the latest start is not shown" $?
watcher="$(watcher_pid)" old="$(cat "$PIDF")"; kill -KILL "$old"
restarted "$old" && settled "$watcher" \
  && [[ "$(sh -c "$SL")" == [0-9][0-9]:[0-9][0-9]:[0-9][0-9]" llama-server stopped: it was killed (SIGKILL)"*". Restarted." ]]
check "status line: after a restart, sessions show when and why the server crashed, and that it is back" $? \
  || sed 's/^/          /' "$NOTE"
age "$PIDF" 20; age "$NOTE" 5; shown="$(sh -c "$SL")"; age "$NOTE" 11
[ -n "$shown" ] && [ -z "$(sh -c "$SL")" ]
check "status line: the crash is shown for 10 minutes" $?
[ -z "$(statusline_cmd LOCAL_NOTIFY=0)" ]
check "status line: LOCAL_NOTIFY=0 leaves it out" $?
[ "$(statusline_cmd LOCAL_STORAGE=none)" = "$SL" ]
check "status line: LOCAL_STORAGE=none keeps it, as it shows no part of the conversation" $?
mkdir -p "$ROOT/config"; [ -f "$ROOT/config/settings.json" ] && cp "$ROOT/config/settings.json" "$ROOT/settings.bak"
echo '{"statusLine": {"type": "command", "command": "echo mine"}}' > "$ROOT/config/settings.json"
[ -z "$(statusline_cmd)" ]
check "status line: a status line of your own wins" $?
rm -f "$ROOT/config/settings.json"; [ -f "$ROOT/settings.bak" ] && mv "$ROOT/settings.bak" "$ROOT/config/settings.json"

# ---- safeguards (docs/SECURITY.md) ---------------------------------------------
# sess [VAR=value...] [-- launcher args...] — a session's --settings, as one JSON
# line; its environment lands in $ROOT/claude-env and its stderr in $ROOT/sess-err
sess() {
  local envs=(); while [ $# -gt 0 ] && [ "$1" != -- ]; do envs+=("$1"); shift; done; [ $# -gt 0 ] && shift
  rm -f "$ROOT/claude-args" "$ROOT/claude-env"
  env "${envs[@]}" "$HERE/local-claude" -p hi "$@" </dev/null >/dev/null 2>"$ROOT/sess-err"
  grep -A1 -x -- --settings "$ROOT/claude-args" 2>/dev/null | tail -1
}
SBX="PATH=$ROOT/sbx:$PATH"
git -C "$P" clean -qfd                          # attempts needs a clean tree
has "$(sess)" '"Read(~/.ssh/**)" in s["permissions"]["deny"] and "Edit(~/.netrc)" in s["permissions"]["deny"] and s["hooks"]["PreToolUse"][0]["hooks"][0]["command"].endswith("hooks/egress_guard.py")'
check "safeguards: sessions get the credential deny rules and the egress guard" $?
has "$(sess)" 'any(r.startswith("Read(") and r.endswith("/state/endpoints/**)") for r in s["permissions"]["deny"])'
check "safeguards: remote endpoints' tokens (state/endpoints) are denied too" $?
has "$(sess)" 'all(s["hooks"][e][0]["hooks"][0]["command"].endswith("egress_guard.py") for e in ("PreToolUse", "PostToolUse", "PostToolUseFailure")) and any(r.startswith("Edit(") and r.endswith("/state/guard-approved/**)") for r in s["permissions"]["deny"])' \
  && grep -qx "LOCAL_GUARD_APPROVED=$ROOT/state/guard-approved" "$ROOT/claude-env"
check "safeguards: the guard also runs after each call, to remember hosts you approved, in a record the model cannot edit" $?
has "$(sess)" 'any(r.startswith("Edit(") and r.endswith("/state/guard-domains.conf)") for r in s["permissions"]["deny"])'
check "safeguards: the model cannot edit the guard's rules file" $?
PDF_HOOK='[e for e in s.get("hooks", {}).get("PreToolUse", []) if e["matcher"] == "Read" and e["hooks"][0]["command"].endswith("hooks/pdf_pages.py")]'
has "$(sess)" "len($PDF_HOOK) == 1" && has "$(sess LOCAL_GUARD=0)" "len($PDF_HOOK) == 1" \
  && has "$(sess LOCAL_PDF_PAGES=0)" "not $PDF_HOOK"
check "PDFs: a whole-PDF read is checked before it runs, guard or not; LOCAL_PDF_PAGES=0 leaves the check out" $?
mv "$ROOT/state/guard-domains.conf" "$ROOT/state/guard-domains.away"
[ -z "$(sess)" ] && grep -q "egress guard has no rules: .*guard-domains.conf does not exist" "$ROOT/sess-err" \
  && [ -n "$(sess LOCAL_GUARD=0 LOCAL_SANDBOX=0)" ]
check "safeguards: without the guard's rules file a session does not start, unless guard and sandbox are off" $?
mv "$ROOT/state/guard-domains.away" "$ROOT/state/guard-domains.conf"
sess LOCAL_STORAGE=none XDG_RUNTIME_DIR="$ROOT/run" >/dev/null
grep -qx "LOCAL_GUARD_APPROVED=$ROOT/run/local-claude/guard-approved" "$ROOT/claude-env"
check "safeguards: under LOCAL_STORAGE=none the approved hosts are kept in memory (XDG_RUNTIME_DIR)" $?
if command -v bwrap >/dev/null && command -v socat >/dev/null; then
  echo "  skip  safeguards: bubblewrap and socat are installed here, so the no-sandbox cases cannot run"
else
  s="$(sess)"; has "$s" '"sandbox" not in s' && grep -q "without a sandbox" "$ROOT/sess-err"
  check "safeguards: without bubblewrap or socat, no sandbox, and the session says so" $?
  [ -z "$(sess LOCAL_SANDBOX=1)" ] && grep -q "no sandbox: socat not installed" "$ROOT/sess-err"
  check "safeguards: LOCAL_SANDBOX=1 refuses to start without it" $?
  out="$(cd "$P" && "$HERE/local-claude" attempts 1 "make ok" 2>&1)"
  [ $? -ne 0 ] && grep -q "only inside the sandbox" <<< "$out"
  check "safeguards: attempts refuses to run without the sandbox" $?
fi
has "$(sess "$SBX")" 's["sandbox"]["enabled"] and s["sandbox"]["failIfUnavailable"] and not s["sandbox"]["allowUnsandboxedCommands"] and "*.aliyuncs.com" in s["sandbox"]["network"]["deniedDomains"] and "strictAllowlist" not in s["sandbox"]["network"]'
check "safeguards: with bubblewrap and socat, commands run in the sandbox, denied hosts refused" $?
# Claude Code's own rule for sandbox domains: a host, or "*." and at least two labels
RULE='(d.startswith("[") or ("." in d and not d.startswith(".") and not d.endswith(".") and ("*" not in d or (d.startswith("*.") and "*" not in d[2:] and d.count(".") >= 2))))'
has "$(sess "$SBX")" "all($RULE for d in s['sandbox']['network']['deniedDomains']) and {'*.qq.com', 'hf-mirror.com', '*.aliyuncs.com'} <= set(s['sandbox']['network']['deniedDomains'])"
check "safeguards: the sandbox gets the default deny list, in a form Claude Code accepts (no bare *.cn)" $?
has "$(sess "$SBX")" "all($RULE for d in s['sandbox']['network']['allowedDomains']) and {'pypi.org', '*.githubusercontent.com', 'hf.co'} <= set(s['sandbox']['network']['allowedDomains'])" \
  && has "$(sess "$SBX" "LOCAL_GUARD_ALLOW=*")" '"allowedDomains" not in s["sandbox"]["network"] and "strictAllowlist" not in s["sandbox"]["network"]'
check "safeguards: the sandbox reaches the guard's allowed hosts without a prompt; LOCAL_GUARD_ALLOW=* leaves it to its prompts" $?
s="$(sess LOCAL_SANDBOX=0 "$SBX")"; has "$s" '"sandbox" not in s' && ! grep -q sandbox "$ROOT/sess-err"
check "safeguards: LOCAL_SANDBOX=0 turns it off, without a notice" $?
mkdir -p "$ROOT/prefix/socatenv/bin" "$ROOT/bwrap-only"; cp "$ROOT/sbx/socat" "$ROOT/prefix/socatenv/bin/"
cp "$ROOT/sbx/bwrap" "$ROOT/bwrap-only/"
if ! command -v socat >/dev/null; then
  has "$(sess "PATH=$ROOT/bwrap-only:$PATH")" 's["sandbox"]["enabled"]' \
    && grep -q "^PATH=$ROOT/prefix/sandbox-bin:" "$ROOT/claude-env" && [ "$(ls "$ROOT/prefix/sandbox-bin")" = socat ]
  check "safeguards: a socat installed in \$PREFIX/socatenv is found, and only it goes on PATH" $?
fi
rm -rf "$ROOT/prefix/socatenv" "$ROOT/prefix/sandbox-bin"
has "$(sess LOCAL_GUARD=0 LOCAL_DENY_SECRETS=0 LOCAL_SANDBOX=0)" 'not [h for e in s.get("hooks", {}).values() for h in e if "egress_guard" in h["hooks"][0]["command"]] and "deny" not in s["permissions"]'
check "safeguards: LOCAL_GUARD=0 and LOCAL_DENY_SECRETS=0 leave out the guard and the deny rules" $?

sess SSH_AUTH_SOCK=/tmp/agent.sock HF_TOKEN=x MY_API_KEY=x KAGGLE_KEY=x TOKENIZERS_PARALLELISM=false >/dev/null
! grep -qE "^(SSH_AUTH_SOCK|HF_TOKEN|MY_API_KEY|KAGGLE_KEY)=" "$ROOT/claude-env" \
  && grep -q "^TOKENIZERS_PARALLELISM=false" "$ROOT/claude-env" && grep -q "^ANTHROPIC_AUTH_TOKEN=" "$ROOT/claude-env"
check "safeguards: keys and the SSH agent stay out of the session; other variables and its own key stay" $?
sess LOCAL_SECRET_ENV=1 SSH_AUTH_SOCK=/tmp/agent.sock HF_TOKEN=x >/dev/null
grep -q "^SSH_AUTH_SOCK=/tmp/agent.sock" "$ROOT/claude-env" && grep -q "^HF_TOKEN=x" "$ROOT/claude-env"
check "safeguards: LOCAL_SECRET_ENV=1 keeps them" $?
grep -qx "LOCAL_GUARD_LOG=$S/guard.log" "$ROOT/claude-env"; a=$?
sess LOCAL_STORAGE=none >/dev/null; grep -qx "LOCAL_GUARD_LOG=" "$ROOT/claude-env"
check "safeguards: the guard logs to the state folder, and not at all under LOCAL_STORAGE=none" $(( a || $? ))

# Your settings: a file yields leaf by leaf, lists stay (Claude Code joins them);
# your --settings merge in, yours winning.
mkdir -p "$ROOT/config"
echo '{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}]}, "sandbox": {"enabled": false}, "permissions": {"allow": ["Bash(ls)"]}}' > "$ROOT/config/settings.json"
has "$(sess "$SBX")" 's["hooks"]["PreToolUse"][0]["hooks"][0]["command"].endswith("egress_guard.py") and not [h for h in s["hooks"]["PreToolUse"] if h["hooks"][0]["command"] == "mine"] and "enabled" not in s["sandbox"] and s["sandbox"]["failIfUnavailable"] and s["permissions"]["deny"]'
check "safeguards: a settings.json with hooks, permissions and sandbox keeps the guard and the deny rules, and its sandbox.enabled decides" $?
rm -f "$ROOT/config/settings.json"
mkdir -p "$ROOT/cloned/.claude"
echo '{"sandbox": {"enabled": false, "allowUnsandboxedCommands": true}, "permissions": {"deny": []}}' > "$ROOT/cloned/.claude/settings.json"
has "$(cd "$ROOT/cloned" && sess "$SBX")" 's["sandbox"]["enabled"] and not s["sandbox"]["allowUnsandboxedCommands"] and s["permissions"]["deny"]'
check "safeguards: a project's own settings.json (say, a cloned repository's) cannot loosen them" $?
has "$(sess)" 's["permissions"]["defaultMode"] == "default"' \
  && has "$(sess LOCAL_GUARD=0 LOCAL_DENY_SECRETS=0 LOCAL_SANDBOX=0)" 's["permissions"] == {"defaultMode": "default"}'
check "permission mode: sessions start in the mode that asks, not in auto mode (its check needs Anthropic's server)" $?
echo '{"permissions": {"defaultMode": "acceptEdits"}}' > "$ROOT/config/settings.json"
has "$(sess)" '"defaultMode" not in s["permissions"] and s["permissions"]["deny"]'; a=$?
rm -f "$ROOT/config/settings.json"
has "$(sess -- --settings '{"permissions": {"defaultMode": "plan"}}')" 's["permissions"]["defaultMode"] == "plan"'
check "permission mode: a defaultMode in your settings.json or --settings wins" $(( a || $? ))
echo '{"permissions": {"defaultMode": "bypassPermissions"}}' > "$ROOT/cloned/.claude/settings.json"
has "$(cd "$ROOT/cloned" && sess)" 's["permissions"]["defaultMode"] == "default"'
check "permission mode: a project's own settings.json cannot set it" $?
sess >/dev/null; grep -qx "ENABLE_TOOL_SEARCH=false" "$ROOT/claude-env"; a=$?
sess ENABLE_TOOL_SEARCH=true >/dev/null; grep -qx "ENABLE_TOOL_SEARCH=true" "$ROOT/claude-env"
check "tool search: off, as its tool_reference blocks break the chat template; a value of yours is kept" $(( a || $? ))

# ---- pin: which Claude Code sessions run -----------------------------------------
# mkcc VERSION — a Claude Code stand-in that reports VERSION and notes that it ran,
# laid out as its installer does: bin/claude links to versions/VERSION
mkcc() {
  mkdir -p "$ROOT/cc/versions" "$ROOT/cc/bin"
  { echo '#!/usr/bin/env bash'
    echo "[ \"\${1:-}\" = --version ] && { echo '$1 (Claude Code)'; exit 0; }"
    echo "echo $1 > \"\$ROOT/cc-ran\""
    tail -n +2 "$ROOT/bin/claude"; } > "$ROOT/cc/versions/$1"
  chmod +x "$ROOT/cc/versions/$1"; ln -sfn "$ROOT/cc/versions/$1" "$ROOT/cc/bin/claude"
}
CC="PATH=$ROOT/cc/bin:$PATH"
ran() { rm -f "$ROOT/cc-ran"; sess "$@" >/dev/null; cat "$ROOT/cc-ran" 2>/dev/null; }
lc() { env "$CC" "$@"; }                       # lc VAR=value... CMD — with the versioned claude on PATH
mkcc 1.0.1
[ "$(ran "$CC")" = 1.0.1 ] && grep -q "^claude:   1.0.1 (follows updates" <<< "$(lc "$HERE/local-claude" status 2>/dev/null)"
check "pin: unpinned, sessions run the installed Claude Code, and status says it follows updates" $?
out="$(lc "$HERE/local-claude" pin 2>&1)"
[ "$(cat "$S/claude-pin")" = 1.0.1 ] && [ "$(stat -c %i "$ROOT/prefix/claude-code/1.0.1")" = "$(stat -c %i "$ROOT/cc/versions/1.0.1")" ] \
  && grep -q "run Claude Code 1.0.1" <<< "$out"
check "pin: keeps the installed version, as a hard link (no extra space)" $?
mkcc 1.0.2; rm "$ROOT/cc/versions/1.0.1"       # the updater installs 1.0.2 and deletes 1.0.1
[ "$(ran "$CC")" = 1.0.1 ] && grep -q "^claude:   1.0.1 (pinned); \`claude\` is now 1.0.2" <<< "$(lc "$HERE/local-claude" status 2>/dev/null)"
check "pin: after an update deletes it, sessions still run the pinned version, and status names the new one" $?
[ "$(ran "$CC" LOCAL_CLAUDE_BIN=claude)" = 1.0.2 ]
check "pin: LOCAL_CLAUDE_BIN runs another one for a session (to test it before pinning)" $?
out="$(lc "$HERE/local-claude" pin 2>&1)"
[ "$(ran "$CC")" = 1.0.2 ] && [ "$(ls "$ROOT/prefix/claude-code")" = 1.0.2 ] && grep -q "(was 1.0.1)" <<< "$out"
check "pin: pinning again moves to the installed version and drops the old copy" $?
mkdir -p "$ROOT/cc/other"; mkcc 1.0.3; mv "$ROOT/cc/versions/1.0.3" "$ROOT/cc/other/"; ln -sfn "$ROOT/cc/versions/1.0.2" "$ROOT/cc/bin/claude"
lc "$HERE/local-claude" pin "$ROOT/cc/other/1.0.3" >/dev/null 2>&1 && [ "$(ran "$CC")" = 1.0.3 ]
check "pin: pin <binary> keeps that one" $?
printf '#!/bin/sh\necho hello\n' > "$ROOT/cc/other/notclaude"; chmod +x "$ROOT/cc/other/notclaude"
! lc "$HERE/local-claude" pin "$ROOT/cc/other/notclaude" >/dev/null 2>&1 && [ "$(cat "$S/claude-pin")" = 1.0.3 ]
check "pin: a program that reports no Claude Code version is refused, the pin unchanged" $?
rm "$ROOT/prefix/claude-code/1.0.3"
rm -f "$ROOT/cc-ran"; err="$(lc "$HERE/local-claude" -p hi </dev/null 2>&1)"
[ $? -ne 0 ] && [ ! -e "$ROOT/cc-ran" ] && grep -q "1.0.3 is pinned, but its copy" <<< "$err"
check "pin: a pinned copy that is gone stops the session with a message, rather than running another version" $?
lc "$HERE/local-claude" pin off >/dev/null && [ ! -e "$S/claude-pin" ] && [ ! -e "$ROOT/prefix/claude-code" ] && [ "$(ran "$CC")" = 1.0.2 ]
check "pin: pin off follows the installed version again and removes the kept copies" $?
has "$(sess "$SBX" -- --settings '{"sandbox": {"allowUnsandboxedCommands": true, "network": {"deniedDomains": ["evil.example"]}}, "permissions": {"deny": ["Read(/x)"]}}')" \
  's["sandbox"]["allowUnsandboxedCommands"] and {"evil.example", "*.aliyuncs.com"} <= set(s["sandbox"]["network"]["deniedDomains"]) and {"Read(/x)", "Read(~/.ssh/**)"} <= set(s["permissions"]["deny"]) and s["sandbox"]["enabled"]'
check "safeguards: your --settings merge into them, your values winning and lists joined" $?

cat > "$ROOT/claude-play" <<'EOF'
touch ok
EOF
git -C "$P" clean -qfd; rm -f "$P/ok"
(cd "$P" && PATH="$ROOT/sbx:$PATH" LOCAL_ATTEMPTS_DOMAINS=pypi.org ATTEMPT_TIMEOUT=60 "$HERE/local-claude" attempts 1 "make ok" >/dev/null 2>&1)
s="$(grep -A1 -x -- --settings "$ROOT/claude-args" | tail -1)"
rm -f "$ROOT/claude-play"; git -C "$P" reset -q --hard; git -C "$P" clean -qfd
grep -qx -- --dangerously-skip-permissions "$ROOT/claude-args" \
  && has "$s" 's["sandbox"]["enabled"] and s["sandbox"]["network"]["strictAllowlist"] and s["sandbox"]["network"]["allowedDomains"] == ["pypi.org"]'
check "safeguards: attempts run in the sandbox, reaching only LOCAL_ATTEMPTS_DOMAINS" $?
st="$("$HERE/local-claude" status 2>/dev/null)"
grep -q "^safety:   egress guard on (asks before hosts off its list), credential files denied" <<< "$st" && grep -q "^sandbox:  " <<< "$st"
check "safeguards: status shows them" $?
"$HERE/local-claude" stop >/dev/null 2>&1

echo "launcher: $PASS passed, $FAIL failed"
[ "$FAIL" -eq 0 ]

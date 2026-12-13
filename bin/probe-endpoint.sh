#!/usr/bin/env bash
# probe-endpoint.sh FILE — which API a remote LLM endpoint speaks, for Claude Code.
#
# FILE describes the endpoint, one KEY=value per line (read, never run as a script):
#   URL=https://llm.example.com/v1    its base address, with or without /v1
#   TOKEN=...                          its key, sent as a Bearer token and as x-api-key
#   MODEL=name                         optional; else the first model the endpoint lists
# Keep FILE private (chmod 600). curl gets the token from a private temporary
# file, not on its command line, which `ps` shows to every user. The output has
# no token, no host name and none of the model's replies: only HTTP codes, the
# model names, the start of error replies, and the shape of the others.
#
# Tries Anthropic's Messages API (/v1/messages), which Claude Code speaks, and
# the OpenAI chat API (/v1/chat/completions), each plain, with a tool call (an
# agent cannot work without one) and streamed (how Claude Code receives replies).
set -uo pipefail
F="${1:?usage: probe-endpoint.sh FILE   (lines URL=..., TOKEN=..., optionally MODEL=...)}"
[[ -r "$F" ]] || { echo "cannot read $F"; exit 1; }
get() { sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$F" | head -1 | tr -d '\r' | sed "s/^[\"']//; s/[\"']\$//"; }
URL="$(get URL)"; MODEL="$(get MODEL)"
[[ -n "$URL" && -n "$(get TOKEN)" ]] || { echo "$F needs a URL= line and a TOKEN= line"; exit 1; }
[[ "$(stat -c %a "$F" 2>/dev/null || stat -f %Lp "$F")" =~ ^[4-7]00$ ]] || echo "note: others can read $F; run: chmod 600 $F"
URL="${URL%/}"

T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT; chmod 700 "$T"
printf 'Authorization: Bearer %s\nx-api-key: %s\n' "$(get TOKEN)" "$(get TOKEN)" > "$T/auth"
JUDGE="$T/judge.py"
cat > "$JUDGE" <<'JUDGE_END'
# judge.py CHECK REPLY AUTH CODE: "ok", or why not. For an error, the start of the
# reply with the token masked; for a 200 in the wrong shape, its structure only,
# which leaves out the model's words.
import json, sys
check, path, auth, code = sys.argv[1:]
raw = open(path, encoding="utf-8", errors="replace").read()
for line in open(auth):
    raw = raw.replace(line.split(": ", 1)[1].strip(), "***")
def j():
    return json.loads(raw)
try:
    if check == "models" and code == "200":
        d = j(); items = d.get("data") or d.get("models") or []
        print(", ".join(str(m.get("id") or m.get("name")) for m in items[:20]) or "no models listed")
        sys.exit()
    ok = {
        "a_plain": lambda: j().get("type") == "message" and any(c.get("type") == "text" for c in j()["content"]),
        "a_tool": lambda: any(c.get("type") == "tool_use" and c.get("name") == "get_weather" for c in j()["content"]),
        "a_stream": lambda: "message_start" in raw and "content_block_delta" in raw,
        "o_plain": lambda: "message" in j()["choices"][0],
        "o_tool": lambda: j()["choices"][0]["message"]["tool_calls"][0]["function"]["name"] == "get_weather",
        "o_stream": lambda: "chat.completion.chunk" in raw or ('"choices"' in raw and "data:" in raw),
    }[check]()
except Exception:
    ok = False
if ok:
    print("ok")
elif code != "200":
    print(" ".join(raw.split())[:200])
else:
    try:
        d = j()
        shape = {"keys": sorted(d)}
        if isinstance(d.get("content"), list):
            shape.update(blocks=[c.get("type") for c in d["content"]], stop=d.get("stop_reason"))
        if d.get("choices"):
            msg = d["choices"][0].get("message", {})
            shape.update(finish=d["choices"][0].get("finish_reason"), message=sorted(k for k, v in msg.items() if v))
    except Exception:
        events = [l.split(":", 1)[1].strip() for l in raw.splitlines() if l.startswith("event:")][:4]
        shape = {"sse events": events} if events else {"not JSON, starts": raw[:20]}
    print("wrong shape:", json.dumps(shape))
JUDGE_END

# call NAME PATH [JSON] — GET, or POST the JSON; the reply lands in $T/NAME, the HTTP code is printed
call() {
  local a=(-s -o "$T/$1" -w '%{http_code}' --max-time 120 -H "@$T/auth")
  [[ -n "${3:-}" ]] && a+=(-H 'content-type: application/json' -H 'anthropic-version: 2023-06-01' --data-binary "$3")
  curl "${a[@]}" "$P$2" 2>/dev/null
}
judge() { python3 -I "$JUDGE" "$1" "$T/$2" "$T/auth" "${3:-200}"; }
row() {                                   # row LABEL CODE CHECK — prints a line; true if it worked
  local verdict="no answer"
  [[ "$2" != 000 ]] && verdict="$(judge "$3" "$3" "$2")"
  printf '    %-10s HTTP %s  %s\n' "$1" "$2" "$verdict"
  [[ "$2" == 200 && "$verdict" == ok ]]
}

tool_a='"tools": [{"name": "get_weather", "description": "Current weather in a city", "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}]'
tool_o='"tools": [{"type": "function", "function": {"name": "get_weather", "description": "Current weather in a city", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}]'
ask='"messages": [{"role": "user", "content": "Reply with the single word OK."}]'
weather='"messages": [{"role": "user", "content": "What is the weather in Krakow? Use the tool."}]'

# The base may or may not end in /v1; when it does not, try both forms.
PREFIXES=("$URL"); [[ "$URL" == */v1 ]] || PREFIXES=("$URL/v1" "$URL")
for P in "${PREFIXES[@]}"; do
  shown="<URL>${P#"$URL"}"
  echo "== $shown"
  code="$(call models /models)"
  printf '  %-12s HTTP %s  %s\n' "models" "$code" "$([[ "$code" != 000 ]] && judge models models "$code" || echo 'no answer')"
  if [[ -z "$MODEL" && "$code" == 200 ]]; then
    MODEL="$(python3 -I -c 'import json,sys; d=json.load(open(sys.argv[1])); m=(d.get("data") or d.get("models"))[0]; print(m.get("id") or m.get("name"))' "$T/models" 2>/dev/null)"
  fi
  [[ -n "$MODEL" ]] || { echo "  no model name: add a MODEL=<name> line to $F"; continue; }
  echo "  model:       $MODEL"
  m="$(python3 -I -c 'import json,sys; print(json.dumps(sys.argv[1]))' "$MODEL")"
  echo "  Anthropic Messages API ($shown/messages), what Claude Code speaks:"
  A=0
  row plain "$(call a_plain /messages "{\"model\": $m, \"max_tokens\": 512, $ask}")" a_plain && A=$((A+1))
  row "tool call" "$(call a_tool /messages "{\"model\": $m, \"max_tokens\": 1024, $weather, $tool_a}")" a_tool && A=$((A+1))
  row streamed "$(call a_stream /messages "{\"model\": $m, \"max_tokens\": 512, \"stream\": true, $ask}")" a_stream && A=$((A+1))
  echo "  OpenAI chat API ($shown/chat/completions):"
  O=0
  row plain "$(call o_plain /chat/completions "{\"model\": $m, \"max_tokens\": 512, $ask}")" o_plain && O=$((O+1))
  row "tool call" "$(call o_tool /chat/completions "{\"model\": $m, \"max_tokens\": 1024, $weather, $tool_o}")" o_tool && O=$((O+1))
  row streamed "$(call o_stream /chat/completions "{\"model\": $m, \"max_tokens\": 512, \"stream\": true, $ask}")" o_stream && O=$((O+1))
  echo
  if (( A == 3 )); then
    echo "verdict: Anthropic's API works, tool calls and streaming included: Claude Code can use it directly."
    if [[ "$P" == "$URL/v1" ]]; then echo "         Its base address (ANTHROPIC_BASE_URL) is the URL as given."
    elif [[ "$URL" == */v1 ]]; then echo "         Its base address (ANTHROPIC_BASE_URL) is the URL without its final /v1."
    else echo "         But its path lacks the /v1 that Claude Code adds: that needs a rewriting proxy."; fi
    exit 0
  elif (( O == 3 )); then
    echo "verdict: only the OpenAI API works: Claude Code needs a local translator in front of it (e.g. LiteLLM)."
    exit 0
  elif (( A + O > 0 )); then
    echo "verdict: partly working (see above). Without tool calls and streaming an agent cannot work."
    exit 0
  fi
done
echo "verdict: neither API answered as expected. HTTP 401/403: the token is not accepted this way;"
echo "404: another path (compare the address in the opencode config); no answer: network or VPN."
exit 1

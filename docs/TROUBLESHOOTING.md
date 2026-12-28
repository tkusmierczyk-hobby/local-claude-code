# Troubleshooting

Start with `./test/preflight.sh`. It catches most installation problems without
needing a model loaded.

## The server will not start

**"did not start (out of VRAM)"** — the expert split is too aggressive for your
card. Delete the tuned value and re-measure:

```bash
rm -f ~/.local-claude/ncmoe ~/.local-claude/ncmoe.* ~/.local-claude/ubatch.* && local-claude bench --tune
```

**Something else holds the GPU.** A previous server, or a benchmark run, may still
own the VRAM. `local-claude stop`, then check with `nvidia-smi`. A smaller
neighbour, such as an idle PyTorch process, is enough to push out a tuned 4096
micro-batch; the launcher then prints `retrying at 2048` and starts anyway, with
slower prefill.

**It started, then died mid-session.** The launcher starts it again by itself, up
to `LOCAL_RESTART` times in 10 minutes, and says why on the status line at the
bottom of open sessions, in the server log and on the `last crash:` line of
`local-claude status`. Open sessions retry meanwhile and carry on: on the reference
machine the server was back within 5 s, and sessions killed during a request and in
the middle of an answer both finished their task (in print mode, `-p`, and once
interactively). If a session still stops with an API error, type `continue`.
(A server started under `LOCAL_STORAGE=none` keeps no log: start it with
`LOCAL_SERVER_LOG=1` to see one.) If `~/.local-claude/llama-server.log` ends with
`CUDA error: out of memory` (often in `cudaGraphInstantiate`), the split left too
little VRAM for what the server allocates while running. Re-run
`local-claude bench --tune`, which keeps a reserve (`LOCAL_VRAM_MARGIN`, 768 MiB);
raise the reserve if it happens again. `GGML_CUDA_DISABLE_GRAPHS=1 local-claude`
also avoids it, at about 4% of decode speed.

**It picked the wrong GPU.** Machines with integrated graphics usually enumerate
them first. The launcher caches its choice:

```bash
cat ~/.local-claude/device          # e.g. Vulkan1
rm ~/.local-claude/device           # re-detect
LOCAL_DEVICE=Vulkan1 local-claude   # or force it
```

## Every request fails with an HTTP 500 Jinja error

If it says **"System message must be at the beginning"**, the model's stock chat
template is rejecting Claude Code's payload, which puts a system message last. The
launcher normally patches around this automatically. Force a regeneration:

```bash
rm ~/.local-claude/templates/<model>.jinja
local-claude stop && local-claude start
```

`LOCAL_TEMPLATE=0` reverts to the stock template, which will fail again — it is
for diagnosis, not a fix. Background in [DESIGN-NOTES.md](DESIGN-NOTES.md).

## Requests with an image fail

A pasted screenshot or a `Read` of an image file ends in an API error, while text
works: the server runs without the model's vision part, a separate `mmproj` file.
`local-claude status` says why on its `vision:` line. Usually it is not
downloaded yet ([IMAGES.md](IMAGES.md#getting-vision) has the command), or the
server was started before it was; then `local-claude stop`, when no session is
open.

## "a PDF read whole reaches this local model empty"

This message, after `PreToolUse:Read hook error`, is a check of the launcher's,
not a fault. Claude Code sends a PDF read whole as a PDF document, which
llama-server drops without an error, so the model would see only the file's
name. The check refuses such a read and tells the model to read the PDF by
pages, as images, or its text with `pdftotext`, which a test session did
straight away. If it does not, ask it to ("read pages 1–3 of report.pdf"). With
`LOCAL_PDF_PAGES=0` the read goes through, and the model may then describe a
PDF it has not seen ([IMAGES.md](IMAGES.md#pdfs)).

## Replies are empty, or contain only reasoning

Thinking models spend the output budget on reasoning first. If `max_tokens` is
small, the whole budget goes to the `thinking` block and no text comes out. Raise
`CLAUDE_CODE_MAX_OUTPUT_TOKENS`, or turn reasoning off:

```bash
LOCAL_THINKING=0 local-claude
```

## "Error writing file" / InputValidationError: could not be parsed as JSON

The model was cut off mid-tool-call. A `Write` of a long document is a single JSON
string; when the output budget runs out partway through it, the call arrives with
an unterminated string and Claude Code cannot parse it. The giveaway is a failed
call whose size is suspiciously close to your token cap — 32 KB of prose is about
8k tokens.

Two things cause it, and the launcher now handles both:

- **The cap was too low.** `CLAUDE_CODE_MAX_OUTPUT_TOKENS` defaults to 32768 here,
  not Claude Code's smaller default. Thinking tokens come out of the *same* budget,
  so leave headroom.
- **The model wrote too much at once.** The injected rules tell it to create a file
  with the first section and append the rest, rather than emitting hundreds of
  lines in one call.

If you still hit it, raise the cap further or disable reasoning for that task:

```bash
CLAUDE_CODE_MAX_OUTPUT_TOKENS=65536 local-claude
LOCAL_THINKING=0 local-claude        # frees the whole budget for output
```

Note that a long generation is genuinely slow — 32k tokens at 30 tok/s is ~18
minutes — so `API_TIMEOUT_MS` must stay large enough not to abort it.

## The session overflows or "autocompact is thrashing"

Claude Code assumes a far larger window than the server holds for any model it
does not recognise (1M tokens in 2.1.346). The launcher tells it the truth by
reading the running server's real context and exporting
`CLAUDE_CODE_MAX_CONTEXT_TOKENS`. If you see this anyway, your context is too
small — it must clear 100k, because Claude Code will not compact below that.
Raise `LOCAL_CTX`, then re-tune.

## "Context size has been exceeded"

The full message is `API Error: 500 Context size has been exceeded`. Two
requests were running at once, and together they needed more than the
server's context pool (131,072 tokens on an 8 GB card). The server's two slots
share that pool, so either request alone may use all of it, but not both
together. When the pool runs out, every request in progress fails, which is why
Claude Code calls it temporary: once the other request has finished, sending a
message again usually works.

The usual second request is a subagent. Claude Code's background requests
(session titles, summaries) are a few hundred tokens, but a subagent started
with the Agent tool has a context of its own that can grow like the main
conversation, and by default it runs in the background, next to it. Tested with
a stand-in server that records requests (Claude Code 2.1.346): two subagents
ran at the same time as each other and as the main conversation.

To make it impossible, start the server with one slot, so that requests take
turns:

```bash
local-claude stop                  # when no session is using the server
LOCAL_SLOTS=1 local-claude
```

Background requests and subagents then wait for each other, and a conversation
pushed out of the pool is read back from the RAM cache or, if it does not fit
there, processed again (about 2.5 minutes for 100k tokens here). This has not
been tested with the real model. Per session, `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1`
together with `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS=1` also left one request at a
time in that test; the model is then refused a second subagent while one runs.

## Downloads

**Stalled.** `local-claude models` labels a `.part` file `STALLED` when no fetcher
is running for it, and prints the resume command. Re-running a pull is always
safe: a complete file is verified and renamed, an incomplete one resumes.

**Slow, or slower than the speed it reports.** If the average is far below every
instantaneous sample, transfers are being re-downloaded and discarded. The fetcher
avoids the known cause (never passing curl `--retry` alongside `-C -`), but a VPN
or a throttling ISP will do it too.

**Never edit `bin/*.sh` while a download runs.** bash reads a script by byte
offset, so an edit shifts the remaining bytes under the running shell and it dies
mid-file. Re-run the pull to resume.

## It is slower than you expected

Run `local-claude bench --tune` if you have not. Then check `--ubatch-size` — the
default of 512 costs about 2.8× prefill on this kind of setup. See
[TUNING.md](TUNING.md).

If decode is far below the table there, confirm the model actually fits in RAM.
Experts are memory-mapped; if the file is larger than free RAM, every token pages
from disk and throughput collapses. `local-claude status` shows both.

## Web search does not work

The default search server needs `requests` and `beautifulsoup4` for the python
that `install.sh` found; the lynx one (`LOCAL_SEARCH_BACKEND=lynx`) needs `lynx`
on your `PATH` instead:

```bash
python3 -m pip install requests beautifulsoup4
./install.sh                 # regenerates the MCP config
```

Since autumn 2026 DuckDuckGo answers a burst of searches with a bot check, for
every program on your IP address, and searching while it is up keeps it there.
Others measured a block after about nine back-to-back searches, lasting about 15
minutes, and over an hour after repeated blocks. The search server therefore
sends DuckDuckGo at most one search every 5 seconds and, after a bot check, none
for 5 minutes, doubling while the check persists, up to 30. All sessions on the
machine share this, and a repeated query is answered from a cache. Meanwhile the
tool tells the model that this is not a configuration problem: if your session
says your configuration blocks web search, this is what it means. Don't test by
searching again and again: that is what keeps the block in place. The test
reports it as SKIP rather than failure.

For a fallback, put a Brave Search API key from
<https://api-dashboard.search.brave.com> in `~/.local-claude/brave-search.key` and
`chmod 600` it; it takes effect from the next search. Searches still go to
DuckDuckGo first, and to Brave while DuckDuckGo refuses; `local-claude status`
shows the order. As of October 2026 Brave asks for a card and includes a monthly
credit worth about 1,000 searches. If Brave rejects the key, the search stops with
a message saying so, rather than the query going elsewhere. `SEARCH_BACKENDS=ddg`
leaves Brave out for one session, and `LOCAL_SEARCH=0` disables the server
entirely.

## "the running server requires an API key"

The server was started with `LOCAL_API_KEY` and this session has none (or a
different one). Start the session with the same `LOCAL_API_KEY`, or
`local-claude stop` and start without a key. The reverse — a key set for a
server started without one — only prints a note: the server is unprotected until
restarted.

## `/resume` does not list a session

Local sessions keep their history in `~/.local-claude/claude`, apart from your
normal Claude Code sessions, so each kind only lists its own. Sessions from before
the separation stay in `~/.claude`. With `LOCAL_STORAGE=none` no session is kept, so there
is none to resume.

## The first local session asks for a theme and whether to trust the folder

Expected once: local sessions have their own Claude Code settings, so the
first-run screens appear again, and each project folder is trusted once more.

## Seeing what the model reads and writes

From the most convenient to the most raw:

1. **In a session:** Ctrl+O switches Claude Code to its detailed view — the
   model's thinking, every tool call and the full tool results.
2. **After a session:** `~/.local-claude/claude/projects/<folder>/<session>.jsonl`
   holds every message as JSON (with the default `LOCAL_STORAGE=separate`). It does
   not include Claude Code's system prompt or tool definitions.
3. **The exact requests and replies:** restart the server with verbose logging.

   ```bash
   local-claude stop
   LOCAL_LLAMA_ARGS="--verbose" local-claude start
   grep 'converted request' ~/.local-claude/llama-server.log   # full input: system prompt, tools, messages
   grep 'Parsed message' ~/.local-claude/llama-server.log      # each finished reply: text, thinking, tool calls
   ```

   With `LOCAL_STORAGE=none` set, add `LOCAL_SERVER_LOG=1` to the start, or there is no
   log to read. This writes every prompt to the log. Empty it when you are done:
   `: > ~/.local-claude/llama-server.log`.
4. **The raw text, as the model sees it:** render a conversation through the
   chat template, then send that text and read the output before any parsing —
   the control tokens (`<|im_start|>`), the thinking and the tool-call markup
   (`<tool_call><function=…>`) all show.

   ```bash
   curl -s http://127.0.0.1:8080/apply-template -H 'Content-Type: application/json' \
     -d '{"messages":[{"role":"user","content":"Hi"}]}'          # -> {"prompt": "..."}
   curl -s http://127.0.0.1:8080/completion -H 'Content-Type: application/json' \
     -d '{"prompt": "<the prompt from above>", "n_predict": 2000}'
   ```

   Pass tool definitions as `"tools": [...]` to `/apply-template` to see how the
   template presents them. Leave `n_predict` generous: the thinking comes first.
   With `LOCAL_API_KEY` set, add `-H "Authorization: Bearer <key>"`.

## Claude Code says `unrecognized_model`

Expected, and cosmetic. Local models are not in the client's catalog. The context
warning that used to accompany it is handled by the launcher.

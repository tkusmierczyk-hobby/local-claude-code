# Contributing

## Before you send a change

```bash
./test/preflight.sh          # install sanity, no model needed
./test/api_compat_test.sh    # the contract with Claude Code — run after any launcher change
./test/e2e_agentic_test.sh   # the real loop; slower, but it catches what the others miss
./test/storage_test.sh       # what a real session leaves on disk, per LOCAL_STORAGE
./test/mcp_server_test.py    # MCP handshake for the web-search server
./test/mcp_lynx_test.py      # the lynx search server, offline
./test/mcp_chromium_test.py  # Google and Bing through the lynx server, Chromium stood in, offline
./test/mcp_parity_test.py    # both search servers behave the same where they share code
./test/guard_test.py         # the egress guard's decisions, offline
./test/pdf_pages_test.py     # the check that refuses whole-PDF reads, offline
./test/safeguards_e2e_test.sh  # sandbox, deny rules and guard against the real model (needs a server)
./test/egress_probe.py       # what the model writes into a curl command; after a model switch (needs a server)
./test/pick_cpus_test.sh     # which CPUs threads are pinned to, offline
./test/bench.sh --tune       # throughput and the expert-split sweep
./test/fetch_model_test.sh   # the downloader against a local stand-in, offline
./test/launcher_test.sh      # the launcher with a stand-in server and claude, offline
./test/install_test.sh       # install.sh against stand-in releases, offline
./test/patch_gguf_test.py    # GGUF patching on a tiny file, offline
./test/template_test.py      # the chat-template prelude on non-Qwen templates (jinja2)
bash -n local-claude install.sh bin/*.sh test/*.sh
```

`api_compat_test.sh` passing is necessary but **not sufficient**: it once passed
7/7 while Claude Code itself could not complete a single turn, because a real
client sends message shapes curl does not. Run the end-to-end test too.

## Ground rules

1. **User space only.** No `sudo`, nothing outside `$HOME`. People run this on
   machines they do not administer.
2. **Nothing machine-specific in the repo.** Paths, tuned values, device choices
   and generated configs live in `~/.local-claude`. `install.sh` writes them.
3. **Inference stays local, and nothing contacts Anthropic.** The only network use
   is model downloads and the opt-out web-search tool; Claude Code's own web tools
   stay disabled.
4. **Validate llama.cpp flags** against `llama-server --help` before shipping
   them — a bad flag means the server refuses to start, with a confusing error.
5. **Measure claims.** Throughput numbers in docs should come from
   `bench --tune` output, and say which machine produced them.

## Reporting a performance result

Useful reports include: GPU and VRAM, total RAM, model and quantisation, the
output of `local-claude bench --tune`, and the `--ubatch-size` you ended up with.
That last one varies more than people expect.

## Licensing of contributions

The project is licensed under the AGPL-3.0 and also offered under commercial
licenses. By submitting a contribution, you agree that it is licensed under the
AGPL-3.0 and that the maintainer may also license it to others under different
terms, including commercial ones.

## After a Claude Code update

Claude Code is updated separately, and what keeps local sessions local rests on
its own variables and settings, which can change. If you pinned a version
(`local-claude pin`), local sessions keep running it, and so do these checks,
since they start sessions through the launcher: run them on the new version with
`LOCAL_CLAUDE_BIN=claude`, and pin it only once they pass. After an update:

- Trace the connections a session makes: `strace -f -qq -e trace=connect` on an
  interactive and a print-mode (`-p`) session, each in a fresh
  `LOCAL_CLAUDE_CONFIG_DIR` (a first run in a new folder behaves differently).
  The only outside addresses should be the search engines, when used.
- Run `./test/storage_test.sh` (it needs a running server): under
  `LOCAL_STORAGE=none`, nothing from the conversation may be left on disk.
- Run `./test/safeguards_e2e_test.sh` (it needs a running server): the deny
  rules, the sandbox and the egress guard rest on Claude Code's settings and
  hooks, which can change too.
- Then `local-claude pin`, to move local sessions to the new version.

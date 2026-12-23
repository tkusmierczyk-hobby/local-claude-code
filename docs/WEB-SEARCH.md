# Web search

## In short

The model gets two tools, `web_search` and `web_fetch`, from a small search
server that runs on your machine. Claude Code's own web tools are switched off:
its WebFetch asks Anthropic about every domain before fetching, and its
WebSearch runs on Anthropic's servers, so against a local model it returns
nothing.

Each search goes to a search engine, tried in order: DuckDuckGo first, which
needs no setup, then SearXNG and Brave if you set them up. Each fetched page
comes from its site. Nothing goes to Anthropic. DuckDuckGo blocks bursts of
automated searches, so the server spaces searches out and pauses after a block;
for steady search, set up Brave or SearXNG as a fallback.

| Option | Default | Other choices |
|---|---|---|
| `LOCAL_SEARCH` | on | `0`: no search server, so the model has no web access at all |
| `SEARCH_BACKENDS` | `ddg,searxng,brave`, skipping the ones not set up | the engines to try, in order, e.g. `ddg` alone. `google` and `bing` only with the lynx server, and only when named |
| `LOCAL_SEARCH_BACKEND` | the server program `install.sh` set up: `requests` | `lynx`: the same tools through the lynx text browser, which has had no trouble with DuckDuckGo's bot check |
| `SEARXNG_URL` | none | your SearXNG instance, as a fallback engine |
| Brave's key | none | a Brave Search API key in `~/.local-claude/brave-search.key`, as a fallback engine |

All of these apply to each session. `local-claude status` shows the order in
which the engines will be tried. The rest of this page describes the engines,
the two server programs, the known problems, and every option.

## Search engines

Engines are tried in the order of `SEARCH_BACKENDS`:

- one you have not set up is skipped;
- one that refuses for now (a bot check, a rate limit, an outage) passes the
  query to the next;
- one that is set up wrongly (a rejected key) stops the search with a message,
  rather than the query silently going elsewhere.

| Engine | Setup | Cost | Notes |
|---|---|---|---|
| DuckDuckGo | none | free | No API: the server reads its "lite" web page, best effort. Refuses bursts of searches; see [Known issues](#known-issues) |
| SearXNG | your own instance: set `SEARXNG_URL` and add `json` under `search.formats` in its `settings.yml` | free | A metasearch engine that queries Google, Bing and others for you. Its engines can be blocked too |
| Brave Search API | an API key in `~/.local-claude/brave-search.key`, `chmod 600` | a card, and a monthly credit worth about 1,000 searches (October 2026) | Its own index, through an official API. A file rather than an environment variable, which every program you start, cloud sessions included, could read |
| Google, Bing | the lynx server, a Chromium browser, and naming them, e.g. `SEARCH_BACKENDS=google,ddg` | free | Their result pages need JavaScript, so a headless Chromium, driven over its DevTools pipe to look like a user's browser, renders those pages; `web_fetch` stays with lynx. Against their terms (below). At most one search per 15 s; a CAPTCHA pauses the engine for 30 min, and you can solve it in the search browser, whose command the error gives. Google may first show a cookie consent page to accept there once. Tried live: a plain headless run met a CAPTCHA at Google and query-unrelated results at Bing (13 December 2026); over the pipe, Bing answered on-topic searches (14 December 2026). Google was not retried: its block has persisted |

`SEARCH_BACKENDS=ddg local-claude` leaves the others out for one session;
`LOCAL_SEARCH=0` removes web access altogether.

**Why not Google or Bing directly?** Neither offers a usable search API any
more. Google's Custom Search JSON API is
[closed to new customers and ends on 1 January 2027](https://developers.google.com/custom-search/v1/overview),
and its whole-web search is for partners only. Microsoft
[retired the Bing Search APIs in August 2025](https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement);
their replacement works only inside Azure's AI agents. Reading their result
pages, as the Google and Bing row above does, breaks their terms and runs into
CAPTCHAs, so it happens only when you name them. SearXNG is the other way to
their results.

## Two search servers

Both offer the same tools, engines, order and messages
(`test/mcp_parity_test.py` checks this). They differ in how they reach
DuckDuckGo and fetch pages:

| | `requests` (default) | `lynx` |
|---|---|---|
| Needs | Python's `requests` and `beautifulsoup4` | the `lynx` text browser |
| DuckDuckGo and fetched pages | Python, with a browser's User-Agent that changes after a bot check | `lynx`, so sites see an ordinary Lynx client |
| Page size | `web_fetch` stops at `WEB_FETCH_MAX_BYTES` (2 MB) | reads pages whole; two requests per page, the first to check where it redirects |
| Google and Bing | no | through Chromium, when named |

`LOCAL_SEARCH_BACKEND=lynx local-claude` uses the lynx server for one session;
set it when running `./install.sh` to make it the default. Brave and SearXNG are
plain API calls in both.

## Known issues

- **DuckDuckGo's bot check.** Since autumn 2026 DuckDuckGo answers a burst of
  searches (others measured about nine in a row) with a bot check that covers
  your whole IP address, and searching while it is up keeps it there. So the
  server sends DuckDuckGo at most one search every 5–8 seconds and, after a bot
  check, none for 5 minutes, doubling while the check persists, up to 30. All
  sessions on the machine share this. Meanwhile searches go to SearXNG or Brave
  if you set one up; otherwise web search is unavailable until the pause ends.
  The lynx server (`LOCAL_SEARCH_BACKEND=lynx local-claude`) does not cause
  these problems with DuckDuckGo.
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

Fixes for a search that does not work are in
[TROUBLESHOOTING.md](TROUBLESHOOTING.md#web-search-does-not-work). What is
logged, and how to log nothing, is in [PRIVACY.md](PRIVACY.md).

## Options

Every option here applies to each session.

| Option | Default | Other values |
|---|---|---|
| `LOCAL_SEARCH` | `1` | `0`: no search server, so the model has no web access at all |
| `LOCAL_SEARCH_BACKEND` | the one `install.sh` set up: `requests` unless it was run with `lynx` | `requests` or `lynx`. Set it when running `install.sh` to change the default |
| `SEARCH_BACKENDS` | `ddg,searxng,brave`, skipping the ones not set up | any of `ddg`, `searxng`, `brave`, and with the lynx server `google` and `bing`, in the order to try them. An engine you name must be set up, or the session does not start |
| `SEARXNG_URL` | none | the address of your SearXNG instance, with `json` added under `search.formats` in its `settings.yml` |
| Brave's key | none | an API key in `~/.local-claude/brave-search.key`, `chmod 600`. It takes effect from the next search |
| `SEARCH_CACHE_TTL` | `900` | seconds a session reuses the results of a repeated query; `0` turns this off |
| `WEB_FETCH_ALLOW_PRIVATE` | `0` | `1` lets `web_fetch` reach localhost and private networks. Off because the model follows links from pages, and a page can point it at local services |
| `WEB_FETCH_MAX_BYTES` | `2000000` | most of a page the `requests` server downloads; lynx reads pages whole, and the tool's `max_chars` limits what reaches the model |
| `LOCAL_SEARCH_LOG_QUERIES` | `0` | `1`: the search log keeps queries and URLs, not only which tool ran ([PRIVACY.md](PRIVACY.md#options)) |
| `LOCAL_SEARCH_CONFIG` | `~/.local-claude/search-mcp.json` | the search server's MCP configuration, written by `install.sh` |

**Pacing.** Each engine gets a minimum gap between searches, counted across all
sessions on the machine, and a pause after a bot check that doubles while the
check persists. Searching during a block prolongs it, so these are rarely worth
changing.

| Option | Default | What it sets |
|---|---|---|
| `DDG_MIN_INTERVAL` / `DDG_JITTER` | `5` / `3` | seconds between DuckDuckGo searches, plus a random part up to the jitter |
| `DDG_COOLDOWN` / `DDG_MAX_COOLDOWN` | `300` / `1800` | seconds of pause after a bot check, and the most it doubles to |
| `GOOGLE_MIN_INTERVAL` / `GOOGLE_JITTER` | `15` / `3` | the same for Google. It counts opened results as well as searches: logged out, Google gives each result only as its own `/goto` link, which `web_fetch` opens in the search browser, one click at a time, before reading the page with lynx |
| `GOOGLE_COOLDOWN` / `GOOGLE_MAX_COOLDOWN` | `1800` / `7200` | the pause after a CAPTCHA or Google's "checking your request" page. A guess, not measured |
| `BING_MIN_INTERVAL`, `BING_JITTER`, `BING_COOLDOWN`, `BING_MAX_COOLDOWN` | as Google's | the same for Bing |

**The programs behind the engines.**

| Option | Default | Other values |
|---|---|---|
| `CHROMIUM_BIN` | a Chromium on `PATH` | the browser the lynx server uses for `google` and `bing`; one you set is the only one tried |
| `CHROMIUM_PROFILE` | a profile of its own: `~/snap/chromium/common/local-claude-search` for the snap, else `~/.local-claude/chromium-search` | another folder. Only cookies (Google's consent, a solved CAPTCHA) are kept; history and cache, which would hold the queries, are deleted after each search. A folder you name is emptied that way only if it was new or empty when first used, so never point it at your own browser's profile |
| `CHROMIUM_TIMEOUT` | `40` | seconds per page |
| `LYNX_BIN` / `LYNX_TIMEOUT` / `LYNX_WIDTH` | `lynx` on `PATH` / `25` / `100` | the lynx program, seconds per request, and the width of its text in columns |

#!/usr/bin/env python3
"""mcp/search_chromium.py offline: Google and Bing through the lynx search server.

Stand-ins replace Chromium — one answering with pages shaped like the engines',
one speaking the DevTools pipe — so nothing here contacts a search engine or
needs a browser.
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import time

STATE = tempfile.mkdtemp()
os.environ.update(LOCAL_CLAUDE_STATE=STATE, SEARCH_CACHE_TTL="0", GOOGLE_MIN_INTERVAL="0",
                  GOOGLE_JITTER="0", BING_MIN_INTERVAL="0", BING_JITTER="0")
os.environ.pop("SEARCH_MCP_LOG", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mcp"))
import search_chromium as C  # noqa: E402
import search_server_lynx as L  # noqa: E402

REAL_RUN = C._run_chromium  # the engine tests below replace it; the pipe tests need the real one

# Its base64 needs padding, which Bing's links leave out.
BING_LINK = base64.urlsafe_b64encode(b"https://example.org/bing1").decode().rstrip("=")
PAGES = {
    "google": ('<div id="search"><a jsname="x" href="https://example.org/a"><br><h3 class="LC20lb">'
               'Result &amp; A</h3><cite>example.org</cite></a><div class="VwiC3b">About A.</div>'
               '<a href="https://www.google.com/search?q=related"><h3>Related searches</h3></a>'
               '<a href="https://example.com/b"><h3>Result B</h3></a><div>About B.</div></div>'),
    "bing": ('<ol id="b_results"><li class="b_algo" data-x="1"><h2><a href="https://www.bing.com/ck/a?!&amp;'
             f'p=1&amp;u=a1{BING_LINK}&amp;ntb=1">Bing &lt;result&gt;</a></h2><p>About it.</p></li></ol>'),
    "sorry": '<form action="/sorry/index">Our systems have detected unusual traffic</form>',
    "consent": '<form action="https://consent.google.com/save">Before you continue to Google</form>',
    "changed": "<html><body>Something new</body></html>",
}
opened = []  # the URL of each page Chromium was asked for


def chromium(page):
    def run(url):
        opened.append(url)
        return PAGES[page]
    C._run_chromium = run


def call(engine, query="q"):
    os.environ["SEARCH_BACKENDS"] = engine
    r = L.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": "web_search", "arguments": {"query": query}}})["result"]
    return r["isError"], r["content"][0]["text"]


fails = 0


def check(name, cond):
    global fails
    print(("PASS: " if cond else "FAIL: ") + name)
    fails += not cond


C.CHROMIUM = "/usr/bin/chromium"  # a stand-in: _run_chromium is replaced
chromium("google")
err, text = call("google")
check("google: results read from the rendered page, title and snippet",
      not err and "Result & A" in text and "URL: https://example.org/a" in text and "About A." in text
      and "https://example.com/b" in text)
check("google: links within Google itself are not results", "Related searches" not in text)
check("google: asked in English, so the page's wording is known", "hl=en" in opened[-1])
chromium("bing")
err, text = call("bing")
check("bing: a wrapped link gets its real URL", not err and "URL: https://example.org/bing1" in text
      and "Bing <result>" in text)
chromium("sorry")
err, text = call("google")
with open(os.path.join(STATE, "google-pacing.json")) as fh:
    st = json.load(fh)
check("google: a CAPTCHA pauses Google for 30 min, shared with other sessions",
      err and "refusing automated searches" in text and "--user-data-dir=" in text
      and 1790 < st.get("until", 0) - time.time() <= 1800)
n = len(opened)
err, text = call("google", "q again")
check("google: nothing is sent to Google during the pause", err and len(opened) == n)
with open(os.path.join(STATE, "google-pacing.json"), "w") as fh:
    json.dump({}, fh)
chromium("consent")
err, text = call("google")
check("google: the consent page asks the user to accept it once", err and "consent page" in text
      and "--user-data-dir=" in text)
chromium("changed")
err, text = call("google")
check("google: a page with no results it can read is reported, not taken as no results",
      err and "found no results in" in text)

# ---- the DevTools pipe run ---------------------------------------------------
# A stand-in peer speaks the pipe's protocol — NUL-terminated JSON both ways —
# so the session class is tested without a browser.
def exchange(peer_body, session=None, timeout=5.0):
    """One _Cdp request against a stand-in peer; returns (result or exception,
    the raw NUL-terminated command bytes the peer read)."""
    cmd_r, cmd_w = os.pipe()
    rep_r, rep_w = os.pipe()
    cdp = C._Cdp(cmd_w, rep_r)
    raw = []

    def peer():
        buf = b""
        while not buf.endswith(b"\x00"):
            chunk = os.read(cmd_r, 65536)
            if not chunk:
                return
            buf += chunk
        raw.append(buf)
        peer_body(rep_w)
        os.close(rep_w)

    t = threading.Thread(target=peer, daemon=True)
    t.start()
    try:
        value = cdp.send("Target.createTarget", {"url": "about:blank"}, session=session,
                         timeout=timeout)
    except Exception as e:
        value = e
    finally:
        t.join(timeout + 3)
        for fd in (cmd_r, cmd_w, rep_r, rep_w):
            try:
                os.close(fd)
            except OSError:
                pass
    return value, (raw[0] if raw else b"")


def reply(w, *msgs):
    for m in msgs:
        os.write(w, json.dumps(m).encode() + b"\x00")


val, raw = exchange(lambda w: reply(w, {"method": "Page.loadEventFired", "params": {}},
                                    {"id": 1, "result": {"targetId": "T1"}}), session="S1")
check("cdp: a NUL-terminated command with its sessionId, an event skipped, the result unwrapped",
      raw.endswith(b"\x00") and json.loads(raw[:-1]).get("sessionId") == "S1"
      and json.loads(raw[:-1])["method"] == "Target.createTarget" and val == {"targetId": "T1"})
val, _ = exchange(lambda w: reply(w, {"id": 1, "error": {"code": -32000, "message": "Not supported"}}))
check("cdp: an error reply raises, naming the method and Chrome's message",
      isinstance(val, RuntimeError) and "Target.createTarget failed" in str(val)
      and "Not supported" in str(val))
val, _ = exchange(lambda w: None)
check("cdp: a browser that exits is reported, not waited out",
      isinstance(val, RuntimeError) and "closed its DevTools pipe" in str(val))
val, _ = exchange(lambda w: time.sleep(0.6), timeout=0.3)
check("cdp: a silent browser hits the deadline",
      isinstance(val, RuntimeError) and "no DevTools reply" in str(val))

fd = os.open("/dev/null", os.O_RDONLY)  # occupy the fd the pipe is hardcoded to
try:
    C._cdp_spawn()
    val = None
except RuntimeError as e:
    val = e
os.close(fd)
check("cdp: a busy fd 3 or 4 is reported instead of clobbered",
      isinstance(val, RuntimeError) and "already open" in str(val))

md = C._ua_metadata("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/159.0.0.0 Safari/537.36")
check("cdp: client hints agree with the User-Agent: version, brands, platform, architecture",
      md["brands"][0] == {"brand": "Google Chrome", "version": "159"}
      and md["fullVersion"] == "159.0.0.0" and md["platform"] == "Linux"
      and md["architecture"] == "x86" and md["bitness"] == "64" and not md["mobile"])
md = C._ua_metadata("Mozilla/5.0 (Linux; Android 13; SM-S901B) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.6099.230 Mobile Safari/537.36")
check("cdp: an Android phone's hints say mobile and arm",
      md["platform"] == "Android" and md["mobile"] and md["architecture"] == "arm"
      and md["fullVersion"] == "120.0.6099.230")

# A browser that exits at once cannot serve the pipe: the run must fall back to
# --dump-dom. The real _run_chromium and _cdp_spawn are in the way, so the EOF
# path itself is what triggers the fallback.
C._run_chromium = REAL_RUN
fake = os.path.join(STATE, "fake-chromium")
with open(fake, "w") as fh:
    fh.write("#!/bin/sh\nexit 0\n")
os.chmod(fake, 0o755)
C.CHROMIUM = fake
C._USER_AGENT = ""  # the fake answers nothing; do not probe through it
tried, seen = [], []
real_spawn, real_cdp_spawn = C._spawn, C._cdp_spawn


def spy_cdp_spawn():
    tried.append(1)
    return real_cdp_spawn()


C._spawn = lambda cmd, timeout: (seen.append(cmd), b"<html>fallback page</html>")[1]
C._cdp_spawn = spy_cdp_spawn
html = C._run_chromium("https://example.org/page")
C._spawn, C._cdp_spawn = real_spawn, real_cdp_spawn
check("chromium: a browser that cannot serve the pipe falls back to --dump-dom",
      tried and html == "<html>fallback page</html>" and "--dump-dom" in seen[-1]
      and "--disable-blink-features=AutomationControlled" in seen[-1]
      and seen[-1][-1] == "https://example.org/page")

C.CHROMIUM = ""
err, text = call("google")
check("google: without Chromium, the error says what is missing", err and "Chromium browser" in text)

shutil.rmtree(STATE)
print(f"\n{'ALL PASSED' if fails == 0 else str(fails) + ' FAILED'}")
sys.exit(1 if fails else 0)

#!/usr/bin/env python3
"""mcp/search_chromium.py offline: Google and Bing through the lynx search server.

Stand-ins replace Chromium — one answering with pages shaped like the engines',
one speaking the DevTools pipe — so nothing here contacts a search engine or
needs a browser.
"""
import base64
import errno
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
for var in ("SEARCH_MCP_LOG", "CHROMIUM_BIN", "CHROMIUM_PROFILE"):  # never the user's browser or profile
    os.environ.pop(var, None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mcp"))
import search_chromium as C  # noqa: E402
import search_server_lynx as L  # noqa: E402

REAL_RUN = C._run_chromium  # the engine tests below replace it; the pipe tests need the real one


def script(name, body):
    path = os.path.join(STATE, name)
    with open(path, "w") as fh:
        fh.write(body)
    os.chmod(path, 0o755)
    return path


fake = script("fake-chromium", "#!/bin/sh\nexit 0\n")  # a browser that starts and exits
asked = []  # a stand-in DuckDuckGo, for the searches that hand over to it
L.BACKENDS["ddg"] = ("DuckDuckGo", lambda: None, lambda q, k: asked.append("ddg") or
                     [{"title": "From DuckDuckGo", "url": "https://example.net/", "snippet": ""}])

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
    # Google's results page as of 2026-12-16, logged out: results only behind
    # opaque /goto links
    "goto": ('<a jsname="UWckNb" href="/goto?url=CAESZwHEIkXX&amp;gsessionid=x"><h3 class="LC20lb">'
             'Sorting techniques</h3></a><cite>https://docs.python.org › howto</cite>'
             '<script nonce="n">(function(){var a=1})()</script><div>About sorting.</div><script>(fun'),
    # and its scripts, which mention consent.google.com, /sorry/ and captcha
    "scripted": ('<div>A layout this server cannot read</div><script nonce="n">'
                 '["Personalization \\u0026 cookies","https://consent.google.com/d?continue=x"];'
                 'var hasCaptchaSupport=true;if(u.indexOf("/sorry/index")>-1){}</script>'),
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


C.CHROMIUM = fake  # a stand-in: _run_chromium is replaced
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
chromium("goto")
err, text = call("google")
check("google: logged out, a result's address is Google's /goto link, shown with the site Google names",
      not err and "URL: https://www.google.com/goto?url=CAESZwHEIkXX&gsessionid=x" in text
      and "Sorting techniques" in text and "docs.python.org" in text)
check("google: a snippet holds the page's text, not its scripts, even one cut off at the end",
      "About sorting." in text and "function" not in text and "(fun" not in text)
chromium("scripted")
err, text = call("google")
with open(os.path.join(STATE, "google-pacing.json")) as fh:
    paused = json.load(fh).get("until", 0) > time.time()
check("google: a results page whose scripts mention consent.google.com, /sorry/ and captcha is "
      "taken for neither the consent page nor a CAPTCHA, and pauses nothing",
      err and "found no results in" in text and "consent" not in text and "CAPTCHA" not in text
      and not paused)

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

# ---- a page that does not load -----------------------------------------------
def browser(cmd_r, rep_w, answers):
    """A stand-in browser answering every command by its method, until the pipe closes."""
    buf = b""
    while True:
        while b"\x00" not in buf:
            chunk = os.read(cmd_r, 65536)
            if not chunk:
                return
            buf += chunk
        line, buf = buf.split(b"\x00", 1)
        msg = json.loads(line)
        reply(rep_w, {"id": msg["id"], "result": answers.get(msg["method"], {})})


cmd_r, cmd_w = os.pipe()
rep_r, rep_w = os.pipe()
t = threading.Thread(target=browser, daemon=True, args=(cmd_r, rep_w, {
    "Target.createTarget": {"targetId": "T1"}, "Target.attachToTarget": {"sessionId": "S1"},
    "Page.navigate": {"frameId": "F1", "errorText": "net::ERR_NAME_NOT_RESOLVED"}}))
t.start()
try:
    C._cdp_page(C._Cdp(cmd_w, rep_r), "https://example.org/", "")
    val = None
except Exception as e:
    val = e
os.close(cmd_w)
t.join(5)
for fd in (cmd_r, rep_r, rep_w):
    os.close(fd)
check("cdp: a page that does not load raises, rather than Chromium's error page being read",
      isinstance(val, C._Unreachable) and "ERR_NAME_NOT_RESOLVED" in str(val))

def unreachable(url):
    raise C._Unreachable("net::ERR_NAME_NOT_RESOLVED")


real_run_cdp = C._run_cdp
C._run_cdp = unreachable
C._spawn = lambda cmd, timeout: (seen.append(cmd), b"")[1]
seen.clear()
try:
    C._run_chromium("https://example.org/")
    val = None
except Exception as e:
    val = e
C._spawn, C._run_cdp = real_spawn, real_run_cdp
check("chromium: a page that does not load is not rendered a second time the --dump-dom way",
      isinstance(val, C._Unreachable) and not seen)


def fails_with(exc):
    def run(url):
        opened.append(url)
        raise exc
    C._run_chromium = run


fails_with(C._Unreachable("net::ERR_INTERNET_DISCONNECTED"))
asked.clear()
err, text = call("google,ddg")
check("google: a page that does not load hands over to the next engine",
      not err and asked == ["ddg"] and "From DuckDuckGo" in text)
err, text = call("google")
check("google: a page that does not load is reported as that, not as a changed layout",
      err and "did not load" in text and "ERR_INTERNET_DISCONNECTED" in text and "layout" not in text)

# ---- a browser that cannot run -------------------------------------------------
fails_with(OSError(errno.ENOMEM, "Cannot allocate memory"))
asked.clear()
err, text = call("google,ddg")
check("google: a browser that fails to run hands over to the next engine",
      not err and asked == ["ddg"])
err, text = call("google")
check("google: ... and the error says it was the browser, not Google or the network",
      err and "browser that reads Google's results could not run" in text)
C._run_chromium = REAL_RUN

C.CHROMIUM = os.path.join(STATE, "no-such-chromium")
before = set(os.listdir("/dev/fd"))
try:
    C._cdp_spawn()
    val = None
except OSError as e:
    val = e
check("cdp: a browser that fails to start leaves no descriptor open, so 3 and 4 stay free",
      isinstance(val, OSError) and set(os.listdir("/dev/fd")) == before)

os.environ["CHROMIUM_BIN"] = C.CHROMIUM
asked.clear()
err, text = call("google,ddg")
check("google: a CHROMIUM_BIN that is not a program is a setup error, like a missing key",
      err and "CHROMIUM_BIN" in text and "configuration problem" in text and not asked)
os.environ.pop("CHROMIUM_BIN")
C.CHROMIUM = fake

# ---- the profile keeps only its cookies ----------------------------------------
# A stand-in browser that writes what Chromium does: the query in History, Top
# Sites and the cache, a cookie, Local State and its singleton link.
writer = script("writing-chromium", r'''#!/bin/sh
for a; do case "$a" in --user-data-dir=*) d="${a#--user-data-dir=}";; esac; done
mkdir -p "$d/Default/Network" "$d/Default/Cache/Cache_Data"
echo query > "$d/Default/History"; echo query > "$d/Default/Top Sites"
echo query > "$d/Default/Cache/Cache_Data/f_000001"
echo cookie > "$d/Default/Network/Cookies"; echo state > "$d/Local State"
ln -sf host-1 "$d/SingletonLock"
''')


def files(root):
    return sorted(os.path.relpath(os.path.join(dp, f), root) for dp, _, fs in os.walk(root) for f in fs)


def browse(profile=None):
    """One run of the writer, through the profile lock as every browser run goes."""
    if profile:
        os.environ["CHROMIUM_PROFILE"] = profile
    else:
        os.environ.pop("CHROMIUM_PROFILE", None)
    C._spawn([writer, f"--user-data-dir={C._chromium_profile()}"], 10)
    return C._chromium_profile()


KEPT = sorted([C._MARKER, "Local State", os.path.join("Default", "Network", "Cookies")])
check("profile: after a run only the cookies are left: History, Top Sites and the cache are gone",
      files(browse()) == KEPT)
mine = os.path.join(STATE, "my-browser")
os.makedirs(os.path.join(mine, "Default"))
open(os.path.join(mine, "Default", "Bookmarks"), "w").close()
check("profile: a CHROMIUM_PROFILE that already held files is never emptied (it may be a real browser's)",
      {os.path.join("Default", "Bookmarks"), os.path.join("Default", "History")} <= set(files(browse(mine))))
check("profile: a CHROMIUM_PROFILE that was new is the search browser's own, emptied the same way",
      files(browse(os.path.join(STATE, "new-profile"))) == KEPT)
os.environ.pop("CHROMIUM_PROFILE", None)

# ---- opening a Google result link: one click ------------------------------------
def clicking_browser(cmd_r, rep_w, status, location, seen):
    """A stand-in browser for one click: answers the tab's setup, pauses the
    navigation at Google's answer, and ends it only once told to fail it."""
    buf, nav_id = b"", None
    while True:
        while b"\x00" not in buf:
            chunk = os.read(cmd_r, 65536)
            if not chunk:
                return
            buf += chunk
        line, buf = buf.split(b"\x00", 1)
        msg = json.loads(line)
        seen.append(msg)
        if msg["method"] == "Page.navigate":
            nav_id = msg["id"]
            reply(rep_w, {"method": "Fetch.requestPaused", "sessionId": "S1", "params": {
                "requestId": "R1", "responseStatusCode": status,
                "responseHeaders": [{"name": "Location", "value": location}] if location else []}})
            continue
        reply(rep_w, {"id": msg["id"], "result": {"Target.createTarget": {"targetId": "T1"},
                                                  "Target.attachToTarget": {"sessionId": "S1"}}
                                                 .get(msg["method"], {})})
        if msg["method"] == "Fetch.failRequest":
            reply(rep_w, {"id": nav_id, "result": {"frameId": "F1", "errorText": "net::ERR_ABORTED"}})


cmd_r, cmd_w = os.pipe()
rep_r, rep_w = os.pipe()
seen = []
t = threading.Thread(target=clicking_browser, daemon=True,
                     args=(cmd_r, rep_w, 302, "https://example.org/real", seen))
t.start()
try:
    val = C._cdp_click(C._Cdp(cmd_w, rep_r), "https://www.google.com/goto?url=T", "")
except Exception as e:
    val = e
os.close(cmd_w)
t.join(5)
for fd in (cmd_r, rep_r, rep_w):
    os.close(fd)
nav = next((m["params"] for m in seen if m["method"] == "Page.navigate"), {})
check("click: Google's redirect is read, and the request cancelled there, so the site is not contacted",
      val == (302, "https://example.org/real")
      and any(m["method"] == "Fetch.failRequest" and m["params"]["errorReason"] == "Aborted" for m in seen)
      and nav.get("referrer") == "https://www.google.com/" and nav.get("transitionType") == "link")

LINK = "https://www.google.com/goto?url=CAESZwHEIkXX&gsessionid=x"
PACING = os.path.join(STATE, "google-pacing.json")
clicks = []


def google_answers(status, location):
    def run(url, work):
        clicks.append((url, work))
        return status, location
    C._run_cdp = run


def open_link():
    try:
        return C.open_google_link(LINK)
    except Exception as e:
        return e


def pacing(reset=False):
    if reset:
        with open(PACING, "w") as fh:
            json.dump({}, fh)
    with open(PACING) as fh:
        return json.load(fh)


pacing(reset=True)
google_answers(302, "https://example.org/real")
val = open_link()
check("google link: the address Google redirects to, asked as one click that takes Google's turn",
      val == "https://example.org/real" and clicks == [(LINK, C._cdp_click)]
      and pacing().get("last", 0) > time.time() - 5)
google_answers(200, "")
val = open_link()
check("google link: Google's 'checking your request' page counts as its bot check, and pauses Google",
      isinstance(val, C.common.SearchBlocked) and "bot check" in str(val)
      and pacing().get("until", 0) - time.time() > 1700)
n = len(clicks)
val = open_link()
check("google link: nothing is opened while Google is paused",
      isinstance(val, C.common.SearchBlocked) and len(clicks) == n)
pacing(reset=True)
google_answers(302, "https://www.google.com/sorry/index?continue=x")
val = open_link()
check("google link: a redirect to Google's CAPTCHA pauses Google too",
      isinstance(val, C.common.SearchBlocked) and pacing().get("until", 0) > time.time())
pacing(reset=True)
google_answers(404, "")
val = open_link()
check("google link: any other answer is reported, without pausing Google",
      isinstance(val, C.SearchUnavailable) and not isinstance(val, C.common.SearchBlocked)
      and "expired" in str(val) and not pacing().get("until"))


def fetch(url):
    r = L.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                  "params": {"name": "web_fetch", "arguments": {"url": url}}})["result"]
    return r["isError"], r["content"][0]["text"]


google_answers(302, "https://example.org/real")
L._check_public = lambda url: None
L._probe = lambda url: (200, {"content-type": "text/html"})
L._run_lynx = lambda url, include_links=True, follow=True, headers=False: f"The page at {url}."
n = len(clicks)
os.environ["SEARCH_BACKENDS"] = "ddg,bing"
err, text = fetch(LINK)
check("web_fetch: a Google link is fetched as any address when SEARCH_BACKENDS does not name google",
      not err and len(clicks) == n and text.startswith("The page at https://www.google.com/goto"))
os.environ["SEARCH_BACKENDS"] = "bing,google"
err, text = fetch(LINK)
check("web_fetch: a Google result link is opened as one click, then the page behind it read with lynx",
      not err and text.startswith("(Google's link leads to https://example.org/real)")
      and "The page at https://example.org/real." in text)
n = len(clicks)
err, text = fetch("https://example.com/x")
check("web_fetch: any other address opens no browser",
      not err and len(clicks) == n and "The page at https://example.com/x." in text)

C.CHROMIUM = ""
err, text = call("google")
check("google: without Chromium, the error says what is missing", err and "Chromium browser" in text)

shutil.rmtree(STATE)
print(f"\n{'ALL PASSED' if fails == 0 else str(fails) + ' FAILED'}")
sys.exit(1 if fails else 0)

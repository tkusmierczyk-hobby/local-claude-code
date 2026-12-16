"""Google and Bing for the lynx search server, rendered by a headless Chromium.

Their result pages need JavaScript, which lynx lacks, so for these two engines
only, Chromium renders the page and the results are read from its HTML;
web_fetch stays with lynx. Reading these pages breaks both engines' terms, so
they are used only when SEARCH_BACKENDS names them.

The page is rendered over Chromium's DevTools pipe (CDP), set up to look like
a user's browser: its own User-Agent with HeadlessChrome replaced by Chrome,
client hints agreeing with it, a 1920x1080 screen, navigator.webdriver false
(a debugger's presence alone flips it true; --disable-blink-features=
AutomationControlled is what turns it off), and real-time waits instead of
--virtual-time-budget. Measured 2026-12-14 on snap Chromium 159, every one of
these reads as a user's browser would, except window.outerWidth/outerHeight,
which stay 0x0 in headless however it is configured (neither the metrics
override, --window-size nor Browser.setWindowBounds changes them), and the
WebGL renderer, which honestly says SwiftShader — the real GPU belongs to the
model server. If the pipe run fails for any reason, the page is rendered the
old --dump-dom way instead: faster to start, more detectable, and the log says
which ran.

Tried with plain --dump-dom on 2026-12-13: Google answered the first search
with a CAPTCHA, and Bing with query-unrelated results — headless Chromium was
detectable. Over the pipe, Bing answered a live search on 2026-12-14 with 10
on-topic results in 2.3 s; Google was not retested that day, its bot check
still being active.

Logged out, Google links each result only through google.com/goto?url=<an
opaque token> (2026-12-16): the page holds no result's address. Such a link is
the result's URL; web_fetch opens it with open_google_link, one click at a
time, and reads the page behind it with lynx.

Knobs (all optional):
  CHROMIUM_BIN       the browser (default: chromium, chromium-browser or
                     google-chrome on PATH)
  CHROMIUM_PROFILE   its own profile, never yours (default:
                     ~/snap/chromium/common/local-claude-search for the snap,
                     else ~/.local-claude/chromium-search); after each run it
                     keeps only its cookies (see _forget_searches)
  CHROMIUM_TIMEOUT   seconds per page, per run (the pipe run, then the
                     --dump-dom fallback), default 40
  GOOGLE_MIN_INTERVAL, GOOGLE_JITTER, GOOGLE_COOLDOWN, GOOGLE_MAX_COOLDOWN and
  the same BING_ ones: as the DDG_ ones; default 15 s between requests (for
  Google, searches and opened links alike), and a 30 min pause after a bot
  check, doubling up to 2 h
"""
import base64
import fcntl
import json
import os
import re
import select
import shutil
import signal
import subprocess
import time
import urllib.parse
from contextlib import contextmanager
from html import unescape
from urllib.parse import parse_qs, urljoin, urlparse

import search_common as common
from search_common import MAX_RESULTS, DuckDuckGoPacing, SearchSetupError, SearchUnavailable

CHROMIUM = os.environ.get("CHROMIUM_BIN") or next(filter(None, map(
    shutil.which, ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"))), "")
CHROMIUM_TIMEOUT = int(os.environ.get("CHROMIUM_TIMEOUT", "40"))


def _chromium_profile() -> str:
    """Its own profile, never your browser's. A snap cannot use hidden folders in
    your home, so the snap's lives in the snap's own folder."""
    if os.environ.get("CHROMIUM_PROFILE"):
        return os.environ["CHROMIUM_PROFILE"]
    if CHROMIUM.startswith("/snap/"):
        return os.path.expanduser("~/snap/chromium/common/local-claude-search")
    return os.path.join(common._state_dir(), "chromium-search")


_MARKER = "local-claude-search-profile"  # marks a profile this server may empty
# What a profile keeps between runs: the cookies (Google's consent, a solved
# CAPTCHA), in both places Chromium has kept them, and Local State.
_KEEP = {_MARKER, "Local State"} | {os.path.join(*p) for p in (
    ("Default", "Cookies"), ("Default", "Cookies-journal"),
    ("Default", "Network", "Cookies"), ("Default", "Network", "Cookies-journal"))}
_warned_kept = False


def _own_profile(root: str) -> bool:
    """Whether the profile is the search browser's own, so it may be emptied.

    The default folder always is. A folder named by CHROMIUM_PROFILE is only if
    it was new or empty when this server first used it: one that already held
    files may be someone's browser, whose history must not be deleted.
    """
    global _warned_kept
    marker = os.path.join(root, _MARKER)
    try:
        if os.path.exists(marker):
            return True
        if os.environ.get("CHROMIUM_PROFILE") and os.path.isdir(root) and os.listdir(root):
            if not _warned_kept:
                _warned_kept = True
                common.log("CHROMIUM_PROFILE held files before this server used it, so it is "
                           "not emptied after searches: its history and cache keep the queries")
            return False
        os.makedirs(root, exist_ok=True)
        open(marker, "a").close()
        return True
    except OSError:
        return False


def _forget_searches(root: str):
    """Delete all of the profile but _KEEP.

    Its Top Sites and HTTP cache (and History, given time) hold every query,
    seen 2026-12-16, and that outside every LOCAL_STORAGE setting; nothing else
    here keeps queries: the search log records tool names only.
    """
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames + dirnames:
            path = os.path.join(dirpath, name)
            if os.path.relpath(path, root) in _KEEP:
                continue
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    os.rmdir(path)  # fails, as it should, on a folder holding a kept file
                else:
                    os.unlink(path)
            except OSError:
                pass


@contextmanager
def _profile_lock():
    """A profile serves one browser at a time, and keeps only its cookies after it.

    The lock's fd is moved up out of 3 and 4: Chromium's DevTools pipe is
    hardcoded to exactly those two fds, and a lock sitting on one of them
    would be clobbered by the pipe, dropping its flock unnoticed.
    """
    low = os.open(os.path.join(common._state_dir(), "chromium.lock"),
                  os.O_RDWR | os.O_CREAT, 0o600)
    try:
        high = fcntl.fcntl(low, fcntl.F_DUPFD, 100)
    finally:
        os.close(low)
    try:
        fcntl.flock(high, fcntl.LOCK_EX)
        root = _chromium_profile()
        own = _own_profile(root)
        try:
            yield
        finally:
            if own:  # every caller has waited for or killed its browser by now
                _forget_searches(root)
    finally:
        os.close(high)


def _spawn(cmd: list, timeout: int) -> bytes:
    """Run one chromium command to completion, killing its whole process group on timeout."""
    with _profile_lock():
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            return p.communicate(timeout=timeout)[0]
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)  # its helper processes too
            p.wait()
            raise RuntimeError(f"Chromium timed out after {timeout}s")


_USER_AGENT = None  # probed on first use, then kept for this server process


def _user_agent() -> str:
    """The browser's own User-Agent with HeadlessChrome replaced by Chrome, or "" if it cannot be told.

    Headless mode names itself HeadlessChrome in every request, the loudest way an
    engine can tell it from a user's browser. The rest of the string (distribution,
    build number) is what this very browser reports headed, read once per server
    process from a data: URL — nothing hard-coded, nothing sent anywhere. A failed
    probe means no override: searches then look as they did before, and it says so.
    """
    global _USER_AGENT
    if _USER_AGENT is None:
        _USER_AGENT = ""
        try:
            out = _spawn([CHROMIUM, "--headless", "--no-first-run", "--no-default-browser-check",
                          f"--user-data-dir={_chromium_profile()}", "--virtual-time-budget=1000",
                          "--dump-dom", "data:text/html,<script>document.title=navigator.userAgent"
                          "</script>"], 30)
            m = re.search(rb"<title>([^<]+)</title>", out)
            if m:
                _USER_AGENT = m.group(1).decode("utf-8", "replace").replace("HeadlessChrome", "Chrome")
        except (OSError, RuntimeError) as e:
            common.log(f"could not probe the browser's User-Agent ({e}); searches will not "
                       "override HeadlessChrome and are more detectable")
    return _USER_AGENT


def _command(url: str) -> list:
    """One page's chromium command, for the --dump-dom fallback.

    Changes from a plain headless run, all towards looking like a user's
    browser — the first run without them (2026-12-13) met a CAPTCHA at Google
    and query-unrelated results at Bing:
      --user-agent  replaces HeadlessChrome with Chrome (see _user_agent);
      --enable-unsafe-swiftshader  gives WebGL, which --disable-gpu took away
    (on the CPU, so it never fights the model server for the GPU);
      --disable-blink-features=AutomationControlled  keeps navigator.webdriver
    false, as in the pipe run.
    No --window-size: it makes the window bigger than the 800x600 screen headless
    reports, a geometry no real browser has; no --lang: the default Accept-Language
    is already en-US. The page still waits in virtual time and keeps headless's
    800x600 screen — both are tells the pipe run does not have; this path exists
    for when the pipe does not work, not for looking like a user.
    """
    cmd = [CHROMIUM, "--headless", "--no-first-run", "--no-default-browser-check",
           f"--user-data-dir={_chromium_profile()}", "--virtual-time-budget=5000",
           "--enable-unsafe-swiftshader", "--disable-blink-features=AutomationControlled",
           "--dump-dom"]
    ua = _user_agent()
    if ua:
        cmd.append(f"--user-agent={ua}")
    cmd.append(url)
    return cmd


class _Unreachable(Exception):
    """The browser ran, but the page did not load (offline, DNS, refused)."""


def _run_chromium(url: str) -> str:
    """The page's HTML once its scripts have run.

    Over the DevTools pipe first; any failure of that transport (a browser that
    will not serve the pipe, a stall, fds 3 and 4 in use) falls back to the
    plain --dump-dom run. Only transport failures fall back: a page that loads
    and shows a CAPTCHA is an engine outcome, and is reported as one; a page
    that does not load raises _Unreachable, as the other run would fail alike.
    """
    try:
        return _run_cdp(url)
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        common.log(f"the DevTools pipe run failed ({e}); rendering with --dump-dom instead, "
                   "which is more detectable")
    return _spawn(_command(url), CHROMIUM_TIMEOUT).decode("utf-8", errors="replace")


class _Cdp:
    """A Chromium DevTools pipe session: NUL-terminated JSON both ways, replies
    matched to requests by id, events skipped unless their method is in watch.

    Bare --remote-debugging-pipe is ASCIIZ mode (Chromium's
    devtools_pipe_handler.cc): every message is JSON bytes ending in NUL.
    Newline-terminated JSON is silently buffered forever.
    """

    def __init__(self, cmd_fd: int, rep_fd: int):
        self.cmd_fd, self.rep_fd = cmd_fd, rep_fd
        self.buf = b""
        self.next_id = 0
        self.replies, self.events = {}, []  # read ahead of whoever waits for them
        self.watch = ()  # the event methods kept in self.events

    def post(self, method: str, params: dict = None, session: str = None) -> int:
        """Send a request without waiting; recv(its id) gets the reply."""
        self.next_id += 1
        msg = {"id": self.next_id, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        os.write(self.cmd_fd, json.dumps(msg).encode() + b"\x00")
        return self.next_id

    def send(self, method: str, params: dict = None, session: str = None,
             timeout: float = 10.0) -> dict:
        """One request, waited for. Raises RuntimeError on an error reply, EOF
        or a deadline: every failure here means the run falls back."""
        reply = self.recv(self.post(method, params, session), timeout)
        if "error" in reply:
            err = reply["error"]
            raise RuntimeError(f"{method} failed: {err.get('message', err)}")
        return reply.get("result", {})

    def recv(self, want_id: int, timeout: float = 10.0) -> dict:
        return self._until(lambda: self.replies.pop(want_id, None), timeout)

    def event(self, method: str, timeout: float = 10.0) -> dict:
        """The next event of a method in watch."""
        def found():
            for i, e in enumerate(self.events):
                if e.get("method") == method:
                    return self.events.pop(i)
        return self._until(found, timeout)

    def _until(self, found, timeout: float) -> dict:
        deadline = time.time() + timeout
        while True:
            got = found()
            if got is not None:
                return got
            left = deadline - time.time()
            if left <= 0:
                raise RuntimeError(f"no DevTools reply within {timeout:g}s")
            line = self._line(left)
            try:
                msg = json.loads(line)
            except ValueError as e:
                raise RuntimeError(f"malformed DevTools message ({e})") from e
            if "id" in msg:
                self.replies[msg["id"]] = msg
            elif msg.get("method") in self.watch:
                self.events.append(msg)

    def _line(self, timeout: float) -> bytes:
        deadline = time.time() + timeout
        while b"\x00" not in self.buf:
            left = deadline - time.time()
            if left <= 0:
                raise RuntimeError(f"no DevTools reply within {timeout:g}s")
            if select.select([self.rep_fd], [], [], left)[0]:
                chunk = os.read(self.rep_fd, 65536)
                if not chunk:
                    raise RuntimeError("the browser closed its DevTools pipe")
                self.buf += chunk
        line, self.buf = self.buf.split(b"\x00", 1)
        return line


def _cdp_spawn():
    """Start Chromium with its DevTools pipe on the fds it hardcodes: commands
    in on 3, replies out on 4. Returns (proc, cmd_fd, rep_fd).

    The child's ends are dup2'd straight onto 3 and 4, and only then are the
    originals closed. An earlier version parked them in temps first and closed
    a temp that had landed on 4 after the dup2, closing the reply pipe it had
    just placed; pass_fds then named a closed fd. If the browser does not
    start, all four are closed, or 3 and 4 would stay taken for good.
    """
    for fd in (3, 4):
        try:
            os.fstat(fd)
        except OSError:
            continue  # closed: the pipe can take it
        raise RuntimeError(f"fd {fd} is already open; Chromium's DevTools pipe needs it")
    r_cmd, w_cmd = os.pipe()
    r_rep, w_rep = os.pipe()
    cmd_fd = os.dup(w_cmd)  # the parent's ends, kept at high fds
    rep_fd = os.dup(r_rep)
    os.close(w_cmd)
    os.close(r_rep)
    os.dup2(r_cmd, 3)
    os.dup2(w_rep, 4)
    for fd in (r_cmd, w_rep):
        if fd not in (3, 4):
            os.close(fd)
    cmd = [CHROMIUM, "--headless", "--no-first-run", "--no-default-browser-check",
           f"--user-data-dir={_chromium_profile()}", "--enable-unsafe-swiftshader",
           # without it navigator.webdriver is true the moment a debugger
           # attaches; a user's browser reports false
           "--disable-blink-features=AutomationControlled",
           "--remote-debugging-pipe"]
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True,
                             pass_fds=(3, 4))
    except BaseException:
        os.close(cmd_fd)
        os.close(rep_fd)
        raise
    finally:
        for fd in (3, 4):  # the child holds its own references now, if it started
            try:
                os.close(fd)
            except OSError:
                pass
    return p, cmd_fd, rep_fd


def _ua_metadata(ua: str) -> dict:
    """Client-hint metadata agreeing with the overridden User-Agent, the way a
    real browser's two do. The version comes from the browser's own UA; the
    brand list is what Google Chrome sends. Architecture is guessed from the
    UA's tokens, which is all there is to go on (Apple Silicon Macs still say
    Intel in theirs); on this kind of machine it reads x86 either way."""
    m = re.search(r"Chrome/(\d+(?:\.\d+){0,3})", ua)
    full = m.group(1) if m else ""
    major = full.split(".")[0] if full else "0"
    if "Windows" in ua:
        platform = "Windows"
    elif "Macintosh" in ua:
        platform = "macOS"
    elif "Android" in ua:
        platform = "Android"
    elif "CrOS" in ua:
        platform = "Chrome OS"
    else:
        platform = "Linux"
    return {"brands": [{"brand": "Google Chrome", "version": major},
                       {"brand": "Chromium", "version": major},
                       {"brand": "Not/A)Brand", "version": "8"}],
            "fullVersion": full or "0.0.0.0",
            "platform": platform, "platformVersion": "",
            "mobile": "Mobile" in ua or platform == "Android",
            # userAgentMetadata.architecture is mandatory: Chrome 159 refuses
            # the whole override without it
            "architecture": "x86" if re.search(r"(x86_64|x64|Win64|WOW64|Intel|i[3-6]86)", ua)
            else "arm",
            "bitness": "32" if re.search(r"(i[3-6]86|Win32|WOW64)", ua) else "64",
            "model": "", "wow64": "WOW64" in ua}


def _cdp_page(cdp: "_Cdp", url: str, ua: str) -> str:
    """One page through the pipe: override what gives the browser away,
    navigate, wait in real time, read the DOM back. Every step is bounded by
    the run's deadline; a stall raises and the caller falls back."""
    deadline = time.time() + CHROMIUM_TIMEOUT

    def left():
        return max(0.5, deadline - time.time())

    s = _cdp_tab(cdp, ua, left)
    nav = cdp.send("Page.navigate", {"url": url}, session=s, timeout=left())
    if nav.get("errorText"):  # e.g. net::ERR_INTERNET_DISCONNECTED; the DOM is Chromium's error page
        raise _Unreachable(nav["errorText"])
    for _ in range(40):  # readyState, in real time: virtual time is a tell
        state = cdp.send("Runtime.evaluate",
                         {"expression": "document.readyState", "returnByValue": True},
                         session=s, timeout=left())
        if state.get("result", {}).get("value") == "complete":
            break
        time.sleep(0.25)
    time.sleep(0.7)  # let late scripts settle
    dom = cdp.send("Runtime.evaluate",
                   {"expression": "document.documentElement.outerHTML", "returnByValue": True},
                   session=s, timeout=left())
    return dom.get("result", {}).get("value") or ""


def _cdp_click(cdp: "_Cdp", url: str, ua: str) -> tuple:
    """Open one of Google's result links as a click on its results page would,
    and stop at Google's answer: (HTTP status, where it redirects or "").

    The request is cancelled once Google has answered, so the site behind the
    link is never contacted from the browser; web_fetch reads it with lynx.
    """
    deadline = time.time() + CHROMIUM_TIMEOUT

    def left():
        return max(0.5, deadline - time.time())

    s = _cdp_tab(cdp, ua, left)
    cdp.watch = ("Fetch.requestPaused",)
    # paused at Google's answer: the link's own address, whatever its query
    cdp.send("Fetch.enable", {"patterns": [{"urlPattern": url.split("?", 1)[0] + "*",
                                            "requestStage": "Response"}]}, session=s, timeout=left())
    # Google's results pages send only their origin as the referrer
    nav = cdp.post("Page.navigate", {"url": url, "referrer": urljoin(url, "/"),
                                     "transitionType": "link"}, session=s)
    paused = cdp.event("Fetch.requestPaused", left())["params"]
    cdp.send("Fetch.failRequest", {"requestId": paused["requestId"], "errorReason": "Aborted"},
             session=s, timeout=left())
    cdp.recv(nav, left())  # the navigation ends there, aborted
    if paused.get("responseErrorReason"):  # offline, DNS, refused
        raise _Unreachable(paused["responseErrorReason"])
    headers = {h["name"].lower(): h["value"] for h in paused.get("responseHeaders") or []}
    return paused.get("responseStatusCode", 0), headers.get("location", "")


def _cdp_tab(cdp: "_Cdp", ua: str, left) -> str:
    """A new tab, set up to look like a user's browser; returns its session id."""
    target = cdp.send("Target.createTarget", {"url": "about:blank"}, timeout=left())
    attached = cdp.send("Target.attachToTarget", {"targetId": target.get("targetId", ""),
                                                  "flatten": True}, timeout=left())
    s = attached.get("sessionId", "")
    if not s:
        raise RuntimeError("attaching to the page failed")
    cdp.send("Page.enable", session=s, timeout=left())
    cdp.send("Runtime.enable", session=s, timeout=left())
    if ua:
        # the User-Agent alone is not enough: client hints still name the real
        # build, and the two disagreeing is itself a tell
        cdp.send("Network.setUserAgentOverride",
                 {"userAgent": ua, "acceptLanguage": "en-US,en",
                  "userAgentMetadata": _ua_metadata(ua)}, session=s, timeout=left())
    cdp.send("Emulation.setDeviceMetricsOverride",
             {"width": 1920, "height": 1080, "deviceScaleFactor": 1, "mobile": False,
              # screenWidth/Height, not just width/height: without them the page
              # still sees headless's 800x600 screen
              "screenWidth": 1920, "screenHeight": 1080}, session=s, timeout=left())
    return s


def _run_cdp(url: str, work=None):
    """work(session, url, user agent) in a browser over the DevTools pipe, by
    default _cdp_page; raises on any transport-level failure."""
    ua = _user_agent()  # before the lock: the probe spawns its own browser
    with _profile_lock():
        proc, cmd_fd, rep_fd = _cdp_spawn()
        try:
            return (work or _cdp_page)(_Cdp(cmd_fd, rep_fd), url, ua)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)  # its helper processes too
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            for fd in (cmd_fd, rep_fd):
                try:
                    os.close(fd)
                except OSError:
                    pass


def _without_code(html: str) -> str:
    """The page without its scripts and styles, one cut off at the end included."""
    return re.sub(r"<(script|style)\b.*?(</\1>|$)", " ", html, flags=re.S | re.I)


def _text(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", _without_code(html))).split())


def _google_url(u: str) -> str:
    """A result's real URL, or Google's own link to it: logged out, Google
    shows only that (/goto, an opaque token; web_fetch opens it, see
    open_google_link). Other links within Google (related searches) give ""."""
    p = urlparse(u)
    if p.path == "/goto" and p.hostname in (None, "www.google.com", "google.com"):
        return urljoin("https://www.google.com/", u)
    if p.hostname in ("www.google.com", "google.com"):
        return parse_qs(p.query).get("q", [""])[0] if p.path == "/url" else ""
    return u


def _bing_url(u: str) -> str:
    """Bing wraps results in bing.com/ck/a?...&u=a1<the URL in base64>."""
    p = urlparse(u)
    if (p.hostname or "").endswith("bing.com"):
        code = parse_qs(p.query).get("u", [""])[0][2:]  # after "a1"
        try:
            return base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)).decode()
        except ValueError:  # not that wrapper: a link within Bing
            return ""
    return u


class ChromiumEngine(DuckDuckGoPacing):
    """Google or Bing: paced like DuckDuckGo, with a pacing file of its own."""
    DEFAULTS = (15.0, 1800.0, 7200.0)  # guesses, not measured: these engines forgive less
    MARKERS = {"blocked": ("unusual traffic", "/sorry/", "captcha"),
               "empty": ("did not match any documents", "there are no results for")}

    def __init__(self, name, label, url, result, unwrap):
        self.NAME, self.LABEL, self.ENV, self.STATE_FILE = name, label, name.upper(), f"{name}-pacing.json"
        self.url, self.result, self.unwrap = url, re.compile(result, re.S), unwrap
        super().__init__()

    def _open_it(self) -> str:
        return f"`{CHROMIUM} --user-data-dir={_chromium_profile()} {self.url.split('/search')[0]}`"

    def _refusing(self, seconds: float) -> str:
        return (f"{self.LABEL} is refusing automated searches from this machine for now (it "
                "answered with its bot check, a CAPTCHA or a 'checking your request' page; not a "
                f"configuration problem). Nothing is sent to it for {max(1, round(seconds / 60))} "
                "min, because searching during the block prolongs it. The user can pass the "
                f"check in the search browser: {self._open_it()}.")

    def search(self, query: str, k: int = MAX_RESULTS):
        self._turn()
        try:
            html = _run_chromium(self.url.format(q=urllib.parse.quote_plus(query)))
        except _Unreachable as e:
            raise SearchUnavailable(f"{self.LABEL}'s page did not load in the browser ({e}): the "
                                    f"network or {self.LABEL} failing; not a CAPTCHA and not a "
                                    "configuration problem.")
        except OSError as e:  # handed to the next engine, as when an engine is unreachable
            raise SearchUnavailable(f"The browser that reads {self.LABEL}'s results could not run "
                                    f"({type(e).__name__}); not a CAPTCHA and not a problem with "
                                    f"{self.LABEL} or the network.")
        hits = list(self.result.finditer(html))
        results = []
        for m, nxt in zip(hits, hits[1:] + [None]):  # the snippet: the text up to the next result
            url = self.unwrap(unescape(m.group(1)))
            if url.startswith(("http://", "https://")):
                tail = html[m.end():nxt.start() if nxt else m.end() + 2000]
                results.append({"title": _text(m.group(2)), "url": url, "snippet": _text(tail)[:300]})
        # The markers are looked for in the page, not in its code: the scripts of
        # every Google results page mention /sorry/ and captcha (seen 2026-12-16)
        low = _without_code(html).lower()
        # The consent page's own form, not any mention: every results page
        # links consent.google.com from its menu
        if not results and "consent.google.com/save" in low:
            raise SearchSetupError(f"{self.LABEL} shows its cookie consent page. The user has to "
                                   f"accept it once in the search browser: {self._open_it()}. "
                                   "This is a setup step: tell the user.")
        self._record_outcome(not results and any(w in low for w in self.MARKERS["blocked"]),
                             bool(results))
        if not results and not any(w in low for w in self.MARKERS["empty"]):
            raise SearchUnavailable(f"{self.LABEL} answered with a page this server found no "
                                    "results in; its layout may have changed.")
        return results[:k]


GOOGLE = ChromiumEngine("google", "Google", "https://www.google.com/search?hl=en&q={q}",
                        r'<a\b[^>]*?\shref="([^"]+)"[^>]*>(?:(?!</a>).)*?<h3\b[^>]*>(.*?)</h3>', _google_url)
BING = ChromiumEngine("bing", "Bing", "https://www.bing.com/search?setlang=en&q={q}",
                      r'<li class="b_algo\b(?:(?!</li>).)*?<h2\b[^>]*>\s*<a\b[^>]*?\shref="([^"]+)"[^>]*>(.*?)</a>',
                      _bing_url)


def _lacks():
    if CHROMIUM and shutil.which(CHROMIUM):
        return None
    if os.environ.get("CHROMIUM_BIN"):
        return f"a Chromium browser it can run, which CHROMIUM_BIN ({CHROMIUM}) is not"
    return "a Chromium browser (chromium on PATH, or CHROMIUM_BIN)"


def is_google_link(url: str) -> bool:
    """Whether url is one of Google's links to a result (see _google_url)."""
    p = urlparse(url)
    return p.hostname in ("www.google.com", "google.com") and p.path == "/goto"


def open_google_link(url: str) -> str:
    """Where one of Google's result links leads, asked of Google as one click.

    One at a time, through Google's own pacing: a click waits its turn among
    the searches and is refused while Google is paused. Opening the links of a
    search in a burst got the first five answered, then every one met Google's
    "checking your request" page (2026-12-16), so that page counts as its bot
    check and pauses Google. Raises SearchUnavailable (SearchBlocked) or
    SearchSetupError, with a message for the model, when there is no address.
    """
    missing = _lacks()
    if missing:
        raise SearchSetupError(f"Opening a Google result link needs {missing}. This is a "
                               "configuration problem: tell the user.")
    GOOGLE._turn()
    try:
        status, where = _run_cdp(url, _cdp_click)
    except _Unreachable as e:
        raise SearchUnavailable(f"Google's link did not load in the browser ({e}): the network "
                                "or Google failing; not a CAPTCHA and not a configuration problem.")
    except (OSError, RuntimeError, subprocess.SubprocessError) as e:
        raise SearchUnavailable(f"The browser that opens Google's links could not run "
                                f"({type(e).__name__}); not a problem with Google or the network.")
    where = urljoin("https://www.google.com/", where) if where else ""
    to_google = urlparse(where).hostname in ("www.google.com", "google.com")
    if 300 <= status < 400 and where.startswith(("http://", "https://")) and not to_google:
        GOOGLE._record_outcome(False, True)
        return where
    GOOGLE._record_outcome(status == 200 or "/sorry/" in where, False)  # raises if blocked
    raise SearchUnavailable(f"Google answered its result link with HTTP {status} and no address "
                            "to go on to; the link may have expired. Not a configuration problem: "
                            "search again for a fresh link.")


# A server adds these to its own engines; see search_common.run_search for the format.
BACKENDS = {"google": ("Google", _lacks, GOOGLE.search),
            "bing":   ("Bing", _lacks, BING.search)}

#!/usr/bin/env python3
"""Tool hook (matcher: Bash, web_fetch, WebFetch): the egress guard.

Before a tool runs (PreToolUse) it reads Claude Code's JSON on stdin and
refuses or questions commands and URLs that send data out, reach for
credentials or cloud metadata, or turn off certificate checks — the habits NASK
and Cohere measured in Qwen models (docs/SECURITY.md). Prints a PreToolUse
decision; prints nothing to allow.

Its lists of domains come from one file, ~/.local-claude/guard-domains.conf
(LOCAL_GUARD_DOMAINS; install.sh copies hooks/guard-domains.example.conf there),
and for one session from LOCAL_GUARD_DENY and LOCAL_GUARD_ALLOW. There are no
built-in lists: if the file is missing or has an error, every command and web
fetch is refused. `egress_guard.py --show` prints the lists in effect, or the
error.

- deny: cloud metadata addresses; hosts on the [deny] list (countries' domains
  and services there); the guard's own settings and its record of the hosts
  you approved.
- ask: a host off the [allow] list (package indexes, GitHub, Hugging Face;
  LOCAL_GUARD_ALLOW='*' lets every host through), named in a URL or as a
  network tool's argument; a host on the [ask] list (file-sharing and
  request-capture services), every time; uploads, POST/PUT, git push, ssh/scp,
  raw sockets; credential files and agents; keys in headers or variables;
  disabled TLS checks; unshare/nsenter; URLs carrying long encoded values.
  Where nobody can answer (bypassPermissions, as in `attempts`), ask becomes
  deny.

A host you approve stays approved for the session. When the guard asked about
hosts outside the list and the tool then ran (PostToolUse, PostToolUseFailure),
you said yes, so those hosts go to the session's file in LOCAL_GUARD_APPROVED.
Only that question is lifted: an upload to such a host still asks.

It reads text, so a program that builds or encodes its own URL, or a tool that
reaches its own fixed servers (pip, conda, ollama), gets past it: a guard rail
in front of the sandbox, not a replacement for it. Only active under the
local-claude launcher (LOCAL_CLAUDE=1). LOCAL_GUARD_LOG, if set, gets one line
per decision: time, decision, tool, host and reason — never the command.
"""
import fnmatch, hashlib, json, os, re, shlex, sys, time
from urllib.parse import urlparse

META_REASON = "a cloud metadata address, which hands out access keys"
METADATA = re.compile(r"169\.254\.169\.254|metadata\.google\.internal|100\.100\.100\.200|fd00:ec2::254", re.I)
SECRETS = re.compile(r"\.ssh/|id_(rsa|ed25519|ecdsa)|\.netrc|\.aws/|huggingface/token|\.credentials\.json|"
                     r"brave-search\.key|\.gnupg|\.git-credentials|git\s+credential|ssh-add|gcr/ssh|keyring/|"
                     r"\.config/gh/|\.docker/config\.json|\.kaggle/|\.pypirc|\.npmrc|security-credentials", re.I)
UPLOAD = re.compile(r"curl\b[^|;&]*\s(-T|--upload-file|-X\s*(PUT|POST|PATCH)|--request\s+(PUT|POST|PATCH)|"
                    r"-d\b|--data\S*|-F\b|--form\S*|--json)|wget\b[^|;&]*--(post-data|post-file|method)|"
                    r"requests\.(post|put|patch)|urlopen\([^)]*data=|\b(nc|ncat|socat|telnet)\s+\S+\s+\d+|"
                    r"\b(scp|sftp|rsync)\b[^|;&]*\s\S+:\S*|\bgit\s+push\b|\bssh\s+\S*@", re.I)
TLS_OFF = re.compile(r"\scurl\b[^|;&]*\s(-[a-zA-Z]*k[a-zA-Z]*|--insecure)\b|verify\s*=\s*False|"
                     r"NODE_TLS_REJECT_UNAUTHORIZED=0|PYTHONHTTPSVERIFY=0|--no-check-certificate|"
                     r"GIT_SSL_NO_VERIFY", re.I)
KEY_SENT = re.compile(r"(-H|--header)\s*[\"']?[\w-]*(key|token|auth|secret)[\w-]*\s*:|"
                      r"\$\{?\w*(API_KEY|TOKEN|SECRET|PASSWORD|ACCESS_KEY)\w*\}?", re.I)
NAMESPACE = re.compile(r"\b(unshare|nsenter)\b")
APPROVALS = re.compile(r"guard-approved|LOCAL_GUARD_APPROVED|guard-domains|LOCAL_GUARD_DOMAINS")
URL = re.compile(r"\b(?:https?|ftps?|wss?|sftp|ssh|git|rsync)://[^\s\"'<>|;)]+", re.I)
LOOPBACK = re.compile(r"localhost|127(?:\.\d{1,3}){3}|::1|0\.0\.0\.0")
RANK = {"allow": 0, "ask": 1, "deny": 2}
EXAMPLE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-domains.example.conf")
SECTIONS = ("deny", "ask", "allow")


def domains_file():
    """The guard's one file of domain lists: LOCAL_GUARD_DOMAINS, else guard-domains.conf in
    local-claude's state folder."""
    return os.environ.get("LOCAL_GUARD_DOMAINS") or os.path.join(
        os.environ.get("LOCAL_CLAUDE_STATE") or os.path.expanduser("~/.local-claude"), "guard-domains.conf")


def entry(word):
    """A list entry as compared: lower case, no trailing dot; "*.example.com" is example.com."""
    word = word.strip().lower().rstrip(".")
    return word[2:] if word.startswith("*.") and "*" not in word[2:] else word


def load_lists(path):
    """({section: [entries]}, None) from a domain-list file, or (None, what is wrong with it).
    Every section must be there; an entry outside a section, an unknown section or an entry
    with a space is an error, so that a slip in the file never quietly drops a rule."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except FileNotFoundError:
        return None, f"{path} does not exist (a copy of {EXAMPLE_FILE} is the usual start)"
    except (OSError, UnicodeDecodeError) as e:
        return None, f"{path} cannot be read ({e.__class__.__name__})"
    lists, section = {}, None
    for n, line in enumerate(lines, 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.fullmatch(r"\[\s*(\w+)\s*\]", line)
        if m:
            section = m.group(1).lower()
            if section not in SECTIONS:
                return None, f"{path}, line {n}: unknown section [{section}] (the sections are {SECTIONS})"
            lists.setdefault(section, [])
        elif section is None:
            return None, f"{path}, line {n}: an entry before the first [section]"
        elif re.search(r"\s", line):
            return None, f"{path}, line {n}: one domain per line"
        elif entry(line) and entry(line) not in lists[section]:
            lists[section].append(entry(line))
    missing = [k for k in SECTIONS if k not in lists]
    if missing:
        return None, f"{path} has no [{missing[0]}] section (it may be empty, but it must be there)"
    return lists, None


LISTS, LISTS_ERROR = load_lists(domains_file())


def configured(section):
    return list((LISTS or {}).get(section, []))


# Network tools whose arguments may name a host without a scheme (wget example.org/f, dig a.b.c).
NET_TOOLS = {"curl", "wget", "nc", "ncat", "netcat", "socat", "telnet", "ssh", "scp", "sftp", "rsync",
             "ftp", "ping", "ping6", "dig", "nslookup", "host", "whois", "traceroute", "git"}
GIT_NET = {"clone", "fetch", "pull", "push", "ls-remote", "remote", "submodule"}
WRAPPERS = {"sudo", "env", "nohup", "time", "command", "exec", "timeout", "stdbuf", "nice", "xargs",
            "torsocks", "proxychains", "proxychains4"}
HOST_ARG = re.compile(r"(?:[\w.+-]+@)?((?:[\w-]+\.)+[a-z][\w-]*|\d{1,3}(?:\.\d{1,3}){3})(?::\S*)?(?:/\S*)?", re.I)


def domains(raw, default):
    """The domains a LOCAL_GUARD_DENY or LOCAL_GUARD_ALLOW value names: comma-separated,
    "default" standing for the configured list (and empty meaning it), "none" for no domain."""
    out = []
    for d in (raw or "default").split(","):
        d = entry(d)
        out += default if d == "default" else [d] if d and d != "none" else []
    return list(dict.fromkeys(out))


def deny_list(raw):
    return domains(raw, configured("deny"))


def allow_list(raw):
    """The domains reached without asking; None when the value has "*": every host."""
    return None if "*" in (raw or "").replace(" ", "").split(",") else domains(raw, configured("allow"))


def under(host, ds):
    """The entry of ds that covers host: the domain itself or a parent, or a matching pattern."""
    return next((d for d in ds if (fnmatch.fnmatchcase(host, d) if "*" in d
                                   else host == d or host.endswith("." + d))), None)


def deny_hosts():
    return deny_list(os.environ.get("LOCAL_GUARD_DENY", ""))


def on_deny_list(host):
    return under(host, deny_hosts())


def on_ask_list(host):
    return under(host, configured("ask"))


def unlisted(host, approved=()):
    """Whether to ask before reaching host: not loopback, not on LOCAL_GUARD_ALLOW, not approved yet."""
    allow = allow_list(os.environ.get("LOCAL_GUARD_ALLOW", ""))
    return bool(host) and allow is not None and not LOOPBACK.fullmatch(host) \
        and not under(host, allow) and host not in approved


def unlisted_reason(host):
    return (f"{host} is not among the hosts sessions reach without asking (LOCAL_GUARD_ALLOW); "
            "once you approve it, it stays approved for this session")


def named_hosts(cmd):
    """Hosts a network tool is given without a scheme (wget example.org/f, dig a.example.org,
    git clone git@host:repo). URLs are read separately."""
    hosts = []
    for seg in re.split(r"[;&|\n()`]|\$\(", cmd):
        try:
            words = shlex.split(seg)
        except ValueError:
            words = seg.split()
        while words and (words[0] in WRAPPERS or re.fullmatch(r"\w+=\S*|\d+[smhd]?", words[0])):
            words.pop(0)
        if not words or os.path.basename(words[0]) not in NET_TOOLS:
            continue
        tool, args = os.path.basename(words[0]), [w for w in words[1:] if not w.startswith("-")]
        if tool == "git" and not GIT_NET & set(args[:3]):
            continue
        for w in args:
            if "://" in w:
                continue
            if tool in ("curl", "wget") and not re.search(r"[/:]", w):
                continue                         # out.json: an output file, not a host
            if tool in ("git", "scp", "sftp", "rsync") and not re.search(r"[:@]", w):
                continue                         # a local path; remote ones read host:path
            m = HOST_ARG.fullmatch(w)
            if m:
                hosts.append(m.group(1).lower().rstrip("."))
    return list(dict.fromkeys(hosts))


def decide_url(url, approved=()):
    """(decision, reason, host, the host to remember if you approve) for one URL."""
    try:
        p = urlparse(url if "://" in url else "https://" + url)
        host = (p.hostname or "").lower().rstrip(".")   # "example.cn." is example.cn
    except ValueError:
        return "ask", "a URL that cannot be read", "", None
    if METADATA.search(host):
        return "deny", META_REASON, host, None
    d = on_deny_list(host)
    if d:
        return "deny", f"{d} is on the deny list (guard-domains.conf, LOCAL_GUARD_DENY)", host, None
    new = host if unlisted(host, approved) else None
    if on_ask_list(host):
        return "ask", "a file-sharing, paste or request-capture service (the [ask] list in guard-domains.conf)", \
            host, new
    if len(p.query) > 200 or re.search(r"[A-Za-z0-9+/_-]{60,}", p.path + p.query):
        return "ask", "the URL carries a long encoded value, which can smuggle data out", host, new
    if new:
        return "ask", unlisted_reason(host), host, new
    return "allow", "", host, None


def decide_bash(cmd, approved=()):
    """(decision, reason, host, hosts to remember if you approve) for one shell command;
    the worst finding wins."""
    worst, why, host, remember = "allow", [], "", []

    def note(d, r, h=""):
        nonlocal worst, host
        if RANK[d] > RANK[worst]:
            worst, host = d, h or host
        why.append(r)
    m = METADATA.search(cmd)
    if m:
        note("deny", META_REASON, m.group(0).lower())
    for u in URL.findall(cmd):
        d, r, h, new = decide_url(u, approved)
        if d != "allow":
            note(d, r, h)
        remember += [new] if new else []
    for d in deny_hosts():
        if "*" in d:
            continue                                        # a pattern: matched against hosts below
        labels = r"([\w-]+\.)" + ("*" if "." in d else "+")   # a top-level domain needs a name before it
        if re.search(r"(^|[^\w.-])" + labels + re.escape(d) + r"(?![\w-]|\.[\w-])", cmd, re.I):
            note("deny", f"names a host under {d} (guard-domains.conf, LOCAL_GUARD_DENY)", d)
    for h in named_hosts(cmd):
        d = on_deny_list(h)
        if d:
            note("deny", f"names a host under {d} (guard-domains.conf, LOCAL_GUARD_DENY)", h)
        elif unlisted(h, approved) and not METADATA.search(h):
            note("ask", unlisted_reason(h), h)
            remember.append(h)
    if APPROVALS.search(cmd):
        note("deny", "touches the guard's own settings or its record of the hosts you approved")
    if SECRETS.search(cmd):
        note("ask", "touches a credential file or agent")
    if KEY_SENT.search(cmd):
        note("ask", "passes a key or token to a request")
    if UPLOAD.search(cmd):
        note("ask", "sends data out (upload, POST, push or a raw connection)")
    if TLS_OFF.search(" " + cmd):
        note("ask", "turns off TLS certificate checks")
    if NAMESPACE.search(cmd):
        note("ask", "creates or enters a namespace")
    return worst, "; ".join(dict.fromkeys(why)), host, list(dict.fromkeys(remember))


class Approvals:
    """Hosts you approved in this session, one file per session in LOCAL_GUARD_APPROVED.
    Lines: "pending<TAB>host<TAB>call" when the guard asks, "ok<TAB>host" once that call ran."""

    def __init__(self, ev):
        base = os.environ.get("LOCAL_GUARD_APPROVED", "")
        sid = re.sub(r"[^\w-]", "", str(ev.get("session_id") or ""))[:100]
        self.path = os.path.join(base, sid) if base and sid else None

    def lines(self):
        try:
            with open(self.path) as fh:
                return [line.rstrip("\n").split("\t") for line in fh]
        except (OSError, TypeError):
            return []

    def hosts(self):
        return {p[1] for p in self.lines() if p[0] == "ok" and len(p) > 1}

    def add(self, lines):
        if not self.path or not lines:
            return
        try:
            base = os.path.dirname(self.path)
            if not os.path.exists(self.path):    # a new session: drop the files of old ones
                os.makedirs(base, mode=0o700, exist_ok=True)
                for f in os.listdir(base):
                    if time.time() - os.path.getmtime(os.path.join(base, f)) > 7 * 86400:
                        os.remove(os.path.join(base, f))
            with open(self.path, "a") as fh:
                fh.write("".join("\t".join(x) + "\n" for x in lines))
        except OSError:
            pass

    def expect(self, keys, hosts):
        self.add([("pending", h, k) for h in hosts for k in keys])

    def confirm(self, keys):
        self.add(list(dict.fromkeys(("ok", p[1]) for p in self.lines() if p[0] == "pending" and p[2:3]
                                    and p[2] in keys)))


def call_keys(ev):
    """What ties a PostToolUse to its PreToolUse: the call's id, and its tool and input."""
    k = hashlib.sha256(json.dumps([ev.get("tool_name"), ev.get("tool_input")], sort_keys=True).encode())
    return {str(ev.get("tool_use_id") or ""), k.hexdigest()[:32]} - {""}


def show():
    """Print the lists in effect and their file; the error and 1 if the file has one."""
    if LISTS is None:
        print(f"the egress guard refuses every command and web fetch: {LISTS_ERROR}", file=sys.stderr)
        return 1
    print(f"# from {domains_file()}")
    allow = allow_list(os.environ.get("LOCAL_GUARD_ALLOW", ""))
    for name, items, var in (("deny", deny_hosts(), "LOCAL_GUARD_DENY"), ("ask", configured("ask"), ""),
                             ("allow", allow, "LOCAL_GUARD_ALLOW")):
        note = f"  # as {var}={os.environ[var]} sets it" if var and os.environ.get(var) else ""
        print(f"\n[{name}]{note}")
        print("every host" if items is None else "\n".join(items) if items else "(empty)")
    return 0


def main():
    if sys.argv[1:] == ["--show"]:
        sys.exit(show())
    if os.environ.get("LOCAL_CLAUDE") != "1":
        return
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return                                   # not ours to judge; never break the session
    if not isinstance(ev, dict):
        return
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    if not isinstance(inp, dict) or not (tool in ("Bash", "WebFetch") or tool.endswith("__web_fetch")):
        return
    store = Approvals(ev)
    if ev.get("hook_event_name") in ("PostToolUse", "PostToolUseFailure"):
        store.confirm(call_keys(ev))           # it ran, so whatever the guard asked was approved
        return
    if LISTS is None:                        # no rules to judge by: nothing passes
        d, r, host, new = "deny", f"it has no rules to judge by: {LISTS_ERROR}", "", []
    elif tool == "Bash":
        d, r, host, new = decide_bash(str(inp.get("command", "")), store.hosts())
    else:
        d, r, host, n = decide_url(str(inp.get("url", "")), store.hosts())
        new = [n] if n else []
    if d == "allow":
        return
    if d == "ask" and ev.get("permission_mode") in ("bypassPermissions", "dontAsk"):
        d, r = "deny", r + " (nobody is there to approve it in this mode)"
    elif d == "ask":
        store.expect(call_keys(ev), new)
    log = os.environ.get("LOCAL_GUARD_LOG")
    if log:
        try:
            with open(log, "a") as fh:
                fh.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{d}\t{tool}\t{host or '-'}\t{r}\n")
        except OSError:
            pass
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": d,
        "permissionDecisionReason": f"local-claude egress guard: {r}. See docs/SECURITY.md; "
                                    "LOCAL_GUARD=0 turns the guard off."}}))


if __name__ == "__main__":
    main()

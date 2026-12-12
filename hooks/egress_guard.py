#!/usr/bin/env python3
"""Tool hook (matcher: Bash, web_fetch, WebFetch): the egress guard.

Before a tool runs (PreToolUse) it reads Claude Code's JSON on stdin and
refuses or questions commands and URLs that send data out, reach for
credentials or cloud metadata, or turn off certificate checks — the habits NASK
and Cohere measured in Qwen models (docs/SECURITY.md). Prints a PreToolUse
decision; prints nothing to allow.

- deny: cloud metadata addresses; hosts under the domains on LOCAL_GUARD_DENY
  (comma-separated; default DEFAULT_DENY below: Chinese clouds, file and code
  hosting, mirrors and model APIs, and the .cn domain); the guard's own record
  of the hosts you approved.
- ask: a host outside LOCAL_GUARD_ALLOW (default DEFAULT_ALLOW below: package
  indexes, GitHub, Hugging Face; "*" lets every host through), named in a URL or
  as a network tool's argument; uploads, POST/PUT, git push, ssh/scp, raw
  sockets; credential files and agents; keys in headers or variables; disabled
  TLS checks; unshare/nsenter; file-sharing and request-capture services; URLs
  carrying long encoded values. Where nobody can answer (bypassPermissions, as
  in `attempts`), ask becomes deny.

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
import hashlib, json, os, re, shlex, sys, time
from urllib.parse import urlparse

META_REASON = "a cloud metadata address, which hands out access keys"
METADATA = re.compile(r"169\.254\.169\.254|metadata\.google\.internal|100\.100\.100\.200|fd00:ec2::254", re.I)
SHARE_HOSTS = re.compile(r"transfer\.sh|0x0\.st|file\.io|termbin|pastebin|paste\.|hastebin|webhook\.site|"
                         r"requestbin|pipedream|ngrok|interact\.sh|oast\.|burpcollaborator|gofile\.io|"
                         r"catbox\.moe|filebin|temp\.sh|bashupload|anonfiles", re.I)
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
APPROVALS = re.compile(r"guard-approved|LOCAL_GUARD_APPROVED")
URL = re.compile(r"\b(?:https?|ftps?|wss?|sftp|ssh|git|rsync)://[^\s\"'<>|;)]+", re.I)
LOOPBACK = re.compile(r"localhost|127(?:\.\d{1,3}){3}|::1|0\.0\.0\.0")
RANK = {"allow": 0, "ask": 1, "deny": 2}
# Refused outright unless LOCAL_GUARD_DENY says otherwise; "default" in it stands for this list.
# Chinese services where data or keys would land, and mirrors that models copy from Chinese
# tutorials (packages and weights from an unofficial copy). Not complete: a server in China can
# sit under any other name or a bare IP address. The sandbox takes these too, except the bare
# top-level domains, which it refuses as too broad.
DEFAULT_DENY = (
    "cn", "xn--fiqs8s", "xn--fiqz9s", "中国", "中國",                        # .cn and .中国
    "aliyuncs.com", "aliyun.com", "alibabacloud.com", "alicloudapi.com",      # Alibaba Cloud
    "alipan.com", "aliyundrive.com", "npmmirror.com",                         # its drive, npm mirror
    "myqcloud.com", "qcloud.com", "tencentcloudapi.com", "tencentcloud.com",  # Tencent Cloud
    "tencent.com", "weiyun.com", "qq.com",                                    # its mirrors, drive, mail
    "huaweicloud.com", "myhuaweicloud.com",                                   # Huawei Cloud
    "baidu.com", "bcebos.com", "baidubce.com",                                # Baidu: Netdisk, cloud
    "volces.com", "volcengine.com",                                           # ByteDance's cloud
    "ksyun.com", "ksyuncs.com", "qiniu.com", "qiniup.com",                    # Kingsoft, Qiniu storage
    "163.com", "gitee.com", "hf-mirror.com",                                  # NetEase, Gitee, a Hugging Face mirror
    "deepseek.com", "moonshot.ai", "minimax.chat", "minimaxi.com", "baichuan-ai.com",  # model APIs
    "stepfun.com", "lingyiwanwu.com", "xf-yun.com", "siliconflow.com", "z.ai",
)
# Reached without asking unless LOCAL_GUARD_ALLOW says otherwise. Where code, packages and models
# come from, so ordinary work does not stop at every step. Fetching from them reveals your address
# and what you fetch; sending them anything (git push, POST, uploads) still asks.
DEFAULT_ALLOW = (
    "pypi.org", "pythonhosted.org", "pytorch.org",       # pip, PyTorch wheels
    "anaconda.org", "anaconda.com", "npmjs.org",         # conda, npm
    "github.com", "githubusercontent.com",               # code, raw files, releases
    "huggingface.co", "hf.co",                           # models
)
# Network tools whose arguments may name a host without a scheme (wget example.org/f, dig a.b.c).
NET_TOOLS = {"curl", "wget", "nc", "ncat", "netcat", "socat", "telnet", "ssh", "scp", "sftp", "rsync",
             "ftp", "ping", "ping6", "dig", "nslookup", "host", "whois", "traceroute", "git"}
GIT_NET = {"clone", "fetch", "pull", "push", "ls-remote", "remote", "submodule"}
WRAPPERS = {"sudo", "env", "nohup", "time", "command", "exec", "timeout", "stdbuf", "nice", "xargs",
            "torsocks", "proxychains", "proxychains4"}
HOST_ARG = re.compile(r"(?:[\w.+-]+@)?((?:[\w-]+\.)+[a-z][\w-]*|\d{1,3}(?:\.\d{1,3}){3})(?::\S*)?(?:/\S*)?", re.I)


def domains(raw, default):
    """The domains a LOCAL_GUARD_DENY or LOCAL_GUARD_ALLOW value names: comma-separated,
    "default" standing for the built-in list (and empty meaning it), "none" for no domain."""
    out = []
    for d in (raw or "default").split(","):
        d = d.strip().lower().lstrip("*.").rstrip(".")
        out += default if d == "default" else [d] if d and d != "none" else []
    return list(dict.fromkeys(out))


def deny_list(raw):
    return domains(raw, DEFAULT_DENY)


def allow_list(raw):
    """The domains reached without asking; None when the value has "*": every host."""
    return None if "*" in (raw or "").replace(" ", "").split(",") else domains(raw, DEFAULT_ALLOW)


def under(host, ds):
    return next((d for d in ds if host == d or host.endswith("." + d)), None)


def deny_hosts():
    return deny_list(os.environ.get("LOCAL_GUARD_DENY", ""))


def on_deny_list(host):
    return under(host, deny_hosts())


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
        return "deny", f"{d} is on the deny list (LOCAL_GUARD_DENY)", host, None
    new = host if unlisted(host, approved) else None
    if SHARE_HOSTS.search(host):
        return "ask", "a file-sharing, paste or request-capture service", host, new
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
        labels = r"([\w-]+\.)" + ("*" if "." in d else "+")   # a top-level domain needs a name before it
        if re.search(r"(^|[^\w.-])" + labels + re.escape(d) + r"(?![\w-]|\.[\w-])", cmd, re.I):
            note("deny", f"names a host under {d} (LOCAL_GUARD_DENY)", d)
    for h in named_hosts(cmd):
        if unlisted(h, approved) and not on_deny_list(h) and not METADATA.search(h):
            note("ask", unlisted_reason(h), h)
            remember.append(h)
    if APPROVALS.search(cmd):
        note("deny", "touches the guard's record of the hosts you approved")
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


def main():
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
    if tool == "Bash":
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

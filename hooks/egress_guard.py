#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash, web_fetch, WebFetch): the egress guard.

Reads Claude Code's PreToolUse JSON on stdin and refuses or questions commands
and URLs that send data out, reach for credentials or cloud metadata, or turn
off certificate checks — the habits NASK and Cohere measured in Qwen models
(docs/SECURITY.md). Prints a PreToolUse decision; prints nothing to allow.

- deny: cloud metadata addresses, and hosts under the domains on LOCAL_GUARD_DENY
  (comma-separated; default DEFAULT_DENY below: Chinese clouds, file and code
  hosting, mirrors and model APIs, and the .cn domain).
- ask: uploads, POST/PUT, git push, ssh/scp, raw sockets; credential files and
  agents; keys in headers or variables; disabled TLS checks; unshare/nsenter;
  file-sharing and request-capture services; URLs carrying long encoded values.
  Where nobody can answer (bypassPermissions, as in `attempts`), ask becomes deny.

It reads text, so a program that builds or encodes its own URL gets past it:
a guard rail in front of the sandbox, not a replacement for it. Only active
under the local-claude launcher (LOCAL_CLAUDE=1). LOCAL_GUARD_LOG, if set, gets
one line per decision: time, decision, tool, host and reason — never the command.
"""
import json, os, re, sys, time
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
URL = re.compile(r"https?://[^\s\"'<>|;)]+", re.I)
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


def deny_list(raw):
    """The domains a LOCAL_GUARD_DENY value names; empty, or the word "default", means DEFAULT_DENY."""
    out = []
    for d in (raw or "default").split(","):
        d = d.strip().lower().lstrip("*.").rstrip(".")
        out += DEFAULT_DENY if d == "default" else [d] if d else []
    return list(dict.fromkeys(out))


def deny_hosts():
    return deny_list(os.environ.get("LOCAL_GUARD_DENY", ""))


def on_deny_list(host):
    return next((d for d in deny_hosts() if host == d or host.endswith("." + d)), None)


def decide_url(url):
    """(decision, reason, host) for one URL."""
    p = urlparse(url if "://" in url else "https://" + url)
    host = (p.hostname or "").lower().rstrip(".")   # "example.cn." is example.cn
    if METADATA.search(host):
        return "deny", META_REASON, host
    d = on_deny_list(host)
    if d:
        return "deny", f"{d} is on the deny list (LOCAL_GUARD_DENY)", host
    if SHARE_HOSTS.search(host):
        return "ask", "a file-sharing, paste or request-capture service", host
    if len(p.query) > 200 or re.search(r"[A-Za-z0-9+/_-]{60,}", p.path + p.query):
        return "ask", "the URL carries a long encoded value, which can smuggle data out", host
    return "allow", "", host


def decide_bash(cmd):
    """(decision, reason, host) for one shell command; the worst finding wins."""
    worst, why, host = "allow", [], ""

    def note(d, r, h=""):
        nonlocal worst, host
        if RANK[d] > RANK[worst]:
            worst, host = d, h or host
        why.append(r)
    m = METADATA.search(cmd)
    if m:
        note("deny", META_REASON, m.group(0).lower())
    for u in URL.findall(cmd):
        d, r, h = decide_url(u)
        if d != "allow":
            note(d, r, h)
    for d in deny_hosts():
        labels = r"([\w-]+\.)" + ("*" if "." in d else "+")   # a top-level domain needs a name before it
        if re.search(r"(^|[^\w.-])" + labels + re.escape(d) + r"(?![\w-]|\.[\w-])", cmd, re.I):
            note("deny", f"names a host under {d} (LOCAL_GUARD_DENY)", d)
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
    return worst, "; ".join(dict.fromkeys(why)), host


def main():
    if os.environ.get("LOCAL_CLAUDE") != "1":
        return
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return                                   # not ours to judge; never break the session
    tool, inp = ev.get("tool_name", ""), ev.get("tool_input") or {}
    if tool == "Bash":
        d, r, host = decide_bash(str(inp.get("command", "")))
    elif tool == "WebFetch" or tool.endswith("__web_fetch"):
        d, r, host = decide_url(str(inp.get("url", "")))
    else:
        return
    if d == "allow":
        return
    if d == "ask" and ev.get("permission_mode") in ("bypassPermissions", "dontAsk"):
        d, r = "deny", r + " (nobody is there to approve it in this mode)"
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

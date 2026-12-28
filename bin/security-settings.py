#!/usr/bin/env python3
"""The safeguards part of a local session's settings, printed as JSON.

- permissions.deny: no Read or Edit of credential files and folders;
- hooks: the egress guard (hooks/egress_guard.py) before shell commands and web
  fetches, and after them, to remember the hosts you approved; its record of
  them (--approved-dir) and its file of domain lists cannot be edited;
- sandbox: Claude Code's sandbox for shell commands, where the same credential
  paths and the agent sockets are unreadable, known-bad hosts are refused and
  the guard's allowed hosts need no prompt. With --attempts, only the hosts in
  --domains are reachable, since nobody is there to answer a prompt;
- hooks, again: hooks/pdf_pages.py before Read, which turns reading a PDF whole,
  which would reach the model empty, into a hint to use pages or pdftotext
  (docs/IMAGES.md). Not a safeguard of the machine but of the answers; it comes
  here because this is where the session's hooks are built.

The launcher merges this with its other defaults and the user's own settings.
Why each part exists: docs/SECURITY.md.
"""
import argparse
import json
import os
import shlex
import sys

sys.dont_write_bytecode = True
HOOKS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks")
sys.path.insert(0, HOOKS)
import egress_guard  # noqa: E402  (the guard's domain lists, for the sandbox too)
from egress_guard import allow_list, deny_list, domains_file  # noqa: E402

# Credential files and folders under $HOME; a trailing "/" marks a folder.
SECRETS = [".ssh/", ".netrc", ".aws/", ".config/gcloud/", ".azure/", ".kube/", ".docker/config.json",
           ".cache/huggingface/token", ".huggingface/token", ".gnupg/", ".git-credentials",
           ".cache/git/credential/", ".config/gh/", ".pypirc", ".npmrc", ".kaggle/", ".password-store/",
           ".local/share/keyrings/", ".mozilla/", ".config/google-chrome/", ".config/chromium/",
           "snap/firefox/", ".claude.json"]
METADATA_HOSTS = ["169.254.169.254", "100.100.100.200", "metadata.google.internal", "[fd00:ec2::254]"]
GUARD_MATCHER = "Bash|WebFetch|mcp__.*__web_fetch"


def rule_path(path, home):
    """A path as a permission rule writes it: ~/x under $HOME, //x elsewhere."""
    rel = os.path.relpath(path, home)
    return "~/" + rel if not rel.startswith("..") else "/" + path


def secret_paths(home, cloud_cfg, session_cfg, state_dir):
    """(path, is_folder) for every credential location, existing or not."""
    out = [(os.path.join(home, p.rstrip("/")), p.endswith("/")) for p in SECRETS]
    if os.path.realpath(cloud_cfg) == os.path.realpath(session_cfg):
        out.append((os.path.join(cloud_cfg, ".credentials.json"), False))   # LOCAL_STORAGE=shared
    else:
        out.append((cloud_cfg, True))                 # cloud sessions' login, transcripts and memory
    out.append((os.path.join(state_dir, "brave-search.key"), False))
    out.append((os.path.join(state_dir, "endpoints"), True))   # remote models' addresses and tokens
    return out


def agent_dirs(agent_sock, runtime_dir):
    """Folders holding SSH, GPG and keyring agent sockets. A socket itself cannot
    be hidden by the sandbox, only the folder it sits in; one directly in a shared
    folder such as $XDG_RUNTIME_DIR or /tmp is left to the launcher, which keeps
    SSH_AUTH_SOCK out of the session."""
    dirs = [os.path.join(runtime_dir, d) for d in ("gcr", "keyring", "gnupg")] if runtime_dir else []
    if agent_sock:
        d = os.path.dirname(agent_sock)
        if d not in ("", "/", "/tmp", runtime_dir, os.path.dirname(runtime_dir or "/")):
            dirs.append(d)
    return [d for d in dict.fromkeys(dirs) if os.path.isdir(d)]


def denied_hosts(raw):
    hosts = []
    for d in deny_list(raw):
        if "." in d and "*" not in d:    # Claude Code refuses "*.cn" as too broad, and takes no
            hosts += [d, "*." + d]       # patterns; the guard covers those
    return hosts + METADATA_HOSTS


def allowed_hosts(raw):
    """The guard's allowed domains as the sandbox takes them; None when every host is."""
    allowed = allow_list(raw)
    return None if allowed is None else [h for d in allowed if "." in d and "*" not in d for h in (d, "*." + d)]


def build(a):
    home = os.path.expanduser("~")
    s = {}
    paths = secret_paths(home, a.cloud_config, a.session_config, a.state_dir)
    if a.deny_secrets:
        rules = []
        for p, folder in paths:
            r = rule_path(p, home) + ("/**" if folder else "")
            rules += [f"Read({r})", f"Edit({r})"]
        s["permissions"] = {"deny": rules}
    if a.guard:
        hook = {"matcher": GUARD_MATCHER, "hooks": [{"type": "command", "command": shlex.quote(a.guard),
                                                     "timeout": 10}]}
        s["hooks"] = {e: [dict(hook)] for e in ("PreToolUse", "PostToolUse", "PostToolUseFailure")}
        deny = s.setdefault("permissions", {}).setdefault("deny", [])
        if a.approved_dir:                   # the model must not approve hosts for you
            deny.append(f"Edit({rule_path(a.approved_dir, home)}/**)")
        deny.append(f"Edit({rule_path(os.path.abspath(domains_file()), home)})")   # nor change its rules
    if a.sandbox:
        sb = {"enabled": True,
              "failIfUnavailable": True,          # a broken sandbox stops the session, never runs without it
              "allowUnsandboxedCommands": False,  # the model cannot ask to leave it
              "autoAllowBashIfSandboxed": False,  # commands are still approved one by one
              "network": {"deniedDomains": denied_hosts(a.deny_hosts)}}
        hidden = [p for p, _ in paths if os.path.exists(p)] if a.deny_secrets else []
        hidden += agent_dirs(a.agent_sock, a.runtime_dir)
        if hidden:
            sb["filesystem"] = {"denyRead": hidden}
        if a.attempts:
            sb["network"].update(strictAllowlist=True,
                                 allowedDomains=[d.strip() for d in a.domains.split(",") if d.strip()])
        elif allowed_hosts(a.allow_hosts):
            sb["network"]["allowedDomains"] = allowed_hosts(a.allow_hosts)
        s["sandbox"] = sb
    if a.pdf_hook:
        s.setdefault("hooks", {}).setdefault("PreToolUse", []).append(
            {"matcher": "Read", "hooks": [{"type": "command", "command": shlex.quote(a.pdf_hook), "timeout": 10}]})
    return s


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--cloud-config", required=True, help="cloud sessions' Claude Code folder (~/.claude)")
    p.add_argument("--session-config", required=True, help="this session's Claude Code folder")
    p.add_argument("--state-dir", required=True, help="local-claude's state folder (~/.local-claude)")
    p.add_argument("--no-deny-secrets", dest="deny_secrets", action="store_false")
    p.add_argument("--guard", default="", help="path of the egress guard hook; empty = no guard")
    p.add_argument("--sandbox", action="store_true")
    p.add_argument("--attempts", action="store_true", help="strict network allowlist (with --sandbox)")
    p.add_argument("--domains", default="", help="comma-separated hosts reachable under --attempts")
    p.add_argument("--deny-hosts", default="default", help="comma-separated domains refused outright; "
                   "\"default\" stands for the guard's list")
    p.add_argument("--allow-hosts", default="default", help="comma-separated domains reached without a "
                   "prompt; \"default\" stands for the guard's list, \"*\" for every host")
    p.add_argument("--approved-dir", default="", help="where the guard records the hosts you approved")
    p.add_argument("--agent-sock", default="", help="the SSH agent socket in use ($SSH_AUTH_SOCK)")
    p.add_argument("--runtime-dir", default=os.environ.get("XDG_RUNTIME_DIR", ""))
    p.add_argument("--pdf-hook", default="" if os.environ.get("LOCAL_PDF_PAGES") == "0"
                   else os.path.join(HOOKS, "pdf_pages.py"),
                   help="path of the hook that refuses whole-PDF reads; empty = none (LOCAL_PDF_PAGES=0)")
    a = p.parse_args()
    if (a.guard or a.sandbox) and egress_guard.LISTS is None:   # both take their domains from it
        sys.exit(f"[local-claude] the egress guard has no rules: {egress_guard.LISTS_ERROR}. "
                 "Sessions do not start without them; LOCAL_GUARD=0 LOCAL_SANDBOX=0 runs one with neither.")
    print(json.dumps(build(a)))


if __name__ == "__main__":
    main()

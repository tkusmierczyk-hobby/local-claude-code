#!/usr/bin/env python3
"""PreToolUse(Read): refuse to read a PDF whole, because it would reach the model empty.

Claude Code sends a PDF read without `pages` as a PDF document block, which
Anthropic's models read and llama-server drops without an error, so the model
would see only the file's name and size and might invent the rest. Refusing
the read tells the model what works: its text through pdftotext, or its pages,
which Claude Code renders as images. A read with `pages` passes unchanged.

Only in sessions of the local-claude launcher (LOCAL_CLAUDE=1); the launcher
leaves the hook out under LOCAL_PDF_PAGES=0. Background: docs/IMAGES.md.
"""
import json
import os
import shlex
import sys


def main():
    if os.environ.get("LOCAL_CLAUDE") != "1":
        return
    try:
        ev = json.load(sys.stdin)
    except ValueError:
        return                                   # not ours to judge; never break the session
    if not isinstance(ev, dict) or ev.get("tool_name") != "Read":
        return
    inp = ev.get("tool_input") or {}
    if not isinstance(inp, dict) or str(inp.get("pages") or "").strip():
        return
    path = str(inp.get("file_path") or "")
    full = os.path.join(str(ev.get("cwd") or ""), os.path.expanduser(path))
    if not path.lower().endswith(".pdf") or not os.path.isfile(full):
        return                                   # Claude Code reports a missing file better
    reason = ("local-claude: a PDF read whole reaches this local model empty: the server drops PDF "
              "documents without an error, so you would see only the file's name. For its text, run "
              f"`pdftotext {shlex.quote(path)} -` with Bash. To see its pages (layout, figures, scans), "
              'call Read again with pages, e.g. pages: "1-3", at most 20 per call; each page arrives as an '
              "image of about 1,000 tokens and takes about 20 seconds, and needs the server's vision part. "
              "See docs/IMAGES.md; LOCAL_PDF_PAGES=0 turns this check off.")
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))


if __name__ == "__main__":
    main()

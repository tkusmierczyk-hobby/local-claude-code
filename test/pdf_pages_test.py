#!/usr/bin/env python3
"""hooks/pdf_pages.py, offline: a PDF read whole is refused with a hint, everything else passes."""
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks", "pdf_pages.py")
TMP = tempfile.mkdtemp()
for name in ("report.pdf", "SCAN.PDF", "plot.png"):
    open(os.path.join(TMP, name), "wb").write(b"%PDF-1.7\n" if name.lower().endswith(".pdf") else b"\x89PNG")
fails = 0


def check(name, cond, detail=""):
    global fails
    print(("PASS: " if cond else "FAIL: ") + name + ("" if cond or not detail else f"  [{detail}]"))
    fails += not cond


def read(path, pages=None, tool="Read", local="1", raw=None):
    """The hook's decision on one call: (decision, reason); "allow" when it prints nothing."""
    inp = {"file_path": path} if pages is None else {"file_path": path, "pages": pages}
    ev = raw if raw is not None else json.dumps({"tool_name": tool, "tool_input": inp, "cwd": TMP,
                                                 "hook_event_name": "PreToolUse"})
    env = {k: v for k, v in os.environ.items() if not k.startswith("LOCAL_")}
    if local:
        env["LOCAL_CLAUDE"] = local
    r = subprocess.run([sys.executable, HOOK], input=ev, capture_output=True, text=True, env=env)
    if r.returncode or r.stderr:
        return "error", r.stderr
    out = json.loads(r.stdout)["hookSpecificOutput"] if r.stdout.strip() else {}
    return out.get("permissionDecision", "allow"), out.get("permissionDecisionReason", "")


pdf = os.path.join(TMP, "report.pdf")
d, why = read(pdf)
check("a PDF read whole is refused", d == "deny", d)
check("the refusal says why, and names pdftotext with the file and the pages parameter",
      "empty" in why and f"pdftotext {pdf} -" in why and 'pages: "1-3"' in why, why)
check("a relative path is found from the session's folder", read("report.pdf")[0] == "deny")
check("the extension is matched in any case", read(os.path.join(TMP, "SCAN.PDF"))[0] == "deny")
check("an empty pages value counts as a whole read", read(pdf, pages=" ")[0] == "deny")
check("a PDF read by pages passes", read(pdf, pages="1-3")[0] == "allow")
check("an image passes", read(os.path.join(TMP, "plot.png"))[0] == "allow")
check("a missing PDF is left to Claude Code, which reports it better", read(os.path.join(TMP, "gone.pdf"))[0] == "allow")
check("other tools pass", read(pdf, tool="Bash")[0] == "allow")
check("outside a local-claude session it does nothing", read(pdf, local="")[0] == "allow")
check("input it cannot parse passes, without an error", read(pdf, raw="not json")[0] == "allow")

print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)

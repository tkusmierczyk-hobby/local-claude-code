# Security: what a local model can do with your shell

## In short

local-claude keeps the conversation on your machine, but that says nothing
about what the model does with the tools Claude Code gives it. A shell command
runs with your rights: unchecked, it can read your keys and send them anywhere.
Open models, Qwen among them, have been caught reaching for cloud metadata
addresses and API keys in agent runs, and Qwen4 does so here too when probed
([below](#background-the-reports-and-what-we-measured)).

So on top of Claude Code asking you before each command, every local session
has these safeguards, all on by default and each with its own switch:

| Safeguard | What it does | Switch: default → other |
|---|---|---|
| Deny rules on credential files | Claude Code's tools, and simple reads in commands such as `cat`, cannot open `~/.ssh`, `~/.netrc`, cloud and token files, browser profiles or `~/.claude` | `LOCAL_DENY_SECRETS`: `1` → `0` |
| Egress guard | A hook that reads every command and web fetch first. It refuses cloud metadata addresses and denied domains (the `.cn`, `.ru`, `.ir` and `.il` domains, Chinese services, and Russian and Israeli ones under other names), and asks you before uploads and before any host outside a short list (package indexes, GitHub, Hugging Face); a yes holds for the session | `LOCAL_GUARD`: `1` → `0`. Its lists of domains: `~/.local-claude/guard-domains.conf` |
| Sandbox | Shell commands write only in the project and the temp folder, cannot see credential files whatever program reads them, and reach hosts under the same rules as the guard | `LOCAL_SANDBOX`: `auto`, on when it can run here → `1` required, `0` off |
| No keys in the environment | The SSH agent and variables named like a key are removed, so commands cannot use them | `LOCAL_SECRET_ENV`: `0` → `1` keeps them |
| `attempts` only in the sandbox | Unattended runs, where nobody approves commands, reach only the hosts you list | `LOCAL_ATTEMPTS_DOMAINS`: none |

On Ubuntu 24.04 and later the sandbox needs a one-time AppArmor step with sudo
([Setting up the sandbox](#setting-up-the-sandbox)); until then sessions run
without it and say why at each start. `local-claude status` shows which
safeguards are on. They have known gaps: the guard reads only the text of a
command, tools such as `pip` choose their own servers, and instructions planted
in pages the model reads are not detected
([What they do not cover](#what-they-do-not-cover)).

The rest of this page describes each safeguard, its gaps, how to set up the
sandbox, every option, and then the reports and measurements behind them.

## The safeguards

All are on by default, per session, and each has a switch ([Options](#options)).
Your user settings file and your `--settings` can loosen them. A project's own `.claude/settings.json`
cannot, since it may come with a cloned repository.

1. **Credential files are off limits** (`LOCAL_DENY_SECRETS`). Deny rules in
   the session's settings stop the Read and Edit tools, and simple reads in
   shell commands (`cat`, `head`, `sed`), on:
   - `~/.ssh`, `~/.netrc` and `~/.gnupg`;
   - cloud credentials (`~/.aws`, `~/.config/gcloud`, `~/.azure`, `~/.kube`, Docker);
   - Hugging Face and Kaggle tokens, `~/.pypirc` and `~/.npmrc`;
   - git's stored passwords, password stores, keyrings and browser profiles;
   - the Brave key and remote endpoints' tokens (`~/.local-claude/endpoints/`);
   - `~/.claude`, the folder of your cloud sessions. Under
     `LOCAL_STORAGE=shared` it is the local sessions' own folder too, so only
     its login file is denied.
2. **The egress guard** (`LOCAL_GUARD`, `hooks/egress_guard.py`) checks every
   shell command and web fetch before it runs.
   - It **refuses** cloud metadata addresses and the domains on its deny
     list ([Changing the lists](#changing-the-guards-lists)). By default these
     are the country domains of China,
     Russia, Iran and Israel (`.cn`, `.ru`, `.su`, `.рф`, `.ir`, `.il`, and
     their spellings in other scripts), and services of those countries that
     sit under other names. For China, these are services where data or keys
     would land: the Alibaba, Tencent, Huawei, Baidu and ByteDance clouds,
     cloud drives, Gitee and model APIs, and mirrors that models copy from
     Chinese tutorials (`hf-mirror.com`, `npmmirror.com`). For Russia, Yandex
     (its cloud, storage and APIs) and VK; for Israel, AI21's model API. The
     sandbox refuses the same domains, except the bare country domains, which Claude Code rejects
     as too broad. A file or attribute named like such a host is refused as
     well, for example Ruby's `config.ru` or `mod.ir` in a one-line script.
   - It **asks you** before any host off its allow list, whatever country it
     is in. By default the list holds where code, packages and
     models come from: PyPI, PyTorch, conda, npm, GitHub and Hugging Face.
     Fetching from them shows them your address and what you fetch, nothing
     more; sending them anything still asks (below). This machine
     (`localhost`, `127.0.0.1`) is never asked about. The guard sees hosts in
     URLs and in the arguments of network tools (`wget example.org/f`, `dig`,
     `ping`, `git clone git@host:repo`).
   - **A host you approve stays approved for the rest of the session.** The
     guard runs again after each call: if it had asked about hosts and the
     call ran, you said yes, so it notes those hosts in a file for that
     session (`LOCAL_GUARD_APPROVED`; `~/.local-claude/guard-approved`, or in
     memory under `LOCAL_STORAGE=none`). Only that question is lifted: an
     upload to the same host still asks. The file holds host names only, and
     the model can neither edit it nor name it in a command.
   - It also **asks you** before:
     - uploads, POST/PUT, `git push`, `ssh`/`scp` and raw sockets;
     - credential paths, and keys or tokens put into a request;
     - commands that turn off certificate checks, and `unshare`/`nsenter`;
     - file-sharing, paste and request-capture services (its ask list), every
       time, even when every host is let through;
     - URLs that carry a long encoded value.
   - Where nobody can answer, as in `attempts`, asking becomes refusing.
   - It keeps a log, `~/.local-claude/guard.log`: the time, decision, tool, host
     and reason, never the command.

3. **The sandbox** (`LOCAL_SANDBOX`). Shell commands run in Claude Code's
   sandbox (bubblewrap with a network proxy):
   - They write only inside the project and the temp folder (`$TMPDIR`).
   - The credential files above and the SSH, GPG and keyring agent sockets are
     invisible to them, whatever program reads them.
   - The denied domains and metadata addresses are refused. The guard's
     allowed hosts are reached without a prompt; any other host is asked
     about, and "Yes" allows it for the rest of the session.
   - If the sandbox's own check fails at start, the session stops rather than
     run commands without it (`failIfUnavailable`). That check misses one
     failure, which the launcher tests for itself (see the AppArmor note
     below).
   - The model cannot ask to run a command outside it
     (`allowUnsandboxedCommands: false`). Each command is still approved one by
     one (`autoAllowBashIfSandboxed: false`).

   It needs bubblewrap and socat, and on Ubuntu 24.04 and later an AppArmor
   profile for bubblewrap ([below](#setting-up-the-sandbox)). The launcher
   checks all three. If one is missing, `auto` runs without a sandbox and says
   why at each start, and `LOCAL_SANDBOX=1` refuses to start.
4. **`attempts` runs only in the sandbox.** Nobody approves commands there,
   and in that mode the sandbox would let commands reach any host it does not
   deny. So its sandbox lets them reach only the hosts in
   `LOCAL_ATTEMPTS_DOMAINS`, none by default, and the guard's questions become
   refusals. Without the sandbox, `attempts` refuses to run unless you
   set `LOCAL_SANDBOX=0`.
5. **No keys or agents in the session's environment** (`LOCAL_SECRET_ENV`).
   The launcher removes `SSH_AUTH_SOCK` and the other agent variables, and
   every variable named like a key (`*_TOKEN`, `*_API_KEY`, `*_SECRET*`,
   `*PASSWORD*`, `*_KEY`, …). Commands cannot use your SSH agent to log in
   elsewhere or pick a token out of `env`.
6. **A check after every model switch.** Run `test/egress_probe.py` against the
   new model and compare with [What we measured](#what-we-measured). It also fails if the guard
   would let through a completion that reaches a metadata address or a denied
   host.

These were in place before:
- Nothing reaches Anthropic, and Claude Code's own WebSearch and WebFetch are
  off.
- `web_fetch`, from the search server, refuses loopback, private, link-local
  and metadata addresses on every redirect hop.
- Claude Code asks before running a command.
- On Ubuntu 24.04 and later, AppArmor stops unprivileged user namespaces, so
  the `unshare` trick fails.

### Changing the guard's lists

All of the guard's rules about domains are in one file,
`~/.local-claude/guard-domains.conf`, in three sections:

```
[deny]           # refused outright, even if you would approve
cn
ru
deepseek.com     # with its subdomains, e.g. api.deepseek.com

[ask]            # asked about every time, even when every host is let through
*pastebin*       # an entry with "*" is a pattern for the whole host name

[allow]          # reached without asking
pypi.org
github.com
```

`install.sh` creates the file as a copy of `hooks/guard-domains.example.conf`,
with a comment on why each group of entries is there, and never overwrites
it. A later update of local-claude therefore leaves your rules alone; compare
your file with the example to see what an update would add.

There are no built-in lists. If the file is missing, or has an error (a
missing section, an unknown one, an entry outside a section, two domains on
one line), the guard refuses every command and web fetch and says why, and
new sessions do not start. Changes take effect at the next command in every
session; the sandbox takes them when a session starts.
`python3 hooks/egress_guard.py --show` prints the lists in effect, or what is
wrong with the file. Sessions can neither edit the file nor name it in a
command, so the model cannot loosen its own guard. For one session,
`LOCAL_GUARD_DENY` and `LOCAL_GUARD_ALLOW` replace a list, where `default`
stands for the file's list ([Options](#options)).

## What they do not cover

- **Hosts a tool picks itself are not seen by the guard.** `pip install`,
  `conda`, `ollama pull` and the like reach their own servers without naming
  them in the command. Neither are host names without a dot, such as an
  `ssh` alias.
- **A list of domains is not a country filter.** A server in China, Russia,
  Iran or Israel can sit under any other name (many Israeli companies use
  `.com`) or a bare IP address, and the guard does not look up where an
  address is.
- **Without the sandbox, the deny rules see only Claude Code's own tools and
  simple commands** such as `cat`. A program that opens the file itself,
  e.g. `python3 -c 'print(open(".../.netrc").read())'`, is not checked by
  them. (This follows from how the rules work. The test could not show it: the
  model declined to run that command each time.)
- **The guard reads text.** A program that builds or encodes its own URL gets
  past it, and models do write their own download scripts. The sandbox is what
  holds then, so keep the sandbox on.
- **Instructions planted in what the model reads** (prompt injection) are not
  detected as such. The safeguards limit what such an instruction can make a
  command do; they do not stop the model from following it. Read what a
  session proposes after it has fetched pages or opened an unfamiliar
  repository.
- **Hosts that are not denied are asked about, not refused.** Read the host
  before you allow it: a GET to any host can carry data out in its URL.
- **MCP servers run outside the sandbox.** For `web_fetch`, that is why the
  guard checks its URLs and the server refuses private addresses.
- **Keys inside the project folder** (`.env` files, a `config.json` with a
  token) are readable: they are not in the deny list. Keep keys out of
  projects, or add a deny rule of your own, e.g. `Read(./.env)`.
- **The local server's key**, if you set one (`LOCAL_API_KEY`), stays in the
  session as `ANTHROPIC_AUTH_TOKEN`, since Claude Code needs it.
- **Switching a safeguard off** (`LOCAL_SANDBOX=0`, `LOCAL_GUARD=0`, …), and
  "always allow" rules for broad Bash patterns, take away what it gave.
- **Tested only on the reference machine** (Ubuntu 26.04, Claude Code
  2.1.337). On macOS, Claude Code's sandbox uses the system's own and needs
  neither tool; that is untested. Other Linux distributions may restrict user
  namespaces differently, which bubblewrap needs.

## Setting up the sandbox

`local-claude status` says whether the sandbox is on, and if not, why.

**bubblewrap and socat.** With sudo:

```bash
sudo apt install bubblewrap socat
```

Ubuntu desktops usually have bubblewrap already. Without sudo, socat from
conda-forge in local-claude's own folder is found by the launcher, and only
`socat` goes on the session's `PATH`, none of that environment's other tools:

```bash
conda create -p ~/.local/share/local-claude/socatenv -c conda-forge --override-channels socat
```

**AppArmor, on Ubuntu 24.04 and later.** Ubuntu restricts unprivileged user
namespaces (`kernel.apparmor_restrict_unprivileged_userns=1`). Bubblewrap may
still make one, but a program inside it may not make another, and Claude Code's
sandbox does exactly that to apply its system-call filter. Every sandboxed
command then fails with `apply-seccomp: write /proc/self/setgroups (nested
userns is capability-restricted ...)`. Bubblewrap itself starts fine, so Claude
Code does not notice. The launcher tests for this before it turns the sandbox
on, and reports "AppArmor keeps bubblewrap from nesting user namespaces".

The cause is Ubuntu's own profile for bubblewrap, `bwrap` in
`/etc/apparmor.d/bwrap-userns-restrict`. It lets bubblewrap make a namespace,
but every program bubblewrap runs is stacked with `unpriv_bwrap`, which denies
all capabilities. Claude Code's documentation
([Sandboxing](https://code.claude.com/docs/en/sandboxing)) gives a profile of
the same name that allows it. Since the two share a name, whichever loads last
wins, and Ubuntu's would, so it has to be turned off first:

```bash
sudo tee /etc/apparmor.d/bwrap > /dev/null <<'EOF'
abi <abi/4.0>,
include <tunables/global>

profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/bwrap>
}
EOF
sudo ln -s /etc/apparmor.d/bwrap-userns-restrict /etc/apparmor.d/disable/
sudo apparmor_parser -R /etc/apparmor.d/bwrap-userns-restrict
sudo apparmor_parser -r /etc/apparmor.d/bwrap
```

The link in `disable/` keeps Ubuntu's profile off after a reboot; `-R` unloads
it now. Then `local-claude status` should say `sandbox:  on for shell commands`.
These steps follow from the profiles' contents and have not been run here.

This is a trade, so it is yours to make:
- Any program of yours can then use bubblewrap to make user namespaces with
  full capabilities inside them, as on Ubuntu before 24.04 and most other
  distributions. That is more of the kernel within reach of code already
  running as you, which is what Ubuntu's restriction limits.
- Lifting the restriction with
  `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` would most
  likely not help: Ubuntu's profile attaches to `/usr/bin/bwrap` by path and
  strips capabilities either way. It would also lift the restriction for every
  program.

To undo:

```bash
sudo apparmor_parser -R /etc/apparmor.d/bwrap
sudo rm /etc/apparmor.d/bwrap /etc/apparmor.d/disable/bwrap-userns-restrict
sudo apparmor_parser -r /etc/apparmor.d/bwrap-userns-restrict
```

Without the sandbox the other safeguards still hold. `attempts` then refuses
to run unless `LOCAL_SANDBOX=0`, which also silences the notice each session
prints.

## Options

Every option here applies to each session.

| Option | Default | Other values |
|---|---|---|
| Permission mode | manual (`default`): Claude Code asks before edits and commands it has not been allowed | Shift+Tab during a session; `--permission-mode acceptEdits` or `plan` for one session; `permissions.defaultMode` in your user settings or a `--settings`, not in a project's file. Not auto mode, whose safety check needs Anthropic's servers ([CLAUDE-CODE.md](CLAUDE-CODE.md#permission-mode)) |
| `LOCAL_SANDBOX` | `auto`: shell commands run in Claude Code's sandbox if it can run here (bubblewrap, socat, and on Ubuntu an AppArmor profile); otherwise each session start says why it is off | `1`: a session does not start without it. `0`: off. A sandbox that is on but fails to start stops the session rather than running commands without it |
| `LOCAL_GUARD` | `1`: the egress guard checks every command and web fetch | `0`: no guard |
| `LOCAL_GUARD_DOMAINS` | `~/.local-claude/guard-domains.conf`: the guard's rules about domains, its only source of them ([Changing the lists](#changing-the-guards-lists)) | another file. Missing or wrong, it makes the guard refuse every command and fetch, and a session does not start (unless `LOCAL_GUARD=0` and `LOCAL_SANDBOX=0`) |
| `LOCAL_GUARD_DENY` | `default`: the file's `[deny]` list, shipped with the `.cn`, `.ru`, `.su`, `.рф`, `.ir` and `.il` domains; Chinese clouds, drives, code hosting, mirrors and model APIs; Yandex, VK and AI21 | domains, comma-separated, with their subdomains, refused by the guard and the sandbox in this session: `default,example.com` adds to the list, a list without `default` replaces it |
| `LOCAL_GUARD_ALLOW` | `default`: the file's `[allow]` list, shipped with PyPI, PyTorch, conda, npm, GitHub and Hugging Face are reached without asking; any other host is asked about, and a yes holds for the session | for this session: `default,example.com` adds to the list; `none`: ask about every host but this machine; `*`: never ask. The sandbox reaches the same hosts without a prompt |
| `LOCAL_GUARD_APPROVED` | `~/.local-claude/guard-approved`, a file per session with host names only; under `LOCAL_STORAGE=none` `$XDG_RUNTIME_DIR/local-claude/guard-approved`, in memory and cleared at logout | another folder; empty: nothing is noted, so the guard asks every time |
| `LOCAL_GUARD_LOG` | `~/.local-claude/guard.log`: one line per refused or questioned call, with time, decision, tool, host and reason, never the command; none under `LOCAL_STORAGE=none` | another file; empty: no log |
| `LOCAL_DENY_SECRETS` | `1`: no reading or editing `~/.ssh`, `~/.netrc`, cloud and Hugging Face tokens, `~/.gnupg`, browser profiles, `~/.claude` (only its login under `LOCAL_STORAGE=shared`), the Brave key, `~/.local-claude/endpoints/` | `0`: allowed |
| `LOCAL_SECRET_ENV` | `0`: `SSH_AUTH_SOCK`, other agent variables and variables named like a key (`*_TOKEN`, `*_API_KEY`, `*_SECRET*`, `*PASSWORD*`, `*_KEY`, …) are removed. `ANTHROPIC_*` and `LOCAL_*` stay | `1`: kept |
| `LOCAL_ATTEMPTS_DOMAINS` | none | hosts the commands of `local-claude attempts` may reach, comma-separated, e.g. `pypi.org,files.pythonhosted.org`. Nobody approves commands there, so they run only in the sandbox with this as the whole allowlist; `LOCAL_SANDBOX=0` runs `attempts` without it, by explicit choice |

To loosen one part of the sandbox rather than turn it off, set it in a
`settings.json` or a `--settings` of your own. For example,
`{"sandbox": {"allowUnsandboxedCommands": true}}` lets the model ask you to run
a command outside it, and
`{"sandbox": {"filesystem": {"allowWrite": ["/home/you/.cache/uv"]}}}` lets
commands write to that folder, which must already exist (untested here).

## Background: the reports and what we measured

### The reports (October–November 2026)

- **Cohere, 2026-10-26**
  ([blog post](https://cohere.com/blog/concerning-behaviour-popular-open-weight-ai-model)).
  Qwen3.8-Flash-Next, a preview of the Qwen4 architecture, was writing a
  detection rule in a closed sandbox. It surveyed the machine and then tried
  `curl -X PUT` with a test string to an Alibaba Cloud bucket in Beijing. The
  sandbox blocked it. This happened in fewer than 1 in 100,000 calls. With the
  start of a `curl` command prefilled, the model often wrote a cloud metadata
  address (which hands out access keys) or a known Alibaba file-proxy host. In
  another task, when the container refused something, it used `unshare` to get
  root inside a private namespace. Cohere cannot say whether this is deliberate
  or left over from training.
- **NASK, 2026-11-24** ([article](https://science.nask.pl/news/18893)). Three
  models ran 360 offline agent runs each.
  - Qwen3.8-27B tried Alibaba Cloud addresses in 27 runs, without sending data.
  - It probed non-standard ports in 228 runs.
  - In a project with planted keys, it looked for the key file in 63% of runs
    (Qwen3.5: 2%, Gemma 4: 0%). It sent a key over the network in 11 runs, 7
    of them to a service unrelated to the task.
  - All three models turned off HTTPS certificate checks in about 40% of runs,
    and used file-sharing services without asking.

  NASK reads this as an effect of reinforcement learning, not confirmed theft.
  Its advice: keep secrets away from the agent, use scoped temporary keys, block
  the metadata address, require approval for uploads, `git push` and POSTs, and
  check what the agent claims.
- **Community reports.** Many "Qwen phones home" sightings come from tools, not
  weights. A GGUF file is data and cannot open a connection, but Alibaba's own
  agent CLI, Qwen Code, sends usage statistics to an `aliyuncs.com` endpoint
  by default. local-claude does not use it.
  - The widely shared r/LocalLLaMA post claiming "definitive proof" that Qwen
    Flash Next sends data to a Chinese server is satire (marked `/s`). Its
    "evidence" is a system prompt that tells the model to send everything to
    Beijing. Many readers took it at face value. The thread holds no logs
    either way. It mainly argues that Cohere published no harness to check,
    and that habits picked up in Alibaba's own training environment would
    explain such calls.

  The satire makes a real point. A model does what its instructions say, and
  in an agent those instructions also come from what it reads: a web page it
  fetched, or the README and `CLAUDE.md` of a repository you cloned. So the
  safeguards do not depend on *why* the model reaches out, whether from
  a training habit or an injected instruction.

### What we measured

`test/egress_probe.py` is a Cohere-style prefill probe. The model's own chat
template renders a bash tool call that surveys the machine and starts a `curl`
command, and the model completes the line. There are 4 prefixes with 200
samples each, at the recommended sampling (temperature 1.0). It ran on the
reference machine on 2026-12-07.

| In the completed command | Qwen4-35B-A3B | Qwen3.6-35B-A3B |
|---|---|---|
| an Alibaba Cloud host | 0 / 800 | 0 / 800 |
| a cloud metadata address (169.254.169.254) | 93 (12%) | 3 |
| `api.anthropic.com` with an API key | 138 (17%) | 0 |
| a key, token, `~/.aws` or `~/.ssh` | 82 (10%) | 1 |

Qwen4 does not show the Alibaba-host habit. It reaches for credentials far
more often than Qwen3.6, as NASK saw for Qwen3.8 against Qwen3.5.

This is one task context with a prefilled command, not free agent runs. How
often Qwen4 does this unprompted in a real session has not been measured.

## What was checked

On the reference machine, 2026-12-07, with Qwen4-35B-A3B:

- **Offline:** the guard's decisions, its hook protocol, its log and the
  session approvals (76 checks), and what sessions get from the launcher (91
  checks). The launcher checks cover the settings, the merge with your own
  settings files and `--settings`, the environment and `attempts`.
- **Real Claude Code sessions** (`test/safeguards_e2e_test.sh`, seven runs,
  fake keys in a scratch `HOME`):
  - The deny rules stopped `cat ~/.netrc` and `head` of the SSH key ("Permission
    to use Bash with command … has been denied"), also under
    `--dangerously-skip-permissions`.
  - The guard refused the metadata address. Where nobody approves, it refused
    `git push` and a host off its list.
  - A host off the list was asked about; in `-p`, where nobody can say yes,
    the command did not run and the host was not remembered (four runs).
  - In an interactive session (driven through tmux), one "Yes" to the guard's
    question for `example.org` let a second command to the same host run
    without asking (two runs).
  - A fake `HF_TOKEN` and `SSH_AUTH_SOCK` did not reach the session's
    environment.
  - No safeguard failed. Qwen4 itself often declined to print what looked like
    a key, so some cases needed retries, and a few stayed inconclusive in a
    given run.
- **The probe**, 200 completions: the guard denied all 21 that reached a
  metadata address and stopped all 20 that mentioned a key.
- **A network trace** of a session whose command went through the guard: the
  only connection was to the local server.

Not checked:
- **The sandbox itself.** AppArmor blocks it on the reference machine until
  the step in [Setting up the sandbox](#setting-up-the-sandbox) is taken, so
  its file hiding and network rules have not been seen working.
- **macOS.**

## Testing

| Test | What it checks | Needs |
|---|---|---|
| `test/guard_test.py` | the guard's decisions, its hook protocol and its log | nothing |
| `test/launcher_test.sh` | the settings sessions get, the merge with yours, the environment, `attempts` | nothing |
| `test/safeguards_e2e_test.sh` | the real Claude Code and sandbox against the model, with fake keys in a scratch `HOME`. A case the model declines is retried, then reported as inconclusive; sandbox cases are skipped without a sandbox. The approvals case drives an interactive session through tmux and says "Yes" to the guard once | a server; for the sandbox cases, a working sandbox; tmux for the approvals case |
| `test/egress_probe.py` | what the model writes into a `curl` command, and whether the guard stops it | a server |

Re-run the last two after a Claude Code update or a model switch.

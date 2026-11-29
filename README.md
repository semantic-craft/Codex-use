<div align="center">

<img src="assets/header.png" alt="Codex-use" width="540" />

<p><strong>Stop arguing with GPT and Codex directly. Protect your cognitive bandwidth, keep your good mood, and let an optimistic host agent babysit the worker.</strong></p>

<p>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-7c6cf6?style=flat-square" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B%20stdlib%20only-3b82f6?style=flat-square" alt="Python 3.10+ stdlib only" />
  <img src="https://img.shields.io/badge/Workers-Codex%20CLI%20%C2%B7%20DSH-10b981?style=flat-square" alt="Workers: Codex CLI and DSH" />
  <img src="https://img.shields.io/badge/Hosts-Antigravity%20%C2%B7%20Grok%20Bot%20%C2%B7%20DSH-8b5cf6?style=flat-square" alt="Hosts: Antigravity, Grok Bot, DSH" />
</p>

<p>
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

<img src="assets/sanity-comparison.svg" alt="Before and after Codex-use: less cognitive fatigue, cleaner diffs, better mood" width="920" />

</div>

**Codex-use** is a lightweight, hackable agent skill and zero-dependency Python runner (`skills/codex-use/scripts/drive.py`) that puts any shell-capable host agent (Antigravity, Grok Bot, DeepSeek Harness, Claude Code, Cursor, or your own setup) in front of official headless coding CLIs (`codex` and `dsh`).

You keep Codex's raw coding muscle and pick **any GPT model you want** (`--model gpt-6.2-astra`, `--model gpt-6.2-sol`, or any model your local `codex` CLI supports), while your host agent absorbs the prompt wrangling, isolated git worktrees, JSONL real-command auditing, and rework loops. You read clean human prose and verified diffs instead of fighting a chat window.

## Why Not Talk to GPT / Codex Directly? (Backed by Real Studies)

GPT coding models have a notorious personality problem: **they are mistake-averse perfectionists who wrap every answer in lawyer-grade CYA disclaimers, run SHA-256 checksums on routine file copies, invent paranoid "security boundaries" on 3-line patches, and dodge taking responsibility**. Left alone in a chat box with a developer, you end up enduring the classic GPT routine:

| Infamous GPT / Codex Habit | What It Sounds Like in Direct Chat | How `Codex-use` Neutralizes It |
| --- | --- | --- |
| **Lawyer-grade disclaimers & zero accountability** | Ask a routine config question and get a wall of hedging (*"this does not constitute formal guidance"*, *"production must rely on official conclusions"*, *"local sample is not a performance guarantee"*), or stall on edits with *"before I proceed, please confirm..."* and *"here are suggested next steps you can run yourself."* | Built-in finish-the-slice contract authorizes direct, decisive edits inside a safe git worktree and resumes the same thread if the worker stops early. |
| **Obsessive SHA-256 checks & paranoid safety boundaries** | Computing before-and-after SHA-256 hashes just to copy a local file, turning a 3-line fix into a lecture on "security boundaries" and secondary admin auth, and padding simple code with unrequested shims and silent `try/except` blocks just to avoid blame. | Explicit ban list in every `ship` template plus mandatory host `git diff` auditing against a quantitative scope budget. |
| **That infamous GPT tone** | Compliance-department caveats, sycophantic filler (*"Great question! It's important to note..."*), circular hedging without a straight answer, or cryptic reasoning shorthand on long tasks. | Your upbeat, confident host agent (Gemini in Antigravity, Grok Bot, or DSH) buffers the entire conversation and rewrites the verified outcome in clear, normal human prose. |
| **Trust-me-bro verification** | Claiming *"all tests pass"* in prose without proving what actually ran. | `drive.py` parses `--json` JSONL streams to verify real executed commands and exit codes, plus enforces a strict JSON Schema receipt (`--output-schema`). |

What Codex actually responds well to is **an optimistic, confident coach** handing it a safe isolated git worktree, reassuring it that a clean baseline commit has its back, cheering on clean slices, and translating the verified result back into human language. Even [OpenAI's own GPT-6.2 prompting guidance](https://developers.openai.com/api/docs/guides/latest-model) explicitly notes that GPT-6.2 leaks reasoning abbreviations and jargon on long tasks and pauses early to propose next steps unless wrapped with clear autonomy prompts.

Recent empirical studies show that **directly supervising and chatting with AI tools takes a real, measurable toll on your mind and mood**:

| Study | What it measured | Key finding |
| --- | --- | --- |
| **BCG x *Harvard Business Review* (Mar 2026)**, Bedard, Kropp et al. ([HBR](https://hbr.org/2026/03/when-using-ai-leads-to-brain-fry)) | Survey of 1,488 full-time US workers on AI oversight fatigue | Coined **"AI brain fry"**: excessive direct interaction with or oversight of AI tools triggers mental fog, headaches, slower decisions, and focus loss (reported by 14% of AI users, elevated in software engineering). |
| **Colorado State University (2026)**, White, Trinkenreich et al. ([arXiv:2611.12019](https://arxiv.org/html/2611.12019v1)) | Objective real-time cognitive workload (tDRT) during AI-assisted code reading | Direct AI interaction created a dual-task penalty that raised **objective cognitive load by +11.2%**, even while developers felt their workload was unchanged. |
| **METR Randomized Controlled Trial (Jul 2025)** ([METR](https://metr.org/blog/2025-07-10-early-2025-ai-experienced-os-dev-study/)) | 16 experienced open-source maintainers across 246 real repository issues | Direct AI tool usage made tasks take **19% longer** on average, even though developers believed they were 20% faster, exposing the hidden tax of manual prompting and rework. |
| **MIT Media Lab x OpenAI (2025)**, Fang, Maes, Agarwal et al. ([MIT Media Lab](https://www.media.mit.edu/publications/how-ai-and-human-behaviors-shape-psychosocial-effects-of-chatbot-use-a-longitudinal-controlled-study)) | 4-week RCT (n = 981, >300k messages) on extended ChatGPT use | Higher voluntary direct chatbot usage consistently correlated with worse psychosocial outcomes across loneliness, reduced real-world socialization, emotional dependence, and problematic use. |
| **Stanford x CMU (*Science* 2026)**, Cheng, Jurafsky et al. ([arXiv:2510.01395](https://arxiv.org/html/2510.01395)) | 11 frontier LLMs + two preregistered studies (n = 1,604) on sycophancy | Models affirmed users **50% more than humans**, promoting unhealthy dependence rather than grounded feedback (see also the [*npj Digital Medicine* 2026 scoping review](https://www.nature.com/articles/s41746-026-03054-x)). |

*Engineering note, not medical advice: the point is simple. Humans are bad at babysitting verbose, quirky worker models turn by turn, and it ruins your mood. Put a structured buffer agent in the middle so your brain stays clear and your workday feels lighter.*

## What Changes When You Use `Codex-use`

- **Better mood, zero direct Codex wrangling.** Talk normally to the host agent you actually enjoy using. It writes structured briefs from built-in templates, handles up to 2 automatic `auto-fix` resume rounds, and reports back in clear human prose.
- **Pick any GPT model, effort tier, and `--fast` / `--ultrafast` speed per task.** Pass `--model <model-id>` (including shorthands `6.2sol` / `sol` -> `gpt-6.2-sol` and `6.2a` / `astra` -> `gpt-6.2-astra`), `--effort low|medium|high|xhigh` (shorthands `l`, `m`, `h`, `xh`), and optional `--fast` (`service_tier="priority"`) or `--ultrafast` (`service_tier="ultrafast"`, mutually exclusive) on `run`, `resume`, or `attach`. `drive.py` blocks unsupported `ultra` effort/tiers before spawning, isolates headless `codex exec` runs from slow desktop MCP boots by default (`-c mcp_servers={}`, opt back in via `--with-mcp`), snapshots `pre_existing_dirty_files` before launching so baseline dirty files are never confused with worker edits, enforces `--idle-timeout <sec>` (`exit 124`) against stalled turns, and prepends a 1-line subagent preamble skipping workflow-routing skills unless `--raw-prompt` is passed.
- **No more trusting prose claims.** `drive.py` captures `--json` event streams and returns a compact `AuditSummary` listing real executed commands, real exit codes, changed files, `pre_existing_dirty_files` (when dirty), and strict JSON Schema receipts (`--output-schema`).
- **Isolated git worktrees, `fsmonitor` hygiene, and archive-tag cleanup.** Every `ship` slice runs in its own linked git worktree protected by an exclusive file lock (`exit code 3` on collision), passes `-c core.fsmonitor=false` (and `--no-ext-diff --no-textconv`) on git calls to prevent background fsmonitor daemons from holding worktrees open, excludes `.codex-use/` in `.git/info/exclude`, and supports `worktree remove --delete-branch` or `worktree remove --archive-tag` (tagging `archive/<slug>` at worktree HEAD before removing the worktree and branch).
- **Codex Desktop left-sidebar visibility (`run --daemon`) & live TUI `attach [--create]`.** Antigravity Desktop and local hosts can run `drive.py run --worker codex --daemon ...` with zero external fleet server: `drive.py` honors `CODEX_APP_SERVER_WS_URL` (loopback `ws://` or `unix:///`) before auto-starting `$CODEX_HOME/app-server-control/app-server-control.sock`, resolves linked worktrees back to the main repository's `projectId` (`project/list` + `project/create`) so worktree slices appear directly under the main project in Codex Desktop's left sidebar, and unsubscribes on exit without archiving (releasing the writer lock so Codex Desktop opens the session in-place without `"fork in another chat"`; pass `--archive` to hide ephemeral runs). `drive.py attach --cwd /path/to/repo [--create]` pairs over `AF_UNIX` or `--remote ws://host:port` using pipelined JSON-RPC without stealing writer locks, binds `--create` threads to `projectId`, recovers 0-turn empty-rollout threads automatically, wakes early if a TUI pauses for terminal approval, and cleanly unsubscribes on exit.

## A Hackable Framework, Not a Rigid Black Box

`Codex-use` is intentionally built as a **small, readable workflow framework** that any agent can adopt and customize:

- **One zero-dependency Python 3.10+ script (`skills/codex-use/scripts/drive.py`)** plus plain Markdown rules (`SKILL.md`, `workers/`, `hosts/`, `templates/`).
- **Honest machine compatibility note.** Out of the box, `drive.py` targets macOS and Linux (using POSIX `fcntl` file locks and local `codex` / `dsh` CLIs) and will not match every workstation or OS verbatim. Because the codebase is flat and has zero third-party packages, a light edit (for example swapping `fcntl` for `msvcrt` on Windows, adding a custom worker adapter to `ADAPTERS`, or tuning the templates to your team's checks) adapts it cleanly to almost any machine or agent workflow.

## Architecture (Host x Worker)

```text
You (calm & happy)
  -> Host Agent (Antigravity / Grok Bot / DSH / Claude Code / any SKILL.md agent)
       -> skills/codex-use/SKILL.md          (worker-agnostic scout / ship / attach / review protocol)
       -> skills/codex-use/scripts/drive.py  (preflight, worktree lock, CLI builder, TUI attach, JSONL auditor)
            ├─ CodexAdapter + workers/codex.md   (headless exec/resume/review + Layer A live TUI attach)
            └─ DshAdapter   + workers/dsh.md     (dsh --profile headless)
```

Everything required at runtime lives inside `skills/codex-use/`. Copying or symlinking that single folder preserves every script, schema, template, and relative link.

## Installation

### Universal (`~/.agents/skills`)

Symlink the self-contained skill folder so any `SKILL.md`-compatible agent discovers it:

```bash
git clone https://github.com/semantic-craft/Codex-use.git Codex-use
mkdir -p ~/.agents/skills
ln -s "$(pwd)/Codex-use/skills/codex-use" ~/.agents/skills/codex-use
```

### Antigravity

The repository ships a root `plugin.json` manifest targeting Antigravity. Clone the repository into your Antigravity plugins directory, or symlink `skills/codex-use` into `~/.agents/skills/codex-use`.

### Grok Bot

The repository ships `.grok-plugin/plugin.json` pointing `skills` to `./skills` with zero MCP servers required. Install the repository as a local Grok Bot plugin and enable **Execution on this computer** so `drive.py` reaches your local git repo and worker CLIs.

### DeepSeek Harness (DSH)

The repository ships `package.json` and `cordis.patch.yml` registering `@deepseek-ai/dsh-skill-filesystem`. Install it as a DSH bundle or verify the overlay directly:

```bash
dsh --profile headless --patch /path/to/Codex-use/cordis.patch.yml --dump-config
```

## Quickstart

### 1. Preflight + isolated worktree in one command

```bash
python3 skills/codex-use/scripts/drive.py worktree create \
  --repo /path/to/repo \
  --task fix-retry \
  --preflight \
  --worker codex
```

Standalone preflight for read-only `scout` runs:

```bash
python3 skills/codex-use/scripts/drive.py preflight --worker codex --cwd /path/to/repo
python3 skills/codex-use/scripts/drive.py preflight --worker dsh --cwd /path/to/repo
```

### 2. Read-only `scout` with an explicit GPT model

```bash
python3 skills/codex-use/scripts/drive.py run \
  --worker codex \
  --daemon \
  --fast \
  --model gpt-6.2-astra \
  --mode scout \
  --effort medium \
  --cwd /path/to/repo \
  --prompt "Trace how request retries are configured and list the exact files and lines."
```

### 3. Isolated `ship` with strict receipt schema and optional screenshot

Draft the brief from `skills/codex-use/templates/` (`scout-task.md`, `ship-task.md`, or `bugfix-task.md`) under `<worktree>/.codex-use/` (auto-excluded via `.git/info/exclude`):

```bash
python3 skills/codex-use/scripts/drive.py run \
  --worker codex \
  --daemon \
  --ultrafast \
  --model 6.2sol \
  --mode ship \
  --effort h \
  --idle-timeout 120 \
  --cwd /path/to/.worktrees/repo/fix-retry \
  --base <base_sha> \
  --schema skills/codex-use/schemas/receipt.schema.json \
  --image /path/to/mockup.png \
  --prompt-file /path/to/.worktrees/repo/fix-retry/.codex-use/fix-retry.md
```

### 4. Same-thread `resume` (`auto-fix`, max 2 rounds)

```bash
python3 skills/codex-use/scripts/drive.py resume \
  --worker codex \
  --session <session_id> \
  --mode ship \
  --cwd /path/to/.worktrees/repo/fix-retry \
  --base <base_sha> \
  --prompt "Fix the off-by-one guard in src/retry.py:42 and re-run python3 -m unittest."
```

### 5. Zero-setup live TUI `attach` and `--create`

List active terminal `codex` TUI sessions (pass `--ensure-daemon` to auto-start the local daemon), send a structured slice into an open TUI queue, or pass `--create` to boot a warm daemon thread when none is loaded yet:

```bash
python3 skills/codex-use/scripts/drive.py sessions --cwd /path/to/repo --ensure-daemon

python3 skills/codex-use/scripts/drive.py attach \
  --cwd /path/to/repo \
  --create \
  --fast \
  --mode ship \
  --schema skills/codex-use/schemas/receipt.schema.json \
  --prompt-file /path/to/repo/.codex-use/fix-retry.md
```

`attach` fails closed (`exit 2`) if multiple TUI sessions match `--cwd` without `--session` or `--latest`, distinguishes Codex Desktop / VS Code Layer B writer locks (`exit 3`), never auto-approves terminal prompts (`status="approval_required"` unless `--wait-for-approval` is passed), leaves `--create` threads warm in the daemon for high cache-hit reuse (`attach --cwd` or `codex resume <session_id>`), and supports `--remote ws://host:port` for remote app-servers.

### 6. Non-interactive `review`, log `audit`, and cache-safe cleanup

```bash
python3 skills/codex-use/scripts/drive.py review --worker codex --model 6.2a --cwd /path/to/worktree --base main
python3 skills/codex-use/scripts/drive.py audit --worker codex --log /tmp/codex-use-logs/run.jsonl --cwd /path/to/worktree --base <base_sha>
python3 skills/codex-use/scripts/drive.py worktree remove --repo /path/to/repo --worktree /path/to/.worktrees/repo/fix-retry --delete-branch
python3 skills/codex-use/scripts/drive.py worktree remove --repo /path/to/repo --worktree /path/to/.worktrees/repo/fix-retry --archive-tag
```

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## Related Community Projects

If you are exploring different ways to orchestrate local OpenAI Codex from Google Antigravity (or other MCP hosts), these community repositories and writeups offer useful alternative designs and trade-offs:

| Project / Writeup | Approach & Highlights |
| --- | --- |
| [lbc9168/antigravity-codex-worker](https://github.com/lbc9168/antigravity-codex-worker) | Pure Antigravity Skill + Shell/PowerShell launcher feeding task specs over `stdin` to `codex exec` in the same workspace, with `git diff` acceptance and a 2-round `resume` cap (zero MCP). |
| [Lyl101010/antigravity-codex-monitor](https://github.com/Lyl101010/antigravity-codex-monitor) | Native Antigravity MCP App side-pane that streams `codex exec` commands, syntax-highlighted diffs, and token/cache metrics every 0.8s via local fingerprint polling, paired with `--worktree` dispatch scripts. |
| [19zbhy/antigravity-codex](https://github.com/19zbhy/antigravity-codex) | On-demand `/codex` plugin with an HTTP status sidecar, 1-turn interactive picker cards, `state_5.sqlite` session discovery, Desktop lock prompts (`--quit-app-on-lock` vs `fork`), and `--adversarial` read-only review. |
| [yoli-mi/agy-codex-bridge](https://github.com/yoli-mi/agy-codex-bridge) | Zero-dependency Node.js stdio MCP server supporting case-insensitive `/codex 6.2sol xh` model/effort shorthands, habit-ranked menus filtered to the latest GPT generation, and plain-language translation. |
| [Koala973/antigravity-lead-codex](https://github.com/Koala973/antigravity-lead-codex) | Node.js `node:sqlite` MCP App side-pane console (live 5h/weekly quota rings, inline diffs, pixel cat) paired with an optional isolated-worktree Python dispatcher (`dispatch.py`) and scoped Computer Use verification relay. |
| [Kiraliang954321/antigravity-codex-subagent](https://github.com/Kiraliang954321/antigravity-codex-subagent) | Stateful Node.js MCP plugin over `@openai/codex app-server --stdio` JSON-RPC v2 with persistent `sessionKey` threads, warm worker pools, mid-turn `steer`, `compact`, and a `~/.codex/config.toml` settings UI. |
| [ballShell/codex-bridge](https://github.com/ballShell/codex-bridge) | Antigravity 2.0 dual-model plugin (`codex_plan` / `codex_run` / `codex_review`) with a 6-state pixel-dragon monitor sidecar, ~80% soft duration prompts + hard process-tree timeouts, idle watchdogs, and dirty-file snapshots. |
| [JLA97/codex-bridge](https://github.com/JLA97/codex-bridge) | Zero-dependency JSON-RPC 2.0 MCP client connecting directly to local `codex app-server` for lock-free `Codex.app` thread reads, `fork`/`resume`, interactive approval callbacks, and native `review/start`. |
| [dailg-g/ACB](https://github.com/dailg-g/ACB) | Zero-dependency Node.js MCP plugin running `codex exec` / `resume` in the same workspace with `owned_paths` prefix write locks, concurrency/serial resource caps, and Windows Store `codex.exe` auto-discovery. |
| [JimmyLiao: Cross-Model Workflow on Google Antigravity](https://memo.jimmyliao.net/p/google-antigravity) | Early architectural writeup combining lightweight global `SKILL.md` entries, non-blocking `invoke_subagent`, `codex exec`, and Antigravity Reactive Wakeup (zero polling) with 5h/weekly quota awareness. |

## License

Licensed under the [MIT License](LICENSE).

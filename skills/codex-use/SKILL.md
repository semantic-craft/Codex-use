---
name: codex-use
description: Drive headless coding workers (Codex CLI, DeepSeek Harness), dispatch warm Layer A daemon runs, or attach to live terminal Codex TUIs with isolated git worktrees, diff gates, and JSONL command verification.
---

# codex-use

Delegate `scout`, `ship`, or `review` slices to headless CLIs (`codex`, `dsh`), warm Layer A daemon threads (`run --daemon`, `attach --create`), or live `codex` TUIs via [`scripts/drive.py`](scripts/drive.py).

- **`codex-use`:** local `scout`/`ship`/`review` slices with worktree + diff gates, Desktop-visible `run --daemon`, `--fast`/`--ultrafast`/`--service-tier`, or live TUI `attach`.
- **Use an MCP fleet orchestrator (if installed):** MCP-managed multi-session fleets, persistent plans/goals, or remote steering/approvals.

## 1. CLI Quick Reference (Black-Box Rule)

Run [`scripts/drive.py`](scripts/drive.py) as a black-box CLI. Never open `scripts/drive.py` with `read_file`; use `drive.py <subcmd> --help`.

| Subcommand | Canonical flags | Behavior |
| --- | --- | --- |
| `preflight` | `--worker <codex\|dsh> --cwd <repo>` | Standalone check (`scout`). |
| `worktree create` | `--repo <r> --task <slug> --preflight --worker <w> [--base <ref>]` | Preflights, creates worktree + `base_sha`, excludes `.codex-use/`. |
| `run` | `--worker <w> --mode <scout\|ship> --cwd <d> --prompt-file <f> [--daemon [--archive] [--no-auto-daemon]] [--fast \| --ultrafast \| --service-tier <tier>] [--with-mcp] [--raw-prompt] [--model <id>] [--effort low\|medium\|high\|xhigh\|max\|ultra] [--idle-timeout <s>] [--schema <s>] [--image <p>...] [--base <sha>] [--full-output]` | Compact `AuditSummary`. `--daemon` binds worktrees to main `projectId` and unsubscribes lock-free (`--archive` hides). |
| `resume` | `--session <id>` + `run` flags | Continues thread under `ship` lock. |
| `sessions` | `[--cwd <d>] [--ensure-daemon] [--remote <url>]` | Lists Layer A threads + Layer B locks (`--ensure-daemon` starts daemon). |
| `attach` | `--cwd <d> [--session <id> \| --latest \| --list \| --create] [--with-mcp] [--fast \| --ultrafast \| --service-tier <tier>] [--mode scout\|ship] [--effort <lvl>] --prompt-file <f> [--idle-timeout <s>] [--schema <s>] [--timeout <s>] [--wait-for-approval] [--remote <url>]` | Pairs via `codex-backend`; `--create` binds `projectId` and starts on `not_found`. |
| `review` | `--worker codex --cwd <d> [--model <id>] [--base <br> \| --uncommitted \| --commit <sha>] [--prompt-file <f>]` | Non-interactive diff review (`dsh` exits `1`). |
| `audit` | `--worker <w> --log <jsonl> [--cwd <d>] [--base <sha>] [--full-output]` | Re-parses `exec`, `daemon`, or `attach` JSONL into `AuditSummary`. |
| `worktree remove` | `--repo <r> --worktree <wt> [--delete-branch \| --archive-tag [tag]] [--force]` | Cleans caches/`.worktrees`; `--archive-tag` tags `archive/<slug>` before removal; fails closed on dirty files. |

## 2. Boundaries, Modes, and Profiles

- **Host:** owns scope, worktrees, diff audit (`pre_existing_dirty_files`), local verify, mandatory worktree cleanup, and clean replies (no raw JSONL/shorthand). Don't trust GPT/Codex by default: verify claims yourself first against file:line and real command output, and ignore anything out of scope so a worker never talks you into rewriting the repository.
- **Worker:** one slice (`run`/`resume`) or daemon/TUI turn (`run --daemon`/`attach`). Exclusive `ship` lock (`exit 3`); prepends preamble unless `--raw-prompt`.
- **Layer A `attach`:** exits `2` on ambiguity, `3` on Layer B locks; never auto-approves (`--wait-for-approval` waits).
- **Modes:** `scout` (read-only; no worktree/edits/push/PR), `ship` (Section 3), `review` (`drive.py review` or blind host review).
- **Profiles:** [`workers/codex.md`](workers/codex.md), [`workers/dsh.md`](workers/dsh.md), [`hosts/antigravity.md`](hosts/antigravity.md), [`hosts/grok-bot.md`](hosts/grok-bot.md), [`hosts/dsh.md`](hosts/dsh.md), [`templates/scout-task.md`](templates/scout-task.md), [`templates/ship-task.md`](templates/ship-task.md), [`templates/bugfix-task.md`](templates/bugfix-task.md), [`schemas/receipt.schema.json`](schemas/receipt.schema.json).

## 3. Three-Phase `ship` Gate

**Phase 1 (Setup).** Lock goal, non-goals, core types, and verify command. Run `worktree create --repo <repo> --task <slug> --preflight --worker <w>` for `worktree` + `base_sha`.

**Phase 2 (Execution).** Draft from [`templates/ship-task.md`](templates/ship-task.md) or [`templates/bugfix-task.md`](templates/bugfix-task.md) in `<worktree>/.codex-use/<task>.md` (`info/exclude`, never `.gitignore`) and run `drive.py run` (`--daemon`, `--service-tier`, `--idle-timeout`) with `--schema skills/codex-use/schemas/receipt.schema.json`:

1. **Finish-the-slice:** complete in one turn with reversible assumptions logged; no extra worktrees, pushes, PRs, or side effects.
2. **Ban list:** no unrequested abstractions, shims, error swallowing, narrating comments, or code-golfing.
3. **Budget & etiquette:** file/line budget, one verify command, bounded concurrency, no focus stealing, clean temp state.
4. **Receipt:** JSON matching [`schemas/receipt.schema.json`](schemas/receipt.schema.json).

**Phase 3 (Audit, triage, cleanup).** Check: (1) `commands`/exit codes, `errors`, `receipt_valid`, `pre_existing_dirty_files`; (2) `git -C <wt> diff <base_sha>..HEAD` + `git status --short` vs ban list; (3) local verify in `<wt>`.

- **`auto-fix`:** bugs, edge cases, failing tests, or slop. Cap at **2 `drive.py resume` rounds**; escalate blocker, `git diff`, and test output if still failing.
- **`ask-user`:** product behavior, external contracts, irreversible actions, or scope tradeoffs. **Silence or timeout is never consent, rejection, or permission to skip.**

Blind-review high-risk diffs. Always clean up via `worktree remove --delete-branch` or `--archive-tag` (if kept, name path + reason).

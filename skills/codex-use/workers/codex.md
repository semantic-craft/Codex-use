# Worker Profile: Codex CLI (`--worker codex`)

Load for `--worker codex`.

## 1. CLI and Daemon Contract (`codex-cli 0.171.0`)

- `exec`: `codex exec -s <read-only|workspace-write> -C <cwd> -c model_reasoning_effort="<effort>" [-c mcp_servers={}] [-c service_tier="<priority|ultrafast>"] --json [--output-schema <s>] [--image <p>...] -`
- `exec resume`: `codex exec resume <id> --json [-c model_reasoning_effort="<effort>"] [-c mcp_servers={}] [-c service_tier="<priority|ultrafast>"] [--image <p>...] -` (subprocess `cwd`, never `-s`/`-C`).
- **Isolation & watchdogs:** `-c mcp_servers={}` unless `--with-mcp`; subagent preamble unless `--raw-prompt`; snapshots `pre_existing_dirty_files`; `--idle-timeout <sec>` kills stalled turns (`exit 124`); git calls pass `-c core.fsmonitor=false`.
- `run --daemon`: checks `CODEX_APP_SERVER_WS_URL` (loopback `ws://`/`unix:///`, no auto-start) then `$CODEX_HOME/app-server-control/app-server-control.sock`. Binds worktrees to main repo `projectId` (`project/list` + `project/create`) in Codex Desktop's left sidebar, then calls `thread/unsubscribe` without `thread/archive` (opens in-place without `"fork in another chat"`; `--archive` hides).
- `sessions` / `attach`: WebSocket (`codex-backend`). `attach --create` binds `projectId` and boots a warm thread on `not_found`. Recovers 0-turn rollouts, never auto-approves (`--wait-for-approval` waits), unsubscribes on exit.
- `review` & binary: `codex exec review --json [--base <br> | --uncommitted | --commit <sha>] [-]`; checks `PATH` then `~/.codex/packages/standalone/current/bin/codex`.

## 2. Shorthands, Effort, and Speed (`ultra` Forbidden)

- **Models:** `6.2sol`/`62sol`/`6.2s`/`sol` -> `gpt-6.2-sol`; `6.2a`/`62a`/`6.2astra`/`astra` -> `gpt-6.2-astra`.
- **Effort:** `low|medium|high|xhigh` (`l`/`lo`, `m`/`med`/`mid`/`md`, `h`/`hi`, `x`/`xh`/`xhi`; `ultra`/`ultrafast`/`u`/`ul`/`ult` on `--effort` exit `2`).
- **Tier:** `--fast` (`priority`) or `--ultrafast` (`ultrafast`), mutually exclusive (`ultra` forbidden).

## 3. GPT-6.2 Prompting Rules

1. **Reuse & tests:** cite exact files/symbols; reuse helpers; add tests only when requested or closing a bug gap.
2. **One-turn finish:** log reversible assumptions; never stop at "suggested next steps."
3. **Clear prose:** domain terms, active voice, front-loaded conclusions, self-contained output.
4. **Subagents & `resume`:** `"use subagents as needed"` only for parallel work; affirm sound work on `resume` with `file:line` fixes.
5. **UI & `AGENTS.md`:** specify UI style up front without filler badges; keep `AGENTS.md` to non-inferable rules.

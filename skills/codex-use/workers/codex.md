# Worker Profile: Codex CLI (`--worker codex`)

## 1. CLI and Daemon Contract (`codex-cli 0.171.0`)

- `exec`: `codex exec -s <read-only|workspace-write> -C <cwd> -c model_reasoning_effort="<effort>" -c shell_environment_policy.inherit="core" [-c mcp_servers={}] [-c service_tier="<tier>"] --json [--output-schema <s>] [--image <p>...] -`
- `exec resume`: `codex exec resume <id> --json [-c sandbox_mode="read-only"] [-c model_reasoning_effort="<effort>"] -c shell_environment_policy.inherit="core" [-c mcp_servers={}] [-c service_tier="<tier>"] [--image <p>...] -`
- **Isolation:** `-c mcp_servers={}` unless `--with-mcp`; preamble unless `--raw-prompt`; snapshots `pre_existing_dirty_files`; `--idle-timeout` exits `124`; git passes `-c core.fsmonitor=false -c core.hooksPath=/dev/null`.
- `run --daemon` / `attach`: checks `CODEX_APP_SERVER_WS_URL` (loopback `ws://`/`unix:///`) then `$CODEX_HOME/app-server-control/app-server-control.sock`. Binds worktrees to main `projectId`, unsubscribes lock-free (`--archive` hides), recovers 0-turn rollouts, never auto-approves (`--wait-for-approval` waits).
- `review` & binary: `codex exec review --json [--base <br> | --uncommitted | --commit <sha>] [-]`; checks `PATH` then `~/.codex/packages/standalone/current/bin/codex`.

## 2. Shorthands, Effort, and Tier

- **Models:** `6.2sol`/`62sol`/`6.2s`/`sol` -> `gpt-6.2-sol`; `6.2a`/`62a`/`6.2astra`/`astra` -> `gpt-6.2-astra`.
- **Effort:** `low|medium|high|xhigh|max|ultra` (`l`/`lo`, `m`/`med`/`mid`/`md`, `h`/`hi`, `x`/`xh`/`xhi`, `mx`, `u`/`ul`/`ult`).
- **Tier:** `--fast` (`priority`), `--ultrafast` (`ultrafast`), or `--service-tier <priority|ultrafast|ultra>`.

## 3. GPT-6.2 Prompting Rules

1. **Reuse & tests:** cite exact files/symbols; reuse helpers; add tests only when requested or closing a bug gap.
2. **One-turn finish:** log reversible assumptions; never stop at "suggested next steps."
3. **Clear prose:** domain terms, active voice, front-loaded conclusions, self-contained output.
4. **Subagents & `resume`:** `"use subagents as needed"` only for parallel work; affirm sound work on `resume` with `file:line` fixes.
5. **UI & `AGENTS.md`:** specify UI style up front without filler badges; keep `AGENTS.md` to non-inferable rules.

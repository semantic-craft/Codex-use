# Host Guide: Antigravity

Load when Antigravity Desktop orchestrates `codex-use` standalone.

- **Default (`run --daemon`):** run `drive.py run --worker codex --daemon` (`--fast`/`--ultrafast`, `--idle-timeout`) via `run_command` (`WaitMsBeforeAsync: 5000` for quick `scout`/`sessions`, `500` + `NotificationTimeoutSeconds` for background runs). Never poll or `sleep`. Binds worktrees to the main project in Codex Desktop's left sidebar and unsubscribes on exit (no writer lock, no `"fork in another chat"`, no archive unless `--archive`).
- **Live TUI `attach`:** run `drive.py attach --cwd <repo> [--create]` async; wakes on `approval_required`/`user_input_required` (`--wait-for-approval` waits).
- **Paths, review & cleanup:** literal absolute paths, briefs in `<worktree>/.codex-use/`, blind-review high-risk diffs via `invoke_subagent`, and always clean up worktrees (`worktree remove --delete-branch` or `--archive-tag`; if kept, name path + reason).

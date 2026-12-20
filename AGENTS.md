# Repository agent preferences

- Use `uv` to install Python packages, synchronize the locked environment, and run Python tools. Keep `uv.lock` aligned with `pyproject.toml`.
- Preserve the declared Python 3.11 minimum and Python 3.11-3.15 validation range unless the user explicitly requests a support-policy change.
- Commit completed work before moving to the next implementation step.
- After a feature is complete, the targeted/full relevant tests pass, and the worktree contains only intended changes, create a commit proactively without waiting for another reminder.
- If the user says work looks good, then requests follow-up fixes, and those fixes are verified successfully, commit the completed result proactively once the overall request is finished.
- Keep commits focused and preserve any unrelated commits or worktree changes.
- Include `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>` in commits created by Copilot.

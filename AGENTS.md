# Binorg agent instructions

## Commands

- Install the locked development environment: `uv sync --locked --all-groups`
- Run the app for local work: `uv run flask --app app run`
- Run the full suite: `uv run python -W error::ResourceWarning -m pytest -q`
- Run one test by node ID, for example: `uv run python -m pytest tests/test_app.py::test_item_lifecycle_and_search -q`
- Verify a lockfile change: `uv lock --check`

Run Python changes through `uv`; do not use `pip` to mutate the project environment. Keep `uv.lock` synchronized with `pyproject.toml`.

Python 3.11 through 3.15 are supported and should be checked locally when compatibility matters. The declared floor is 3.11, and dependency versions are pinned exactly to preserve reproducible installs. Use `uv sync --locked --all-groups --python <version>` when checking a specific supported interpreter.

An opt-in live hardware test exists at `tests/test_app.py::test_live_niimbot_print_uses_production_path`. Enable it with `BINORG_LIVE_PRINTER_TEST=1`; optionally set `BINORG_LIVE_PRINTER_ADDRESS` when multiple printers are nearby. This test sends a real label, so run it only when the printer is powered on and printing is intended.

## Architecture

`app.py` is the composition root and exposes the Flask `create_app` factory plus the WSGI-level `app`. Routes, startup schema creation, additive schema migration, SQLite access, photo processing, and printer dispatch all live there. `printer.py` owns label image generation and the Niimbot BLE, CUPS, and ZPL transport implementations.

The UI is server-rendered Jinja plus HTMX. User-facing routes select a full page or fragment through `render_view`: normal requests render `templates/<feature>_page.html`, while requests with the `HX-Request` header render `templates/fragments/<feature>.html`. Mutation endpoints return the smallest replacement fragment for the targeted HTMX region rather than redirecting unless normal navigation is intended.

SQLite is accessed through `get_db()` on Flask's `g` and closed by an app-context teardown. `init_db()` creates the schema and applies small additive migrations at application startup; there is no separate migration framework. Runtime databases, uploaded photos, and generated QR files are deployment state. The database lives under Flask's instance path, while media paths stored in SQLite are relative to `static/`.

Browser-only capabilities are implemented in `static/js/`: camera/voice APIs, client-side photo conversion, and print request status. The server repeats image validation and conversion, so browser-side transformations must remain an optimization rather than a trust boundary.

Printer requests enter through `/bins/<id>/print_combined` in `app.py`. Niimbot printing is asynchronous Bleak work invoked synchronously by Flask: discovery matches a paired address to the advertised BLE device, selects a writable/notify characteristic, sends framed image rows, and waits for acknowledgements. CUPS and ZPL remain separate synchronous transports.

## Repository conventions

- New mutating endpoints participate in the app-wide CSRF and optional-password checks in `create_app()`. HTML forms send a hidden `csrf_token`; HTMX buttons send `X-CSRF-Token`.
- Keep HTMX full-page and fragment templates behaviorally aligned. If a route uses `render_view`, add both the page wrapper and fragment implementation and preserve `hx-target`/`hx-push-url` behavior.
- After HTMX swaps, JavaScript that binds new controls must handle `htmx:afterSwap`; use existing `data-*` markers rather than binding only to initial DOM elements.
- Preserve browser feedback for long operations. The print button uses `data-print-button` and the status element to show connection progress and server response text.
- User-upload paths must stay relative to `static/`, be passed through `secure_filename`, and be validated by Pillow on the server. Preserve generated QR and photo lifecycle behavior when changing item or bin flows.
- Keep printer protocol work in `printer.py`; route code should select the configured transport and translate transport failures into an HTTP response and server log.
- Tests use `create_app(test_config)` with temporary database, upload, and QR directories. Exercise routes through Flask's test client for production behavior; mock only the external BLE boundary unless the live-printer test is explicitly enabled.
- The full local test command treats `sqlite3` `ResourceWarning` leaks as errors. Register teardown handlers before operations that open request/app-context database connections.
- Camera scanning and browser dictation require a secure context; document `localhost`/HTTPS assumptions when changing those flows.

## Agent workflow

- For browser testing and debugging in VS Code, prefer its built-in browser tools when available. In other agents or when those tools are unavailable, Playwright MCP is appropriate; prefer Microsoft Edge unless another browser or cross-browser testing is explicitly requested.
- Preserve the declared Python 3.11 minimum and Python 3.11-3.15 validation range unless the user explicitly requests a support-policy change.
- Commit completed work before moving to the next implementation step.
- After a feature is complete, the targeted/full relevant tests pass, and the worktree contains only intended changes, create a commit proactively without waiting for another reminder.
- If the user says work looks good, then requests follow-up fixes, and those fixes are verified successfully, commit the completed result proactively once the overall request is finished.
- Keep commits focused and preserve any unrelated commits or worktree changes.
- Include `Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>` in commits created by Copilot.

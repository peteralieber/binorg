# Home-server deployment

## Recommended setup

- Use uv to synchronize dependencies: `uv sync`.
- Run Binorg behind a reverse proxy that provides HTTPS.
- Bind Gunicorn to the home LAN interface or localhost behind the proxy.
- Set `BINORG_SECRET_KEY` to a persistent random value.
- Set `BINORG_AUTH_PASSWORD` for shared-household authentication.
- Set `BINORG_CSRF_ENABLED=true` for browser mutation protection.

Example:

```sh
export BINORG_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export BINORG_AUTH_PASSWORD='choose-a-household-password'
export BINORG_CSRF_ENABLED=true
uv run gunicorn --bind 127.0.0.1:8000 --workers 2 app:app
```

Camera and built-in browser voice dictation require HTTPS. A reverse proxy can use an internal certificate or a trusted LAN certificate. `http://localhost` is the only convenient no-certificate camera context.

## Backups

Binorg stores inventory data in `instance/inventory.sqlite` and uploaded/generated images in `static/photos/` and `static/qr/`.

Stop writes briefly and copy all three locations, or use SQLite's backup API:

```sh
uv run python - <<'PY'
import sqlite3
from pathlib import Path

source = sqlite3.connect("instance/inventory.sqlite")
Path("backups").mkdir(exist_ok=True)
destination = sqlite3.connect("backups/inventory.sqlite")
source.backup(destination)
destination.close()
source.close()
PY

tar -czf "binorg-backup-$(date +%Y%m%d).tar.gz" backups/inventory.sqlite static/photos static/qr
```

Test restore by copying the database and image folders into a separate instance directory and running the test suite or opening the app against that copy.

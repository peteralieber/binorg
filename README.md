# Binorg

Binorg is a small, self-hosted home-inventory app. Create labeled bins, record their contents and item photos, search across bins, scan a QR label to open its bin, and print browser or Bluetooth thermal labels.

## Features

- Bin creation with per-bin QR codes
- Mobile-first add-item flow with camera capture and built-in browser dictation
- HTMX item creation, editing, and deletion
- Image uploads for common web image formats
- Cross-bin item search, including bin names
- Browser-printable QR labels
- Printer adapters for Niimbot BLE, CUPS queues, and ZPL network printers

## Run locally

Binorg requires Python 3.11 or later and is tested on Python 3.11 through 3.15. Bluetooth support is only required when using thermal printing.

```sh
uv sync
uv run flask --app app run
```

Open `http://127.0.0.1:5000`. The SQLite database is stored in Flask's instance directory. Uploaded photos and generated QR images are stored under `static/`.

For a LAN/home-server deployment, use a reverse proxy for HTTPS and keep the app on a trusted network:

```sh
uv sync
export BINORG_SECRET_KEY='<long-random-value>'
export BINORG_AUTH_PASSWORD='<household-password>'
export BINORG_CSRF_ENABLED=true
uv run gunicorn --bind 0.0.0.0:8000 app:app
```

Camera scanning and browser voice dictation require a secure context. Use HTTPS for the reverse-proxy hostname; `http://localhost` is the only convenient exception.

## Thermal printer setup

The app automatically discovers a single nearby B1/B21-family printer. Set its paired Bluetooth address to disambiguate multiple printers or to help match the printer when Windows reports a different BLE advertisement address.

### Linux

On Linux, you can usually find it with `bluetoothctl`:

```sh
bluetoothctl
power on
scan on
devices
```

Look for the Nimot B1 Pro in the list and copy its MAC address, which looks like `AA:BB:CC:DD:EE:FF`.

### Windows (PowerShell or Git Bash)

On Windows, run the helper script to list Bluetooth devices and print the selected printer's `InstanceId` and formatted Bluetooth MAC address:

```powershell
./scripts/get-bt-devices.ps1
```

Then copy the `Bluetooth MAC` value for the Nimot B1 Pro and set it as the environment variable for Binorg.

If you are using Git Bash or another Unix-like shell on Windows, you can also set the environment variable in the usual shell syntax:

```bash
export BINORG_PRINTER_ADDRESS='AA:BB:CC:DD:EE:FF'
uv run flask --app app run
```

In PowerShell, use:

```powershell
$env:BINORG_PRINTER_ADDRESS = 'AA:BB:CC:DD:EE:FF'
uv run flask --app app run
```

The address must be in the `AA:BB:CC:DD:EE:FF` hex format. Use the value printed by the script for the printer, not the raw Windows `InstanceId`.

`BINORG_PRINTER_CHARACTERISTIC` can override the automatically selected writable GATT characteristic. Binorg uses the Niimbot frame protocol and validates acknowledgements during printing.
Set the optional `BINORG_LABEL_FONT_SIZE` (10–100 px), `BINORG_LABEL_BOLD`, and
`BINORG_LABEL_QR_SIZE` to provide initial label styling; values selected on the
Printer settings page are persisted locally.

### CUPS printers

For iDPRT SP310, Brother QL-600/QL-800, or another printer already configured through CUPS:

```bash
export BINORG_PRINTER_TYPE=cups
export BINORG_PRINTER_CUPS_QUEUE='your-cups-queue-name'
uv run gunicorn --bind 0.0.0.0:8000 app:app
```

The app sends a rendered label image to CUPS, so the selected printer and media must be configured in CUPS. Use a 62 mm by 100 mm custom size or the closest label size supported by the printer.

### ZPL network printers

For a ZPL-compatible printer on the local network:

```bash
export BINORG_PRINTER_TYPE=zpl
export BINORG_PRINTER_ZPL_HOST='192.168.1.50'
export BINORG_PRINTER_ZPL_PORT='9100'
uv run gunicorn --bind 0.0.0.0:8000 app:app
```

## Local verification

Checks are intentionally run locally; this repository does not include cloud or GitHub-hosted CI automation.

```sh
uv sync --locked --all-groups
uv run python -W error::ResourceWarning -m pytest -q
```

## Operations

- [Home-server deployment and backup guide](docs/DEPLOYMENT.md)
- [Printer support and configuration guide](docs/PRINTERS.md)

## Notes

The scanner uses the browser `BarcodeDetector` API and camera permission. On unsupported browsers, scan the label with any QR scanner; the QR code contains the bin's direct URL.

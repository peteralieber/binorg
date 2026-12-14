# Printer support

## Niimbot/Niimbot B1-family

- Transport: BLE
- Status: first-priority supported adapter
- Configuration:

```sh
export BINORG_PRINTER_TYPE=nimot
export BINORG_PRINTER_ADDRESS='AA:BB:CC:DD:EE:FF'
export BINORG_PRINTER_CHARACTERISTIC='0000ffe1-0000-1000-8000-00805f9b34fb'
```

The Niimbot/B1 protocol is frame-based rather than plain ESC/POS. Real-hardware verification is required for each B1-family model because characteristics and packet framing can differ.

## iDPRT SP310

- Transport: CUPS USB/Windows/Mac queue
- Typical media: 1- to 3.35-inch direct-thermal labels
- Status: CUPS-supported adapter target
- CUPS setup: install the iDPRT/CUPS driver, configure the correct media size, and set `BINORG_PRINTER_CUPS_QUEUE`.

## Brother QL-600

- Transport: CUPS or direct Brother raster protocol
- Status: CUPS-supported adapter target
- Typical media: Brother DK die-cut or continuous 62 mm tape

## Brother QL-800

- Transport: CUPS or direct Brother raster protocol
- Status: CUPS-supported adapter target
- QL-800 black/red media must be tested separately from standard monochrome media.

## ZPL network printers

- Transport: RAW TCP port 9100
- Status: protocol adapter, not a guarantee of every vendor's printer
- Configuration:

```sh
export BINORG_PRINTER_TYPE=zpl
export BINORG_PRINTER_ZPL_HOST='192.168.1.50'
export BINORG_PRINTER_ZPL_PORT='9100'
```

Use a supported 203 dpi ZPL printer with a verified RAW-print endpoint. Browser/PDF printing is the safe fallback for unverified or driver-dependent devices.

# Printer support

## Niimbot/Niimbot B1-family

- Transport: BLE
- Status: first-priority supported adapter
- Configuration:

```sh
export BINORG_PRINTER_TYPE=nimot
export BINORG_PRINTER_ADDRESS='AA:BB:CC:DD:EE:FF'
export BINORG_PRINTER_CHARACTERISTIC='bef8d6c9-9c21-4c9e-b632-bd58c1009f9f'
```

The address is optional when exactly one B1/B21-family printer is advertising. Windows may expose a different paired and BLE address; Binorg scans and matches the model name plus address prefix when the addresses differ. The characteristic is detected from the GATT services and normally does not need an override.

The Niimbot protocol is frame-based rather than plain ESC/POS. Binorg sends the image as Niimbot row packets and waits for command acknowledgements.

The **Printers** page includes known B1/B1 Pro stock sizes. Select the dimensions
printed on the loaded roll (for example, `50 x 30 mm`) and the printer model.
The B1/B1 SE profile uses 203 dpi and 384-dot rows; the B1 Pro profile uses
300 dpi and 576-dot rows. Binorg renders into the stock's printable width and
pads narrower stock to the selected printhead. A red dotted line in the settings
preview marks the stock's feed
boundary; Binorg blocks the thermal print when content extends beyond it. This
prevents cropped text or a long composition from sending rows into the next
die-cut label and causing the printer to disconnect without a completion
acknowledgement.

The B1 Pro protocol sends the full raster, waits for the `PageEnd` acknowledgement,
then polls `PrintStatus` until the printer reports that the page finished. Only then
does Binorg send `PrintEnd`. The red boundary is preview-only and is never sent by
the thermal transport or included in the browser's **Print QR label** output.
Repeated and blank raster rows are run-length encoded, which keeps tall QR labels
within the B1 Pro's practical BLE packet buffer limits.

Bin pages and browser-print pages show the label image at the physical width used by
the configured transport. The preview therefore follows `BINORG_PRINTER_TYPE`. The
current BLE, CUPS, and ZPL adapters do not detect the label stock loaded in a
printer; configure the Niimbot stock in the **Printers** page and configure a CUPS
queue or ZPL printer with media matching the documented profile before printing.

Set the label text size, bold style, QR width, and flow direction in **Printers**.
The arrows place text below (↓), left (→), above (↑), or right (←) of the QR code.
Side-by-side layouts need enough room for both the QR code and text; reduce their
sizes if the preview reports insufficient space. The saved
values are shared by the bin preview and every configured printer transport.
They can be initialized with `BINORG_LABEL_FONT_SIZE`, `BINORG_LABEL_BOLD`, and
`BINORG_LABEL_QR_SIZE`, then persisted in the local inventory database.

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
